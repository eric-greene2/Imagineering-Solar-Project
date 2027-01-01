"""Shared data types used by the services, devices and UI."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DeviceMode(str, Enum):
    AUTO = "auto"
    MANUAL = "manual"
    STOW = "stow"


class TrackerState(str, Enum):
    TRACKING = "tracking"
    HOLD_CLOUDY = "hold_cloudy"
    HOLD_DEADBAND = "hold_deadband"
    HOLD_RATE_LIMIT = "hold_rate_limit"
    PARKED_NIGHT = "parked_night"
    STOWED = "stowed"
    MANUAL = "manual"

    @property
    def label(self) -> str:
        return {
            TrackerState.TRACKING: "Tracking the sun",
            TrackerState.HOLD_CLOUDY: "Holding (cloudy)",
            TrackerState.HOLD_DEADBAND: "Holding (well aligned)",
            TrackerState.HOLD_RATE_LIMIT: "Holding (saving energy)",
            TrackerState.PARKED_NIGHT: "Parked (night)",
            TrackerState.STOWED: "Stowed (hazard)",
            TrackerState.MANUAL: "Manual override",
        }[self]


@dataclass
class Calibration:
    """Maps servo angles (0-180) to real-world panel direction.

    Pan: the panel's tilt direction (compass azimuth) is
    ``base_heading_deg + base_direction * pan``.
    Tilt: ``tilt_flat_angle`` is the servo angle at which the panel lies flat.
    Moving away from it by ``d`` degrees (in ``tilt_sign`` direction) tilts the
    panel ``d`` degrees toward the pan azimuth. Negative values tilt it toward
    the opposite azimuth, so a 180 degree base sweep still covers the sky.
    """

    base_heading_deg: float = 90.0     # compass heading at pan = 0 (90 = east)
    base_direction: int = 1            # +1 clockwise (viewed from above), -1 counter-clockwise
    tilt_flat_angle: float = 90.0      # servo angle when the panel is flat
    tilt_sign: int = 1                 # +1 or -1
    pan_min: float = 0.0
    pan_max: float = 180.0
    tilt_min: float = 0.0
    tilt_max: float = 180.0
    stow_tilt_offset_deg: float = 0.0  # tilt away from flat while stowed (0 = flat)

    def clamp_pan(self, v: float) -> float:
        return max(self.pan_min, min(self.pan_max, v))

    def clamp_tilt(self, v: float) -> float:
        return max(self.tilt_min, min(self.tilt_max, v))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Calibration":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class Pose:
    pan: float
    tilt: float


@dataclass
class TrackerReason:
    """Machine-readable explanation of the current tracker state (for the (i) popup)."""

    state: TrackerState
    code: str
    values: Dict[str, float] = field(default_factory=dict)
    next_check_s: Optional[float] = None


@dataclass
class Telemetry:
    timestamp: datetime
    pan: float
    tilt: float
    mode: DeviceMode
    tracker: TrackerReason
    ldr_left: float          # 0..1 normalized light level
    ldr_right: float
    voltage_v: float
    current_a: float
    power_w: float
    comparison_power_w: Optional[float] = None   # second (fixed) panel, when connected
    firmware: str = "sim"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "pan": self.pan,
            "tilt": self.tilt,
            "mode": self.mode.value,
            "tracker_state": self.tracker.state.value,
            "tracker_code": self.tracker.code,
            "tracker_values": self.tracker.values,
            "next_check_s": self.tracker.next_check_s,
            "ldr_left": self.ldr_left,
            "ldr_right": self.ldr_right,
            "voltage_v": self.voltage_v,
            "current_a": self.current_a,
            "power_w": self.power_w,
            "comparison_power_w": self.comparison_power_w,
            "firmware": self.firmware,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Telemetry":
        ts = d.get("timestamp")
        stamp = datetime.fromisoformat(ts) if ts else utcnow()
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        state = TrackerState(d.get("tracker_state", TrackerState.TRACKING.value))
        reason = TrackerReason(
            state=state,
            code=d.get("tracker_code", ""),
            values=dict(d.get("tracker_values") or {}),
            next_check_s=d.get("next_check_s"),
        )
        return cls(
            timestamp=stamp,
            pan=float(d["pan"]),
            tilt=float(d["tilt"]),
            mode=DeviceMode(d.get("mode", "auto")),
            tracker=reason,
            ldr_left=float(d.get("ldr_left", 0.0)),
            ldr_right=float(d.get("ldr_right", 0.0)),
            voltage_v=float(d.get("voltage_v", 0.0)),
            current_a=float(d.get("current_a", 0.0)),
            power_w=float(d.get("power_w", 0.0)),
            comparison_power_w=d.get("comparison_power_w"),
            firmware=d.get("firmware", "unknown"),
        )


@dataclass
class WeatherSnapshot:
    timestamp: datetime
    wind_speed_kmh: float
    wind_gust_kmh: float
    wind_direction_deg: float       # direction the wind comes FROM
    precipitation_mm: float
    cloud_cover_pct: float
    weather_code: int
    temperature_c: float
    radiation_wm2: float = 0.0
    is_day: bool = True
    forecast: list = field(default_factory=list)  # list of dicts (hourly)
    source: str = "open-meteo"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    SEVERE = "severe"


@dataclass
class Alert:
    timestamp: datetime
    severity: Severity
    title: str
    message: str = ""
