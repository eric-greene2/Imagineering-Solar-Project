"""Persistent application settings (JSON file under %APPDATA%)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Optional

from .models import Calibration

APP_DIR_NAME = "SolarController"


def app_data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    p = Path(base) / APP_DIR_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class HazardSettings:
    sustained_wind_kmh: float = 40.0
    gust_kmh: float = 60.0
    emergency_gust_kmh: float = 90.0     # severe: can end a manual override automatically
    rising_wind_kmh_per_h: float = 15.0  # early warning on a fast rise
    heavy_rain_mm_h: float = 8.0
    stow_on_hail: bool = True
    stow_on_thunderstorm: bool = True
    mode: str = "countdown"              # "countdown" (warn then stow) or "auto" (stow immediately)
    countdown_s: int = 60
    resume_safe_minutes: int = 15        # conditions must stay safe this long before leaving stow
    forecast_lookahead_h: int = 3


@dataclass
class AppSettings:
    theme: str = "eco"                    # "eco" | "dark" | "basic"
    demo_mode: bool = True
    pico_address: str = "192.168.4.1"
    pico_port: int = 80
    poll_interval_s: float = 1.0
    units: str = "metric"                 # "metric" | "imperial"
    # location
    location_name: str = "Boston, MA (default)"
    latitude: float = 42.3601
    longitude: float = -71.0589
    use_device_location: bool = False
    # override
    override_limit_min: int = 30          # 0 = no limit
    override_hazard_interrupt: bool = True
    # demo
    sim_scenario: str = "clear"
    sim_speed: float = 1.0
    sim_mount_offset_deg: float = 3.0
    demo_weather: str = "simulated"       # "simulated" (scenario) | "live" (real weather at the chosen location)
    # window state (remembered between runs)
    window_w: int = 1240
    window_h: int = 820
    window_x: int = -1
    window_y: int = -1
    window_maximized: bool = False
    last_tab: int = 0
    stats_range: int = 1
    # history
    retention_days: int = 365
    hazards: HazardSettings = field(default_factory=HazardSettings)
    calibration: Calibration = field(default_factory=Calibration)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AppSettings":
        d = dict(d or {})
        hz = HazardSettings(**{k: v for k, v in (d.pop("hazards", {}) or {}).items()
                               if k in HazardSettings.__dataclass_fields__})
        cal = Calibration.from_dict(d.pop("calibration", {}) or {})
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__
                 and k not in ("hazards", "calibration")}
        return cls(hazards=hz, calibration=cal, **known)


class SettingsStore:
    """Loads and saves :class:`AppSettings`. Pass ``path`` to override (tests)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else app_data_dir() / "settings.json"
        self.settings = self.load()

    def load(self) -> AppSettings:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return AppSettings.from_dict(json.load(f))
        except (OSError, ValueError, TypeError):
            return AppSettings()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.settings.to_dict(), f, indent=2)
        os.replace(tmp, self.path)
