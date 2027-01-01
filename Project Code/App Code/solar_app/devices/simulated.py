"""Simulated world and device used by demo mode.

``SimWorld`` owns the simulated clock, location, cloud cover and weather
scenario. ``SimulatedDevice`` is a fake Pico that senses that world, runs the
reference tracker policy, and models servos and the INA219 power reading.
The same ``SimWorld`` feeds the weather tab in demo mode so everything agrees.
"""
from __future__ import annotations

import math
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

from ..core.models import (Calibration, DeviceMode, Pose, Telemetry, TrackerReason,
                           TrackerState, WeatherSnapshot)
from ..services import solar_position as sp
from ..services.tracker import Tracker, TrackerConfig
from .base import DeviceClient

SCENARIOS: Dict[str, str] = {
    "clear": "Clear sunny day",
    "broken": "Broken clouds (brief sun pockets)",
    "overcast": "Overcast all day",
    "windstorm": "Windstorm approaching",
    "storm": "Thunderstorm with hail",
}

STEP_S = 5.0


class SimWorld:
    """Simulated time, place and weather. Thread safe for simple reads."""

    def __init__(self, latitude: float = 42.3601, longitude: float = -71.0589,
                 scenario: str = "clear", speed: float = 1.0,
                 start: Optional[datetime] = None, seed: int = 7):
        self.latitude = latitude
        self.longitude = longitude
        self.speed = speed
        self.seed = seed
        self.sim_time = (start or datetime.now(timezone.utc)).astimezone(timezone.utc)
        self.scenario = scenario if scenario in SCENARIOS else "clear"
        self.scenario_t0 = self.sim_time
        self.lock = threading.RLock()
        self.live_weather: Optional[WeatherSnapshot] = None

    # ------------------------------------------------------------- controls
    def set_scenario(self, scenario: str) -> None:
        with self.lock:
            if scenario in SCENARIOS:
                self.scenario = scenario
                self.scenario_t0 = self.sim_time

    def set_location(self, lat: float, lon: float) -> None:
        with self.lock:
            self.latitude, self.longitude = lat, lon

    def set_time(self, when: datetime) -> None:
        with self.lock:
            self.sim_time = when.astimezone(timezone.utc)
            self.scenario_t0 = self.sim_time

    def advance(self, dt_s: float) -> None:
        with self.lock:
            self.sim_time += timedelta(seconds=dt_s)

    def solar_noon_utc(self, day: Optional[datetime] = None) -> datetime:
        """Approximate solar noon (UTC) for the sim day, found by scanning the sun's elevation."""
        base = (day or self.sim_time).astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        # solar noon is near 12:00 local solar time = 12h - lon/15 hours (UTC)
        guess = base + timedelta(hours=12 - self.longitude / 15.0)
        best, best_el = guess, -90.0
        for m in range(-90, 91, 2):
            t = guess + timedelta(minutes=m)
            el = sp.sun_position(t, self.latitude, self.longitude)[1]
            if el > best_el:
                best, best_el = t, el
        return best

    def jump_to(self, what: str) -> None:
        """Jump the sim clock: 'sunrise', 'morning', 'noon', 'afternoon', 'sunset', 'night'."""
        noon = self.solar_noon_utc()
        offsets = {"sunrise": -6.2, "morning": -3.0, "noon": 0.0, "afternoon": 3.0,
                   "sunset": 6.2, "night": 12.0}
        if what in offsets:
            self.set_time(noon + timedelta(hours=offsets[what]))

    # ---------------------------------------------------------------- clouds
    def set_live_weather(self, snap: Optional[WeatherSnapshot]) -> None:
        """Use real weather (cloud cover, rain) to shade the simulated panel. ``None`` returns to the scenario."""
        with self.lock:
            self.live_weather = snap

    def _live_cloud(self, when: datetime, w: WeatherSnapshot) -> Tuple[float, float]:
        cover = max(0.0, min(1.0, w.cloud_cover_pct / 100.0))
        wet = w.precipitation_mm > 0.2 or w.weather_code >= 51
        diffuse = 0.18 if (wet or w.weather_code >= 95) else 0.30
        if cover >= 0.85 or w.weather_code in (45, 48) or w.weather_code >= 61:
            return 0.0, diffuse
        if cover <= 0.20 and not wet:
            return 1.0, diffuse
        # partly cloudy: short sun pockets, more often when the sky is clearer
        slot = int(when.timestamp() // 30)
        r = random.Random(slot * 7919 + self.seed)
        if r.random() < (1.0 - cover):
            return r.uniform(0.7, 1.0), diffuse
        return 0.0, diffuse

    def cloud(self, when: Optional[datetime] = None) -> Tuple[float, float]:
        """Return (direct_beam_fraction, diffuse_fraction), both 0..1."""
        when = when or self.sim_time
        live = self.live_weather
        if live is not None:
            return self._live_cloud(when, live)
        sc = self.scenario
        if sc == "clear" or sc == "windstorm":
            return 1.0, 0.30
        if sc == "overcast" or sc == "storm":
            return 0.0, 0.30 if sc == "overcast" else 0.18
        # broken clouds: random 30 s slots, ~25 % of them with a short sun pocket
        slot = int(when.timestamp() // 30)
        r = random.Random(slot * 7919 + self.seed)
        if r.random() < 0.25:
            return r.uniform(0.7, 1.0), 0.30
        return 0.0, 0.30

    # --------------------------------------------------------------- weather
    def _minutes_in_scenario(self, when: datetime) -> float:
        return max(0.0, (when - self.scenario_t0).total_seconds() / 60.0)

    def weather(self, when: Optional[datetime] = None, with_forecast: bool = True) -> WeatherSnapshot:
        when = when or self.sim_time
        sc = self.scenario
        m = self._minutes_in_scenario(when)
        wind, gust, code, rain, cloud, temp = 9.0, 14.0, 0, 0.0, 10.0, 21.0
        direction = 250.0
        if sc == "broken":
            wind, gust, code, cloud = 14.0, 22.0, 2, 55.0
        elif sc == "overcast":
            wind, gust, code, cloud, temp = 12.0, 19.0, 3, 100.0, 17.0
        elif sc == "windstorm":
            ramp = min(1.0, m / 5.0)
            wind = 14.0 + 46.0 * ramp
            gust = wind * (1.3 + 0.3 * ramp)
            code, cloud, direction = (2 if ramp < 0.5 else 3), 40.0 + 40.0 * ramp, 285.0
        elif sc == "storm":
            ramp = min(1.0, m / 4.0)
            wind = 18.0 + 40.0 * ramp
            gust = wind * 1.6
            code = 96 if ramp >= 0.6 else (95 if ramp >= 0.3 else 61)
            rain = 1.0 + 11.0 * ramp
            cloud, temp, direction = 100.0, 15.0, 225.0
        snap = WeatherSnapshot(
            timestamp=when, wind_speed_kmh=wind, wind_gust_kmh=gust, wind_direction_deg=direction,
            precipitation_mm=rain, cloud_cover_pct=cloud, weather_code=code, temperature_c=temp,
            radiation_wm2=max(0.0, 900.0 * max(0.0, math.sin(math.radians(
                sp.sun_position(when, self.latitude, self.longitude)[1]))) * (1.0 - cloud / 130.0)),
            is_day=sp.sun_position(when, self.latitude, self.longitude)[1] > 0,
            source="demo",
        )
        if with_forecast:
            snap.forecast = self._forecast(when, snap)
        return snap

    def _forecast(self, when: datetime, now: WeatherSnapshot) -> List[dict]:
        rows = []
        for h in range(0, 24):
            t = when + timedelta(hours=h)
            # scenario persists for a few hours then eases back toward calm
            fade = 1.0 if h < 4 else max(0.0, 1.0 - (h - 4) / 10.0)
            wind = 9.0 + (now.wind_speed_kmh - 9.0) * fade
            gust = 14.0 + (now.wind_gust_kmh - 14.0) * fade
            rows.append({
                "time": t.isoformat(), "wind_speed_kmh": wind, "wind_gust_kmh": gust,
                "wind_direction_deg": now.wind_direction_deg,
                "precipitation_mm": now.precipitation_mm * fade,
                "cloud_cover_pct": 10.0 + (now.cloud_cover_pct - 10.0) * fade,
                "weather_code": now.weather_code if fade > 0.3 else 1,
                "temperature_c": now.temperature_c + 3.0 * math.sin((h - 4) / 24.0 * 2 * math.pi),
            })
        return rows


class SimulatedDevice(DeviceClient):
    """A fake Pico. Same interface as the real HTTP device."""

    name = "Simulated panel"
    RATED_W = 3.6
    SERVO_DPS = 40.0

    def __init__(self, world: Optional[SimWorld] = None, calibration: Optional[Calibration] = None,
                 mount_offset_deg: float = 3.0, tracker_cfg: Optional[TrackerConfig] = None,
                 seed: int = 3):
        self.world = world or SimWorld()
        self.cal = calibration or Calibration()
        self.mount_offset = mount_offset_deg
        self.tracker = Tracker(tracker_cfg)
        self.rng = random.Random(seed)
        self.mode = DeviceMode.AUTO
        self.pose = self._park_pose()
        self.target = Pose(self.pose.pan, self.pose.tilt)
        self._last_real = time.monotonic()
        self._last = None  # last computed step values
        self._lock = threading.RLock()
        self.manual_reason_code = "manual"
        self._last_reason = TrackerReason(TrackerState.HOLD_DEADBAND, "starting")
        self._last_ldr = (0.0, 0.0)
        self._last_power = (0.0, 0.0, 0.0, None)

    # ------------------------------------------------------------------ setup
    def set_calibration(self, cal: Calibration) -> None:
        with self._lock:
            self.cal = cal

    def _park_pose(self) -> Pose:
        return sp.direction_to_pose(90.0, 30.0, self.cal)

    # ---------------------------------------------------------------- commands
    def set_position(self, pan: float, tilt: float) -> None:
        with self._lock:
            self.mode = DeviceMode.MANUAL
            self.target = Pose(self.cal.clamp_pan(pan), self.cal.clamp_tilt(tilt))

    def set_mode(self, mode: DeviceMode) -> None:
        with self._lock:
            if mode == DeviceMode.AUTO:
                self.mode = DeviceMode.AUTO
                self.tracker.persist_count = 0
                self.tracker.last_eval_t = None
                self.tracker.last_move_t = None
            elif mode == DeviceMode.MANUAL:
                self.mode = DeviceMode.MANUAL
                self.target = Pose(self.pose.pan, self.pose.tilt)
            else:
                self.mode = DeviceMode.STOW

    def reset_bias(self) -> None:
        with self._lock:
            self.tracker.bias_deg = 0.0
            self.tracker.correction_deg = 0.0

    def stow(self, pose: Pose) -> None:
        with self._lock:
            self.mode = DeviceMode.STOW
            self.target = Pose(self.cal.clamp_pan(pose.pan), self.cal.clamp_tilt(pose.tilt))

    # --------------------------------------------------------------- simulation
    def _fixed_panel_normal(self) -> Tuple[float, float]:
        az = 180.0 if self.world.latitude >= 0 else 0.0
        return az, 90.0 - min(60.0, abs(self.world.latitude) * 0.85)

    def _step(self, dt: float) -> None:
        w = self.world
        w.advance(dt)
        when = w.sim_time
        az, el = sp.sun_position(when, w.latitude, w.longitude)
        beam, diffuse = w.cloud(when)
        irr = math.sqrt(max(0.0, math.sin(math.radians(el)))) if el > 0 else 0.0

        ideal = sp.direction_to_pose(az, el, self.cal) if el > 0 else None
        # light sensors: only the pan axis is sensed (there are no up/down sensors)
        if ideal is not None:
            m = ideal.pan - self.pose.pan
        else:
            m = 0.0
        s = math.tanh(m / 8.0)
        direct = beam * irr
        diff = diffuse * irr
        left = 0.5 * diff + 0.5 * direct * (1 - s) + self.rng.gauss(0, 0.01)
        right = 0.5 * diff + 0.5 * direct * (1 + s) + self.rng.gauss(0, 0.01)
        left, right = max(0.0, min(1.0, left)), max(0.0, min(1.0, right))
        self._last_ldr = (left, right)

        if self.mode == DeviceMode.AUTO:
            sun_target = None
            if ideal is not None and el >= 3.0:
                sun_target = Pose(self.cal.clamp_pan(ideal.pan - self.mount_offset), ideal.tilt)
            dec = self.tracker.update(when.timestamp(), left, right, self.pose, sun_target,
                                      self._park_pose())
            if dec.moved:
                self.target = Pose(self.cal.clamp_pan(dec.pose.pan), self.cal.clamp_tilt(dec.pose.tilt))
            self._last_reason = dec.reason
        elif self.mode == DeviceMode.MANUAL:
            self._last_reason = TrackerReason(TrackerState.MANUAL, "manual")
        else:
            self._last_reason = TrackerReason(TrackerState.STOWED, "stowed")

        # servo slew
        for axis in ("pan", "tilt"):
            cur = getattr(self.pose, axis)
            tgt = getattr(self.target, axis)
            step = self.SERVO_DPS * dt
            setattr(self.pose, axis, tgt if abs(tgt - cur) <= step else cur + math.copysign(step, tgt - cur))

        # power
        paz, pel = sp.pose_to_direction(self.pose, self.cal)
        cos_i = math.cos(math.radians(sp.angular_separation(paz, pel, az, el))) if el > 0 else 0.0
        power = self.RATED_W * min(1.0, 0.95 * direct * max(0.0, cos_i) + 0.25 * diff)
        faz, fel = self._fixed_panel_normal()
        cos_f = math.cos(math.radians(sp.angular_separation(faz, fel, az, el))) if el > 0 else 0.0
        fixed = self.RATED_W * min(1.0, 0.95 * direct * max(0.0, cos_f) + 0.25 * diff)
        power *= 1.0 + self.rng.gauss(0, 0.01)
        fixed *= 1.0 + self.rng.gauss(0, 0.01)
        power, fixed = max(0.0, power), max(0.0, fixed)
        volts = 0.4 + 11.4 * min(1.0, (power / self.RATED_W) ** 0.25) if power > 0.01 else 0.3
        amps = power / volts if volts > 0 else 0.0
        self._last_power = (volts, amps, power, fixed)

    def get_telemetry(self) -> Telemetry:
        with self._lock:
            now = time.monotonic()
            real_dt = min(2.0, max(0.0, now - self._last_real))
            self._last_real = now
            remaining = real_dt * self.world.speed
            if remaining <= 0:
                remaining = 0.0
            first = True
            while remaining > 1e-9 or first:
                dt = min(STEP_S, remaining) if remaining > 1e-9 else 0.0
                self._step(dt)
                remaining -= dt
                first = False
            return self.snapshot()

    def advance_sim(self, dt_s: float) -> None:
        """Advance the simulation by ``dt_s`` simulated seconds (used for history backfill)."""
        with self._lock:
            self._step(dt_s)

    def snapshot(self) -> Telemetry:
        """Current telemetry without advancing time."""
        v, a, p, fixed = self._last_power
        l, r = self._last_ldr
        return Telemetry(
            timestamp=self.world.sim_time, pan=self.pose.pan, tilt=self.pose.tilt, mode=self.mode,
            tracker=self._last_reason, ldr_left=l, ldr_right=r, voltage_v=v, current_a=a,
            power_w=p, comparison_power_w=fixed, firmware="simulator",
        )

    def capabilities(self) -> Set[str]:
        return {"tracking", "power", "comparison_panel"}
