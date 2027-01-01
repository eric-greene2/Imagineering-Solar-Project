"""Application controller: wires the device, weather, hazards and storage together.

The UI talks to this object (signals out, methods in). It contains no widgets.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Deque, List, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from ..devices.base import DeviceClient
from ..devices.http_device import HttpDevice
from ..devices.simulated import SimulatedDevice, SimWorld
from ..services import hazard as hz
from ..services import solar_position as sp
from ..services.location import LocationProvider
from ..services.storage import Storage, local_tz_offset_s
from ..services.weather import WeatherError, WeatherService
from ..core.connection import ConnectionManager
from ..core.models import (Alert, DeviceMode, Pose, Severity, Telemetry, TrackerState,
                           WeatherSnapshot, utcnow)
from ..core.settings import SettingsStore, app_data_dir
from ..core.units import format_duration

MAX_ALERTS = 200
LIVE_WEATHER_INTERVAL_MS = 10 * 60 * 1000


class _WeatherFetcher(QObject):
    done = Signal(object, str, float, float)      # WeatherSnapshot or None, error text, lat, lon asked for

    def __init__(self, service: WeatherService):
        super().__init__()
        self.service = service
        self._busy = False
        self._again = None

    def fetch(self, lat: float, lon: float) -> None:
        if self._busy:
            self._again = (lat, lon)        # fetch this place as soon as the current request ends
            return
        self._busy = True

        def run():
            try:
                snap, err = self.service.fetch(lat, lon), ""
            except WeatherError as exc:
                snap, err = None, str(exc)
            self._busy = False
            again, self._again = self._again, None
            self.done.emit(snap, err, lat, lon)
            if again is not None and again != (lat, lon):
                self.fetch(*again)

        threading.Thread(target=run, daemon=True).start()


class AppController(QObject):
    telemetry = Signal(object)                # Telemetry
    connection_changed = Signal(str, str)
    weather_updated = Signal(object, object)  # WeatherSnapshot, Assessment
    weather_error = Signal(str)
    alert_added = Signal(object)              # Alert
    banner_changed = Signal()                 # hazard/override banner state changed
    settings_changed = Signal()
    device_rebuilt = Signal()
    location_message = Signal(str)
    command_failed = Signal(str)
    notice = Signal(str, str)                 # message, kind: success | info | warning | error

    def notify(self, text: str, kind: str = "success") -> None:
        """Confirm a user action (shown as a pop-up and in the status bar)."""
        self.notice.emit(text, kind)

    def __init__(self, store: Optional[SettingsStore] = None, data_dir: Optional[Path] = None,
                 poll: bool = True):
        super().__init__()
        self.store = store or SettingsStore()
        self.data_dir = Path(data_dir) if data_dir else app_data_dir()
        self.alerts: Deque[Alert] = deque(maxlen=MAX_ALERTS)
        self.last_telemetry: Optional[Telemetry] = None
        self.last_weather: Optional[WeatherSnapshot] = None
        self.prev_weather: Optional[WeatherSnapshot] = None
        self.assessment = hz.Assessment()
        self.world: Optional[SimWorld] = None
        self.device: Optional[DeviceClient] = None
        self.storage: Optional[Storage] = None
        self._last_tracker_state: Optional[TrackerState] = None
        self._override_since: Optional[float] = None      # wall time the manual override began
        self._override_deadline: Optional[float] = None   # wall time it ends (None = no limit)
        self._pending_stow_pose: Optional[Pose] = None
        self.override_kept = False       # user chose "keep my position" during a hazard
        self.weather_service = WeatherService(self.data_dir / "weather_cache.json")
        self._fetcher = _WeatherFetcher(self.weather_service)
        self._fetcher.done.connect(self._on_weather_fetched)
        self.hazard = hz.HazardController(self.settings.hazards, self.settings.calibration)

        self.connection = ConnectionManager(self, self.settings.poll_interval_s)
        self.connection.telemetry.connect(self._on_telemetry)
        self.connection.state_changed.connect(self.connection_changed)
        self.connection.state_changed.connect(self._on_connection_state)
        self._config_pushed = False
        self.connection.command_result.connect(self._on_command_result)

        self.location = LocationProvider(self)
        self.location.located.connect(self._on_located)
        self.location.failed.connect(self._on_location_failed)

        self._weather_timer = QTimer(self)
        self._weather_timer.timeout.connect(self.refresh_weather)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)

        self.rebuild_device(start=poll)
        if poll:
            self._tick_timer.start()

    # ---------------------------------------------------------------- basics
    @property
    def settings(self):
        return self.store.settings

    def data_time(self) -> float:
        if self.world is not None and self.settings.demo_mode:
            return self.world.sim_time.timestamp()
        return time.time()

    def uses_live_weather(self) -> bool:
        """True when weather comes from Open-Meteo (always for a real panel, optional in demo mode)."""
        s = self.settings
        return (not s.demo_mode) or s.demo_weather == "live"

    def hazard_time(self) -> float:
        """Clock for the 'safe for N minutes' resume rule: real time for real weather, demo time otherwise."""
        return time.time() if self.uses_live_weather() else self.data_time()

    def weather_source_text(self) -> str:
        s = self.settings
        if not s.demo_mode:
            return "Real weather"
        if s.demo_weather == "live":
            return "real weather for %s" % s.location_name
        return "simulated weather"

    def set_demo_weather_source(self, source: str, announce: bool = True) -> None:
        """Switch demo weather between the simulated scenario and real weather at the chosen location.

        The simulated panel, clock, sun and history all stay in demo mode either way.
        """
        s = self.settings
        source = "live" if source == "live" else "simulated"
        changed = s.demo_weather != source
        s.demo_weather = source
        self.store.save()
        if not s.demo_mode:
            return
        if changed:
            # forget weather and hazard state from the other source so nothing carries over
            self.prev_weather = None
            self.last_weather = None
            self.assessment = hz.Assessment()
            self.hazard = hz.HazardController(s.hazards, s.calibration)
            if self.world is not None:
                self.world.set_live_weather(None)
            t = self.last_telemetry
            if t is not None and t.mode == DeviceMode.STOW:
                self._send("auto", lambda d: d.set_mode(DeviceMode.AUTO))
                self.add_alert(Severity.INFO, "Weather source changed", "Leaving stow; the new weather is checked next.")
        self._restart_weather_timer()
        self.refresh_weather()
        if announce and changed:
            if source == "live":
                self.notify("Demo now uses real weather for %s. The panel and clock stay simulated." % s.location_name)
            else:
                self.notify("Demo weather switched back to the simulated scenario", "info")
        self.settings_changed.emit()
        self.banner_changed.emit()

    def _restart_weather_timer(self) -> None:
        self._weather_timer.stop()
        self._weather_timer.setInterval(LIVE_WEATHER_INTERVAL_MS if self.uses_live_weather() else 2000)
        self._weather_timer.start()

    def now_utc(self) -> datetime:
        if self.world is not None and self.settings.demo_mode:
            return self.world.sim_time
        return utcnow()

    # ------------------------------------------------------- device lifecycle
    def rebuild_device(self, start: bool = True) -> None:
        s = self.settings
        if self.storage is not None:
            self.storage.close()
        db = "history_demo.db" if s.demo_mode else "history.db"
        self.storage = Storage(self.data_dir / db)
        self.storage.prune(s.retention_days, time.time() if not s.demo_mode else None)
        if s.demo_mode:
            self.world = SimWorld(s.latitude, s.longitude, s.sim_scenario, s.sim_speed)
            self.device = SimulatedDevice(self.world, s.calibration, s.sim_mount_offset_deg)
        else:
            self.world = None
            self.device = HttpDevice(s.pico_address, s.pico_port)
        self.last_telemetry = None
        self._end_override()
        self._last_tracker_state = None
        self.hazard = hz.HazardController(s.hazards, s.calibration)
        self.prev_weather = None
        self.last_weather = None
        self.connection.set_interval(s.poll_interval_s)
        self.assessment = hz.Assessment()
        self._config_pushed = False
        if start:
            self.connection.set_device(self.device)
            self._restart_weather_timer()
            self.refresh_weather()
        self.device_rebuilt.emit()

    def apply_settings(self, rebuild: bool = False) -> None:
        """Call after the UI edits settings. ``rebuild`` swaps the device (demo toggle, address)."""
        s = self.settings
        self.store.save()
        self.hazard.cfg = s.hazards
        self.hazard.cal = s.calibration
        if self.world is not None and s.demo_mode and not rebuild:
            self.world.set_location(s.latitude, s.longitude)
            self.world.speed = s.sim_speed
            if isinstance(self.device, SimulatedDevice):
                self.device.set_calibration(s.calibration)
                self.device.mount_offset = s.sim_mount_offset_deg
        if rebuild:
            self.rebuild_device()
        else:
            self.connection.set_interval(s.poll_interval_s)
            if self._config_pushed:
                self._push_device_config()      # location or calibration may have changed
        self.settings_changed.emit()
        self.banner_changed.emit()

    def shutdown(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self._tick_timer.stop()
        self._weather_timer.stop()
        self.connection.shutdown()
        if self.storage is not None:
            self.storage.close()
        self.store.save()

    # --------------------------------------------------------------- demo
    def set_scenario(self, scenario: str) -> None:
        """Choosing a scenario means simulated weather, so this also leaves real-weather demo mode."""
        from ..devices.simulated import SCENARIOS
        self.settings.sim_scenario = scenario
        if self.world is not None:
            self.world.set_scenario(scenario)
        self.store.save()
        if self.settings.demo_weather == "live":
            self.set_demo_weather_source("simulated", announce=False)
        else:
            self.refresh_weather()
        self.notify("Scenario set: %s" % SCENARIOS.get(scenario, scenario))

    def set_sim_speed(self, speed: float) -> None:
        self.settings.sim_speed = speed
        if self.world is not None:
            self.world.speed = speed
        self.store.save()
        self.notify("Clock speed set to %s" % ("real time" if speed == 1 else "%gx" % speed))

    def jump_time(self, what: str) -> None:
        if self.world is not None:
            self.world.jump_to(what)
            self.refresh_weather()
            local = self.world.sim_time.astimezone().strftime("%a %H:%M")
            self.notify("Demo clock moved to %s (%s)" % (what, local))
            self.add_alert(Severity.INFO, "Demo clock moved to %s" % what, local)

    def backfill_demo_history(self, days: int = 14, progress=None) -> int:
        from ..services.demo_history import backfill
        if self.storage is None or not self.settings.demo_mode or self.world is None:
            return 0
        n = backfill(self.storage, self.world.sim_time, days, self.settings.latitude,
                     self.settings.longitude, self.settings.calibration,
                     mount_offset_deg=self.settings.sim_mount_offset_deg, step_s=120.0, progress=progress)
        return n

    # ------------------------------------------------------------- commands
    def _send(self, name: str, fn) -> None:
        self.connection.send(name, fn)

    # ---- manual override and its timer
    OVERRIDE_GRACE_S = 4.0     # the device needs a moment to report that it is in manual mode

    def _begin_override(self, limit_min: Optional[int]) -> None:
        minutes = self.settings.override_limit_min if limit_min is None else limit_min
        now = time.time()
        self._override_since = now
        self._override_deadline = now + minutes * 60.0 if minutes > 0 else None

    def _end_override(self) -> None:
        self._override_since = None
        self._override_deadline = None

    def set_manual(self, pan: float, tilt: float, limit_min: Optional[int] = None) -> None:
        """Move to an exact pose. ``limit_min`` sets the time limit if this starts a new override
        (0 = no limit, None = the default from Settings)."""
        cal = self.settings.calibration
        pan, tilt = cal.clamp_pan(pan), cal.clamp_tilt(tilt)
        starting = self._override_since is None
        if starting:
            self._begin_override(limit_min)
        self._send("position", lambda d: d.set_position(pan, tilt))
        rem = self.override_remaining_s()
        tail = ""
        if starting:
            tail = ", no time limit" if rem is None else ", returns to automatic in %s" % format_duration(rem)
        self.notify("Moving panel: base %.0f\u00b0, top %.0f\u00b0 (manual override%s)" % (pan, tilt, tail))
        self.banner_changed.emit()

    def return_to_auto(self, message: str = "Automatic tracking resumed") -> None:
        self._end_override()
        self._send("auto", lambda d: d.set_mode(DeviceMode.AUTO))
        self.add_alert(Severity.INFO, message)
        self.notify(message)
        self.banner_changed.emit()

    def cancel_override(self) -> None:
        """Cancel a manual override on the spot and go back to automatic tracking."""
        self.return_to_auto("Override cancelled. Automatic tracking resumed")

    def stow_now(self) -> None:
        events = self.hazard.stow_now(self.assessment.wind_from_deg if self.last_weather else None,
                                      time.time())
        self._handle_events(events)
        self._end_override()
        self.notify("Stow command sent. The panel is moving to a safe position.", "warning")

    def reset_tracker_bias(self) -> None:
        self._send("reset_bias", lambda d: d.reset_bias())
        self.notify("Learned tracker offset reset")

    def stow_pose_for_current_wind(self) -> Pose:
        wf = self.assessment.wind_from_deg if self.last_weather else 0.0
        return sp.stow_pose(wf, self.settings.calibration)

    def cancel_countdown(self) -> None:
        self.hazard.cancel_countdown(time.time())
        self.add_alert(Severity.INFO, "Stow cancelled", "You will be asked again if the hazard continues.")
        self.notify("Stow cancelled. You will be asked again in 10 minutes if the hazard continues.", "info")
        self.banner_changed.emit()

    def keep_override_position(self) -> None:
        self.hazard.acknowledge_override_warning()
        self.override_kept = True
        self.notify("Keeping your manual position despite the hazard", "warning")
        self.banner_changed.emit()

    def extend_override(self, minutes: float = 15) -> None:
        """Add (or, with a negative number, remove) minutes. With no limit set, this starts one."""
        now = time.time()
        if self._override_since is None:
            return
        if self._override_deadline is None:
            if minutes <= 0:
                return
            self._override_deadline = now + minutes * 60.0
        else:
            self._override_deadline += minutes * 60.0
        rem = self.override_remaining_s() or 0.0
        verb = "extended" if minutes >= 0 else "shortened"
        self.notify("Override %s by %s. %s left" % (verb, format_duration(abs(minutes) * 60), format_duration(rem)))
        self.banner_changed.emit()

    def set_override_time(self, minutes: float) -> None:
        """Set the time left to exactly ``minutes`` (0 removes the limit)."""
        if self._override_since is None:
            return
        if minutes <= 0:
            self._override_deadline = None
            self.notify("Time limit removed. The override stays until you cancel it.", "info")
        else:
            self._override_deadline = time.time() + minutes * 60.0
            self.notify("Override time set to %s" % format_duration(minutes * 60.0))
        self.banner_changed.emit()

    def override_remaining_s(self) -> Optional[float]:
        if self._override_since is None or self._override_deadline is None:
            return None
        return max(0.0, self._override_deadline - time.time())

    def override_active(self) -> bool:
        t = self.last_telemetry
        return t is not None and t.mode == DeviceMode.MANUAL

    # ------------------------------------------------------------- telemetry
    def _on_telemetry(self, tel: Telemetry) -> None:
        if getattr(self, "_closed", False):
            return          # a queued reading arriving after shutdown
        self.last_telemetry = tel
        if self.storage is not None:
            self.storage.record(tel)
        if tel.mode == DeviceMode.MANUAL and self._override_since is None:
            self._begin_override(None)        # manual mode started elsewhere (for example the Pico)
        if (tel.mode != DeviceMode.MANUAL and self._override_since is not None
                and time.time() - self._override_since > self.OVERRIDE_GRACE_S):
            self._end_override()
            self.banner_changed.emit()
        if tel.tracker.state != self._last_tracker_state:
            if self._last_tracker_state is not None and tel.tracker.state != TrackerState.HOLD_DEADBAND:
                self.add_alert(Severity.INFO, tel.tracker.state.label)
            self._last_tracker_state = tel.tracker.state
        self.telemetry.emit(tel)

    def _on_command_result(self, name: str, ok: bool, msg: str) -> None:
        if not ok:
            self.add_alert(Severity.WARNING, "Command failed (%s)" % name, msg)
            self.command_failed.emit("%s: %s" % (name, msg))

    # ---------------------------------------------------------------- weather
    def refresh_weather(self) -> None:
        s = self.settings
        if s.demo_mode and self.world is not None and not self.uses_live_weather():
            self._apply_weather(self.world.weather())
        else:
            self._fetcher.fetch(s.latitude, s.longitude)

    def _on_weather_fetched(self, snap, err: str, lat: float = None, lon: float = None) -> None:
        if getattr(self, "_closed", False) or not self.uses_live_weather():
            return      # arrived after switching back to simulated weather
        s = self.settings
        if lat is not None and (abs(lat - s.latitude) > 1e-3 or abs(lon - s.longitude) > 1e-3):
            return      # answer for a previous location; the fetcher already asks for the current one
        if snap is None:
            self.weather_error.emit(err)
            cached = self.weather_service.last_snapshot
            if cached is not None and self.last_weather is None:
                self._apply_weather(cached)
            return
        self._apply_weather(snap)

    def _apply_weather(self, snap: WeatherSnapshot) -> None:
        self.prev_weather = self.last_weather
        self.last_weather = snap
        if self.world is not None:
            self.world.set_live_weather(snap if self.uses_live_weather() else None)
        self.assessment = hz.assess(snap, self.settings.hazards, self.prev_weather)
        self._run_hazard()
        self.weather_updated.emit(snap, self.assessment)

    def _tick(self) -> None:
        if self.last_weather is not None:
            self._run_hazard()
        # override time limit
        rem = self.override_remaining_s()
        if rem is not None and rem <= 0:
            self.return_to_auto("Override time ran out. Automatic tracking resumed")
        self.banner_changed.emit()

    def _run_hazard(self) -> None:
        mode = self.last_telemetry.mode if self.last_telemetry else DeviceMode.AUTO
        events = self.hazard.update(self.assessment, time.time(), self.hazard_time(), mode,
                                    self.settings.override_hazard_interrupt)
        if not self.hazard.override_hazard_active:
            self.override_kept = False
        self._handle_events(events)

    def override_exposure(self) -> str:
        """Exposure of the manually set pose to the current hazard ('safe' if no hazard)."""
        t = self.last_telemetry
        if t is None or self.last_weather is None or not self.assessment.needs_stow:
            return "safe"
        return hz.exposure(Pose(t.pan, t.tilt), self.settings.calibration, self.assessment.wind_from_deg)

    def _handle_events(self, events: List[hz.Event]) -> None:
        cal = self.settings.calibration
        for e in events:
            sev = {"info": Severity.INFO, "warning": Severity.WARNING, "severe": Severity.SEVERE}[e.severity]
            if e.kind == "stow":
                pose = sp.stow_pose(e.wind_from_deg, cal)
                self._end_override()
                self._send("stow", lambda d, p=pose: d.stow(p))
                self.add_alert(sev, e.title, e.message)
            elif e.kind == "resume":
                self._send("auto", lambda d: d.set_mode(DeviceMode.AUTO))
                self.add_alert(sev, e.title, e.message)
            else:
                self.add_alert(sev, e.title, e.message)
        if events:
            self.banner_changed.emit()

    # ------------------------------------------------------------ alerts/loc
    def add_alert(self, severity: Severity, title: str, message: str = "") -> None:
        a = Alert(self.now_utc(), severity, title, message)
        self.alerts.appendleft(a)
        self.alert_added.emit(a)

    def request_device_location(self) -> None:
        self.location_message.emit("Asking Windows for your location...")
        self.location.request()

    def _on_located(self, lat: float, lon: float) -> None:
        s = self.settings
        s.latitude, s.longitude = lat, lon
        s.location_name = "Current location (%.3f, %.3f)" % (lat, lon)
        s.use_device_location = True
        self.location_message.emit("Location found: %.3f, %.3f" % (lat, lon))
        self._location_changed()

    def _on_location_failed(self, msg: str) -> None:
        self.location_message.emit(msg)
        self.notify(msg, "error")

    def set_manual_location(self, name: str, lat: float, lon: float) -> None:
        """A location the user chose. In demo mode this switches the weather to real data for that place."""
        s = self.settings
        s.location_name, s.latitude, s.longitude = name, lat, lon
        s.use_device_location = False
        self._location_changed()

    def _location_changed(self) -> None:
        s = self.settings
        self.apply_settings()
        if s.demo_mode:
            if s.demo_weather != "live":
                self.set_demo_weather_source("live")       # announces the switch
                return
            # already live: drop the old place's weather so trends and hazards start fresh
            self.prev_weather = None
            self.last_weather = None
            if self.world is not None:
                self.world.set_live_weather(None)
            self.refresh_weather()
            self.notify("Location set to %s. Demo uses real weather there; panel and clock stay simulated."
                        % s.location_name)
        else:
            self.prev_weather = None
            self.refresh_weather()
            self.notify("Location set to %s" % s.location_name)

    # ------------------------------------------------- real panel configuration
    def _device_config(self) -> dict:
        s = self.settings
        # whole seconds: the Pico's 32-bit floats can't hold a fractional Unix time precisely
        return {"latitude": s.latitude, "longitude": s.longitude, "unix_time": int(time.time()),
                "calibration": s.calibration.to_dict()}

    def _push_device_config(self) -> None:
        """Send location, calibration and the clock to a real panel so it can track without the app."""
        if self.settings.demo_mode or not isinstance(self.device, HttpDevice):
            return
        cfg = self._device_config()
        self._send("config", lambda d, c=cfg: d.push_config(c))
        self._config_pushed = True

    def _on_connection_state(self, state: str, _msg: str) -> None:
        if state == "connected" and not self._config_pushed:
            self._push_device_config()
        elif state == "disconnected":
            self._config_pushed = False       # push again after reconnecting (the Pico may have rebooted)
