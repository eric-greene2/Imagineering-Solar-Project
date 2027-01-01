"""Open-Meteo client (no API key needed) with a small on-disk cache."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import requests

from ..core.models import WeatherSnapshot

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
TIMEOUT_S = 10

CURRENT_VARS = ("temperature_2m,precipitation,weather_code,cloud_cover,wind_speed_10m,"
                "wind_direction_10m,wind_gusts_10m,is_day,shortwave_radiation")
HOURLY_VARS = ("temperature_2m,precipitation,weather_code,cloud_cover,wind_speed_10m,"
               "wind_gusts_10m,wind_direction_10m")


class WeatherError(Exception):
    pass


def _parse_time(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def parse_forecast(data: dict) -> WeatherSnapshot:
    """Convert an Open-Meteo /v1/forecast JSON response (timezone=UTC) into a snapshot."""
    try:
        cur = data["current"]
        snap = WeatherSnapshot(
            timestamp=_parse_time(cur["time"]),
            wind_speed_kmh=float(cur["wind_speed_10m"]),
            wind_gust_kmh=float(cur["wind_gusts_10m"]),
            wind_direction_deg=float(cur["wind_direction_10m"]),
            precipitation_mm=float(cur.get("precipitation", 0.0) or 0.0),
            cloud_cover_pct=float(cur.get("cloud_cover", 0.0) or 0.0),
            weather_code=int(cur.get("weather_code", 0) or 0),
            temperature_c=float(cur.get("temperature_2m", 0.0) or 0.0),
            radiation_wm2=float(cur.get("shortwave_radiation", 0.0) or 0.0),
            is_day=bool(cur.get("is_day", 1)),
            source="open-meteo",
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise WeatherError("Unexpected weather response: %s" % exc)
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    rows: List[dict] = []
    for i, t in enumerate(times):
        def get(name, default=0.0):
            arr = hourly.get(name) or []
            v = arr[i] if i < len(arr) else None
            return default if v is None else v
        rows.append({
            "time": _parse_time(t).isoformat(),
            "wind_speed_kmh": float(get("wind_speed_10m")),
            "wind_gust_kmh": float(get("wind_gusts_10m")),
            "wind_direction_deg": float(get("wind_direction_10m")),
            "precipitation_mm": float(get("precipitation")),
            "cloud_cover_pct": float(get("cloud_cover")),
            "weather_code": int(get("weather_code")),
            "temperature_c": float(get("temperature_2m")),
        })
    # keep rows from the current hour onward
    snap.forecast = [r for r in rows if _parse_time(r["time"]) >= snap.timestamp.replace(minute=0, second=0)][:24]
    return snap


def snapshot_to_json(s: WeatherSnapshot) -> dict:
    return {
        "timestamp": s.timestamp.isoformat(), "wind_speed_kmh": s.wind_speed_kmh,
        "wind_gust_kmh": s.wind_gust_kmh, "wind_direction_deg": s.wind_direction_deg,
        "precipitation_mm": s.precipitation_mm, "cloud_cover_pct": s.cloud_cover_pct,
        "weather_code": s.weather_code, "temperature_c": s.temperature_c,
        "radiation_wm2": s.radiation_wm2, "is_day": s.is_day, "forecast": s.forecast, "source": s.source,
    }


def snapshot_from_json(d: dict) -> WeatherSnapshot:
    d = dict(d)
    d["timestamp"] = _parse_time(d["timestamp"])
    return WeatherSnapshot(**d)


class WeatherService:
    def __init__(self, cache_path: Optional[Path] = None, session=None):
        self.cache_path = Path(cache_path) if cache_path else None
        self.session = session or requests
        self.last_snapshot: Optional[WeatherSnapshot] = None
        self.last_success_wall: Optional[float] = None
        self.last_error: Optional[str] = None
        self._load_cache()

    def fetch(self, lat: float, lon: float, retries: int = 2) -> WeatherSnapshot:
        params = {
            "latitude": "%.4f" % lat, "longitude": "%.4f" % lon, "current": CURRENT_VARS,
            "hourly": HOURLY_VARS, "forecast_hours": 25, "timezone": "UTC",
            "wind_speed_unit": "kmh", "precipitation_unit": "mm", "temperature_unit": "celsius",
        }
        last_exc: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                resp = self.session.get(FORECAST_URL, params=params, timeout=TIMEOUT_S)
                resp.raise_for_status()
                snap = parse_forecast(resp.json())
                self.last_snapshot = snap
                self.last_success_wall = time.time()
                self.last_error = None
                self._save_cache(snap)
                return snap
            except (requests.RequestException, ValueError, WeatherError) as exc:
                last_exc = exc
                time.sleep(0.4 * (attempt + 1))
        self.last_error = str(last_exc)
        raise WeatherError("Could not reach the weather service: %s" % last_exc)

    def geocode(self, query: str, count: int = 5) -> List[dict]:
        query = (query or "").strip()
        if not query:
            return []
        try:
            resp = self.session.get(GEOCODE_URL, params={"name": query, "count": count,
                                                         "language": "en", "format": "json"},
                                    timeout=TIMEOUT_S)
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except (requests.RequestException, ValueError) as exc:
            raise WeatherError("Location search failed: %s" % exc)
        out = []
        for r in results:
            parts = [r.get("name"), r.get("admin1"), r.get("country")]
            out.append({"name": ", ".join(p for p in parts if p),
                        "latitude": float(r["latitude"]), "longitude": float(r["longitude"])})
        return out

    # ------------------------------------------------------------------ cache
    def _save_cache(self, snap: WeatherSnapshot) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(snapshot_to_json(snap)), encoding="utf-8")
        except OSError:
            pass

    def _load_cache(self) -> None:
        if not self.cache_path or not self.cache_path.exists():
            return
        try:
            self.last_snapshot = snapshot_from_json(json.loads(self.cache_path.read_text(encoding="utf-8")))
            self.last_snapshot.source = "cached"
        except (OSError, ValueError, KeyError, TypeError):
            self.last_snapshot = None


WMO_TEXT = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Heavy freezing rain", 71: "Light snow", 73: "Snow",
    75: "Heavy snow", 77: "Snow grains", 80: "Rain showers", 81: "Heavy showers", 82: "Violent showers",
    85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorm", 96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}


def describe_code(code: int) -> str:
    return WMO_TEXT.get(int(code), "Weather code %d" % int(code))


def compass(deg: float) -> str:
    names = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return names[int((deg % 360) / 22.5 + 0.5) % 16]
