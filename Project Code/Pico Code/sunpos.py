# Sun position (NOAA algorithm) and conversion between servo angles and panel direction.
# Same maths as the desktop app (solar_app/services/solar_position.py), written for MicroPython.
# Azimuth: compass degrees clockwise from north. Elevation: degrees above the horizon.
import math


# MicroPython on the Pico uses 32-bit floats (about 7 significant digits). A Unix time such as
# 1.8e9 would lose about 2 minutes of precision, so the date is split into a whole day number
# (an exact integer) and the time of day before any floating-point maths.
_K_L0 = 36000.76983 / 36525.0     # mean longitude, degrees per day
_K_M = 35999.05029 / 36525.0      # mean anomaly, degrees per day
_J2000_DAY = 10957                # 2000-01-01 is Unix day 10957; J2000.0 is noon on that day


def sun_position(unix_seconds, lat, lon):
    """Return (azimuth, elevation) of the sun. ``lon`` is east-positive. Pass an int for best accuracy."""
    day = int(unix_seconds // 86400)
    sod = unix_seconds - day * 86400              # seconds into the UTC day
    nd = day - _J2000_DAY                         # whole days since 2000-01-01 (exact)
    fr = sod / 86400.0 - 0.5                      # fraction of a day relative to noon
    jc = (nd + fr) / 36525.0                      # Julian centuries (only used for small terms)

    l0 = (280.46646 + (_K_L0 * nd) % 360.0 + _K_L0 * fr + 0.0003032 * jc * jc) % 360.0
    m = 357.52911 + (_K_M * nd) % 360.0 + _K_M * fr - 0.0001537 * jc * jc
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
        - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr))

    minutes = sod / 60.0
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


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def clamp_pose(pan, tilt, cal):
    return (clamp(pan, cal["pan_min"], cal["pan_max"]), clamp(tilt, cal["tilt_min"], cal["tilt_max"]))


def pose_to_direction(pan, tilt, cal):
    """Panel normal (azimuth, elevation) for the given servo angles."""
    delta = cal["tilt_sign"] * (tilt - cal["tilt_flat_angle"])
    az_base = (cal["base_heading_deg"] + cal["base_direction"] * pan) % 360.0
    if delta >= 0:
        return az_base, 90.0 - delta
    return (az_base + 180.0) % 360.0, 90.0 + delta


def direction_to_pose(azimuth, elevation, cal):
    """Servo angles (pan, tilt) that point the panel at (azimuth, elevation), within the servo limits."""
    elevation = clamp(elevation, 0.0, 90.0)
    pan = ((azimuth - cal["base_heading_deg"]) * cal["base_direction"]) % 360.0
    delta = 90.0 - elevation
    if pan > 180.0:
        pan = (pan - 180.0) % 360.0
        delta = -delta
    tilt = cal["tilt_flat_angle"] + cal["tilt_sign"] * delta
    return clamp_pose(pan, tilt, cal)
