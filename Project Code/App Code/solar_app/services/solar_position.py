"""Sun position (NOAA algorithm) and servo <-> direction conversions.

Pure Python with no Qt dependency so it can be ported to MicroPython.
Azimuths are compass degrees clockwise from north. Elevation is degrees above
the horizon (geometric, no atmospheric refraction).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional, Tuple

from ..core.models import Calibration, Pose


def _julian_day(dt: datetime) -> float:
    dt = dt.astimezone(timezone.utc)
    y, m = dt.year, dt.month
    day = dt.day + (dt.hour + (dt.minute + (dt.second + dt.microsecond / 1e6) / 60.0) / 60.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + day + b - 1524.5


def sun_position(dt: datetime, lat: float, lon: float) -> Tuple[float, float]:
    """Return (azimuth_deg, elevation_deg) of the sun. ``lon`` is east-positive."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    jd = _julian_day(dt)
    jc = (jd - 2451545.0) / 36525.0

    l0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360.0
    m = 357.52911 + jc * (35999.05029 - 0.0001537 * jc)
    e = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc)
    mr = math.radians(m)
    c = (math.sin(mr) * (1.914602 - jc * (0.004817 + 0.000014 * jc))
         + math.sin(2 * mr) * (0.019993 - 0.000101 * jc)
         + math.sin(3 * mr) * 0.000289)
    true_long = l0 + c
    omega = 125.04 - 1934.136 * jc
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    seconds = 21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))
    mean_obliq = 23.0 + (26.0 + seconds / 60.0) / 60.0
    obliq = mean_obliq + 0.00256 * math.cos(math.radians(omega))
    decl = math.asin(math.sin(math.radians(obliq)) * math.sin(math.radians(app_long)))

    y = math.tan(math.radians(obliq) / 2.0) ** 2
    l0r = math.radians(l0)
    eq_time = 4.0 * math.degrees(
        y * math.sin(2 * l0r) - 2 * e * math.sin(mr)
        + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
        - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr)
    )

    utc = dt.astimezone(timezone.utc)
    minutes = utc.hour * 60 + utc.minute + utc.second / 60.0 + utc.microsecond / 6e7
    tst = (minutes + eq_time + 4.0 * lon) % 1440.0
    ha = math.radians(tst / 4.0 - 180.0)

    latr = math.radians(lat)
    cos_zen = math.sin(latr) * math.sin(decl) + math.cos(latr) * math.cos(decl) * math.cos(ha)
    cos_zen = max(-1.0, min(1.0, cos_zen))
    zen = math.acos(cos_zen)
    elevation = 90.0 - math.degrees(zen)

    sin_zen = math.sin(zen)
    if sin_zen < 1e-9 or abs(math.cos(latr)) < 1e-9:
        azimuth = 180.0
    else:
        cos_az = (math.sin(latr) * cos_zen - math.sin(decl)) / (math.cos(latr) * sin_zen)
        az = math.degrees(math.acos(max(-1.0, min(1.0, cos_az))))
        azimuth = (az + 180.0) % 360.0 if math.degrees(ha) > 0 else (540.0 - az) % 360.0
    return azimuth, elevation


# ---------------------------------------------------------------- servo mapping

def pose_to_direction(pose: Pose, cal: Calibration) -> Tuple[float, float]:
    """Panel normal direction (azimuth, elevation) for the given servo angles."""
    delta = cal.tilt_sign * (pose.tilt - cal.tilt_flat_angle)   # degrees from flat
    az_base = (cal.base_heading_deg + cal.base_direction * pose.pan) % 360.0
    if delta >= 0:
        return az_base, 90.0 - delta
    return (az_base + 180.0) % 360.0, 90.0 + delta


def direction_to_pose(azimuth: float, elevation: float, cal: Calibration) -> Pose:
    """Servo angles that point the panel normal at (azimuth, elevation).

    Chooses between the direct pan angle and the opposite one (with the tilt
    servo passing flat), so every direction above the horizon is reachable
    with a 0-180 degree base sweep. Results are clamped to the servo limits.
    """
    elevation = max(0.0, min(90.0, elevation))
    pan = ((azimuth - cal.base_heading_deg) * cal.base_direction) % 360.0
    delta = 90.0 - elevation
    if pan > 180.0:
        pan = (pan - 180.0) % 360.0
        delta = -delta
    tilt = cal.tilt_flat_angle + cal.tilt_sign * delta
    return Pose(pan=cal.clamp_pan(pan), tilt=cal.clamp_tilt(tilt))


def angular_separation(az1: float, el1: float, az2: float, el2: float) -> float:
    """Great-circle angle (degrees) between two directions."""
    a1, e1, a2, e2 = map(math.radians, (az1, el1, az2, el2))
    c = math.sin(e1) * math.sin(e2) + math.cos(e1) * math.cos(e2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def sun_target_pose(dt: datetime, lat: float, lon: float, cal: Calibration,
                    min_elevation: float = 3.0) -> Optional[Pose]:
    """Ideal servo pose for the sun, or None when the sun is too low."""
    az, el = sun_position(dt, lat, lon)
    if el < min_elevation:
        return None
    return direction_to_pose(az, el, cal)


def pointing_error(pose: Pose, dt: datetime, lat: float, lon: float, cal: Calibration):
    """Return (total_deg, pan_error_deg, tilt_error_deg) versus the sun, or None at night."""
    az, el = sun_position(dt, lat, lon)
    if el < 0:
        return None
    paz, pel = pose_to_direction(pose, cal)
    total = angular_separation(paz, pel, az, el)
    ideal = direction_to_pose(az, el, cal)
    return total, pose.pan - ideal.pan, pose.tilt - ideal.tilt


def stow_pose(wind_from_deg: float, cal: Calibration) -> Pose:
    """Pose that hides the panel from a hazard coming from ``wind_from_deg``.

    The panel lies flat (plus the configured stow offset) and its tilt
    direction points downwind, so any residual tilt presents the back of the
    panel to the wind.
    """
    downwind = (wind_from_deg + 180.0) % 360.0
    offset = max(0.0, min(90.0, cal.stow_tilt_offset_deg))
    elevation = 90.0 - offset
    return direction_to_pose(downwind, elevation, cal)


def default_stow_pose(cal: Calibration) -> Pose:
    return Pose(pan=cal.clamp_pan(90.0), tilt=cal.clamp_tilt(cal.tilt_flat_angle))
