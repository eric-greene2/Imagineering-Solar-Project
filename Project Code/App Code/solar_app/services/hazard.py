"""Weather hazard assessment and the stow state machine (no Qt dependency)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from ..core.models import Calibration, DeviceMode, Pose, WeatherSnapshot
from ..core.settings import HazardSettings
from . import solar_position as sp

HAIL_CODES = {96, 99}
THUNDER_CODES = {95, 96, 99}


class Level(int, Enum):
    NONE = 0
    WATCH = 1       # early warning only, no stow
    WARNING = 2     # stow
    SEVERE = 3      # stow, and may end a manual override


@dataclass
class Assessment:
    level: Level = Level.NONE
    reasons: List[str] = field(default_factory=list)
    wind_from_deg: float = 0.0

    @property
    def needs_stow(self) -> bool:
        return self.level >= Level.WARNING

    @property
    def summary(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "Conditions are safe"


def assess(weather: WeatherSnapshot, cfg: HazardSettings,
           previous: Optional[WeatherSnapshot] = None) -> Assessment:
    out = Assessment(wind_from_deg=weather.wind_direction_deg)

    def raise_to(level: Level, reason: str) -> None:
        if level > out.level:
            out.level = level
        out.reasons.append(reason)

    gust, wind = weather.wind_gust_kmh, weather.wind_speed_kmh
    if gust >= cfg.emergency_gust_kmh:
        raise_to(Level.SEVERE, "Extreme gusts of %.0f km/h" % gust)
    elif gust >= cfg.gust_kmh:
        raise_to(Level.WARNING, "Strong gusts of %.0f km/h" % gust)
    if wind >= cfg.sustained_wind_kmh:
        raise_to(Level.WARNING, "Sustained wind of %.0f km/h" % wind)

    if weather.weather_code in HAIL_CODES and cfg.stow_on_hail:
        raise_to(Level.SEVERE, "Hail")
    elif weather.weather_code in THUNDER_CODES and cfg.stow_on_thunderstorm:
        raise_to(Level.WARNING, "Thunderstorm")

    if weather.precipitation_mm >= cfg.heavy_rain_mm_h:
        raise_to(Level.WATCH, "Heavy rain (%.0f mm/h)" % weather.precipitation_mm)

    # fast rise in wind speed: early warning
    if previous is not None:
        hours = (weather.timestamp - previous.timestamp).total_seconds() / 3600.0
        if hours > 0.0005:
            rise = (wind - previous.wind_speed_kmh) / hours
            if rise >= cfg.rising_wind_kmh_per_h and wind >= 0.5 * cfg.sustained_wind_kmh:
                raise_to(Level.WATCH, "Wind rising quickly (%.0f km/h now)" % wind)

    # forecast lookahead
    for row in (weather.forecast or [])[:max(0, cfg.forecast_lookahead_h) + 1]:
        g = row.get("wind_gust_kmh", 0.0)
        code = row.get("weather_code", 0)
        if g >= cfg.gust_kmh or (code in HAIL_CODES and cfg.stow_on_hail):
            raise_to(Level.WATCH, "Forecast: %s within %d h" % (
                "hail" if code in HAIL_CODES else "gusts of %.0f km/h" % g, cfg.forecast_lookahead_h))
            break
    return out


def exposure(pose: Pose, cal: Calibration, wind_from_deg: float) -> str:
    """How exposed a pose is to wind: 'safe', 'exposed' or 'facing_wind'."""
    az, el = sp.pose_to_direction(pose, cal)
    tilt_from_flat = 90.0 - el
    if tilt_from_flat < 15.0:
        return "safe"
    diff = abs((az - wind_from_deg + 180.0) % 360.0 - 180.0)
    return "facing_wind" if diff < 90.0 else "exposed"


class StowState(str, Enum):
    SAFE = "safe"
    COUNTDOWN = "countdown"
    STOWED = "stowed"
    SNOOZED = "snoozed"


@dataclass
class Event:
    kind: str                       # countdown_start, stow, resume, alert, override_warning, override_ended
    title: str = ""
    message: str = ""
    severity: str = "info"          # info | warning | severe
    wind_from_deg: float = 0.0
    seconds: float = 0.0


class HazardController:
    """Turns assessments into stow/resume decisions.

    ``update`` is called with each new assessment. ``now`` is wall-clock seconds
    (used for the user-facing countdown). ``data_time`` is the weather data time
    in seconds (used for the "safe for N minutes" resume rule, so demo time
    acceleration works).
    """

    SNOOZE_S = 600.0

    def __init__(self, cfg: HazardSettings, cal: Calibration):
        self.cfg = cfg
        self.cal = cal
        self.state = StowState.SAFE
        self.deadline: Optional[float] = None
        self.snooze_until: Optional[float] = None
        self.safe_since: Optional[float] = None
        self.last_assessment = Assessment()
        self.override_warned = False
        self.override_hazard_active = False
        self.hazard_stow_active = False
        self.stowed_at: Optional[float] = None

    STOW_GRACE_S = 5.0     # the device needs a moment to report the new mode

    def remaining(self, now: float) -> float:
        return max(0.0, (self.deadline - now)) if self.deadline is not None else 0.0

    # ------------------------------------------------------------ user actions
    def cancel_countdown(self, now: float) -> None:
        if self.state == StowState.COUNTDOWN:
            self.state = StowState.SNOOZED
            self.snooze_until = now + self.SNOOZE_S
            self.deadline = None

    def stow_now(self, wind_from: Optional[float] = None, now: Optional[float] = None) -> List[Event]:
        wf = self.last_assessment.wind_from_deg if wind_from is None else wind_from
        self.stowed_at = now
        self.state = StowState.STOWED
        self.deadline = None
        self.hazard_stow_active = True
        self.safe_since = None
        return [Event("stow", "Panel stowed", self.last_assessment.summary, "warning", wf)]

    def acknowledge_override_warning(self) -> None:
        self.override_warned = True

    # ----------------------------------------------------------------- update
    def update(self, a: Assessment, now: float, data_time: float,
               device_mode: DeviceMode, override_limit_interrupt: bool = True) -> List[Event]:
        events: List[Event] = []
        prev = self.last_assessment
        self.last_assessment = a

        # Just stowed: the device may still report the old mode for a moment. Don't act twice.
        if (self.state == StowState.STOWED and self.stowed_at is not None
                and now - self.stowed_at <= self.STOW_GRACE_S):
            return events

        # Manual override in effect: never stow silently unless SEVERE and allowed.
        if device_mode == DeviceMode.MANUAL:
            self.state = StowState.SAFE if self.state != StowState.STOWED else self.state
            self.deadline = None
            self.override_hazard_active = a.needs_stow
            if a.needs_stow:
                if a.level == Level.SEVERE and override_limit_interrupt:
                    events.append(Event("override_ended", "Manual override ended",
                                        "Severe conditions: " + a.summary + ". Stowing the panel.",
                                        "severe", a.wind_from_deg))
                    events += self.stow_now(a.wind_from_deg, now)
                elif not self.override_warned:
                    self.override_warned = True
                    events.append(Event("override_warning", "Hazard while overriding",
                                        a.summary, "warning", a.wind_from_deg))
            else:
                self.override_warned = False
            return events
        self.override_hazard_active = False
        self.override_warned = False

        if a.level == Level.WATCH and prev.level < Level.WATCH:
            events.append(Event("alert", "Weather watch", a.summary, "info", a.wind_from_deg))

        if self.state == StowState.SAFE:
            if a.needs_stow:
                if self.cfg.mode == "auto":
                    events.append(Event("alert", "Auto-stowing panel", a.summary,
                                        "warning", a.wind_from_deg))
                    events += self.stow_now(a.wind_from_deg, now)
                else:
                    self.state = StowState.COUNTDOWN
                    self.deadline = now + self.cfg.countdown_s
                    events.append(Event("countdown_start", "Hazard warning", a.summary,
                                        "warning", a.wind_from_deg, float(self.cfg.countdown_s)))

        elif self.state == StowState.COUNTDOWN:
            if not a.needs_stow:
                self.state = StowState.SAFE
                self.deadline = None
                events.append(Event("alert", "Hazard passed", "Stow cancelled automatically.", "info"))
            elif now >= (self.deadline or now):
                events.append(Event("alert", "Stowing panel", a.summary, "warning", a.wind_from_deg))
                events += self.stow_now(a.wind_from_deg, now)

        elif self.state == StowState.SNOOZED:
            if not a.needs_stow:
                self.state = StowState.SAFE
            elif self.snooze_until is not None and now >= self.snooze_until:
                self.state = StowState.SAFE      # ask again

        elif self.state == StowState.STOWED:
            if device_mode != DeviceMode.STOW and (
                    self.stowed_at is None or now - self.stowed_at > self.STOW_GRACE_S):
                # something else (user) moved the panel; stop managing it
                self.state = StowState.SAFE
                self.hazard_stow_active = False
            elif not a.needs_stow:
                if self.safe_since is None:
                    self.safe_since = data_time
                if data_time - self.safe_since >= self.cfg.resume_safe_minutes * 60.0:
                    self.state = StowState.SAFE
                    self.hazard_stow_active = False
                    self.safe_since = None
                    events.append(Event("resume", "Conditions safe",
                                        "Resuming automatic tracking.", "info"))
            else:
                self.safe_since = None
                # direction may have changed while stowed
                if abs((a.wind_from_deg - prev.wind_from_deg + 180) % 360 - 180) > 45:
                    events.append(Event("stow", "Re-stowing", "Wind direction changed.",
                                        "warning", a.wind_from_deg))
        return events


def stow_target(wind_from_deg: float, cal: Calibration) -> Pose:
    return sp.stow_pose(wind_from_deg, cal)
