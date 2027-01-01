"""Unit formatting helpers (metric / imperial)."""
from __future__ import annotations


def speed(kmh: float, units: str) -> str:
    if units == "imperial":
        return "%.0f mph" % (kmh * 0.621371)
    return "%.0f km/h" % kmh


def speed_value(kmh: float, units: str) -> float:
    return kmh * 0.621371 if units == "imperial" else kmh


def speed_unit(units: str) -> str:
    return "mph" if units == "imperial" else "km/h"


def temp(c: float, units: str) -> str:
    if units == "imperial":
        return "%.0f\u00b0F" % (c * 9 / 5 + 32)
    return "%.0f\u00b0C" % c


def format_duration(seconds: float) -> str:
    """'45 s', '12 min', '1 h 30 min' (rounded to the nearest sensible unit)."""
    seconds = max(0, int(round(seconds)))
    if seconds < 90:
        return "%d s" % seconds
    minutes = int(round(seconds / 60.0))
    if minutes < 60:
        return "%d min" % minutes
    h, m = divmod(minutes, 60)
    return "%d h" % h if m == 0 else "%d h %d min" % (h, m)


def parse_duration_minutes(text: str):
    """Parse typed durations into minutes: '45', '45m', '1h', '1h30', '1:30', '90 min', '1.5h'.

    Returns a float, or None if the text is not understood. '0', 'none' and 'off' give 0.
    """
    import re
    t = (text or "").strip().lower().replace(",", ".")
    if not t:
        return None
    if t in ("none", "off", "no limit", "unlimited", "0"):
        return 0.0
    m = re.fullmatch(r"(\d+):(\d{1,2})", t)
    if m:
        return int(m.group(1)) * 60.0 + int(m.group(2))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?\s*(?:(\d+)\s*m?(?:in(?:utes?)?)?)?", t)
    if m:
        return float(m.group(1)) * 60.0 + (int(m.group(2)) if m.group(2) else 0)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:m|min|mins|minutes?)?", t)
    if m:
        return float(m.group(1))
    return None


def precip(mm: float, units: str) -> str:
    if units == "imperial":
        return "%.2f in" % (mm / 25.4)
    return "%.1f mm" % mm
