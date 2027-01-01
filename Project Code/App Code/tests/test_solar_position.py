from datetime import datetime, timedelta, timezone

import pytest

from solar_app.core.models import Calibration, Pose
from solar_app.services import solar_position as sp

BOSTON = (42.3601, -71.0589)


def _day_samples(year, month, day, step_min=2):
    start = datetime(year, month, day, 0, 0, tzinfo=timezone.utc)
    return [start + timedelta(minutes=i) for i in range(0, 24 * 60 + 1, step_min)]


def _peak(year, month, day):
    best = None
    for t in _day_samples(year, month, day):
        az, el = sp.sun_position(t, *BOSTON)
        if best is None or el > best[2]:
            best = (t, az, el)
    return best


@pytest.mark.parametrize("ymd,expected", [
    ((2024, 6, 20), 90 - 42.3601 + 23.44),   # June solstice
    ((2024, 12, 21), 90 - 42.3601 - 23.44),  # December solstice
])
def test_solstice_noon_elevation(ymd, expected):
    _, az, el = _peak(*ymd)
    assert el == pytest.approx(expected, abs=0.15)
    assert az == pytest.approx(180.0, abs=1.0)


def test_equinox_noon_elevation():
    _, _, el = _peak(2024, 3, 20)
    assert el == pytest.approx(90 - 42.3601, abs=0.5)


def test_morning_east_afternoon_west_and_night_below_horizon():
    noon, _, _ = _peak(2024, 6, 20)
    az_am, el_am = sp.sun_position(noon - timedelta(hours=3), *BOSTON)
    az_pm, el_pm = sp.sun_position(noon + timedelta(hours=3), *BOSTON)
    assert 60 < az_am < 140 and el_am > 20
    assert 220 < az_pm < 300 and el_pm > 20
    midnight = noon + timedelta(hours=12)
    assert sp.sun_position(midnight, *BOSTON)[1] < 0


def test_known_reference_equator_noon():
    # Equator, prime meridian, 21 March 2024 12:00 UTC: sun close to overhead.
    az, el = sp.sun_position(datetime(2024, 3, 20, 12, 0, tzinfo=timezone.utc), 0.0, 0.0)
    assert el > 85.0


@pytest.mark.parametrize("heading,direction,flat,sign", [
    (90, 1, 90, 1), (270, -1, 90, 1), (0, 1, 80, -1), (135, -1, 100, 1),
])
def test_direction_pose_round_trip(heading, direction, flat, sign):
    cal = Calibration(base_heading_deg=heading, base_direction=direction,
                      tilt_flat_angle=flat, tilt_sign=sign, tilt_min=-200, tilt_max=400)
    for az in range(0, 360, 20):
        for el in (5, 30, 60, 89):
            pose = sp.direction_to_pose(az, el, cal)
            assert 0 <= pose.pan <= 180
            paz, pel = sp.pose_to_direction(pose, cal)
            assert sp.angular_separation(paz, pel, az, el) < 0.01


def test_every_sky_direction_reachable_with_default_limits():
    cal = Calibration()
    for az in range(0, 360, 15):
        for el in (10, 45, 80):
            pose = sp.direction_to_pose(az, el, cal)
            paz, pel = sp.pose_to_direction(pose, cal)
            assert sp.angular_separation(paz, pel, az, el) < 0.01


def test_pointing_error_zero_when_aligned_and_none_at_night():
    cal = Calibration()
    noon, _, _ = _peak(2024, 6, 20)
    target = sp.sun_target_pose(noon, *BOSTON, cal)
    total, dpan, dtilt = sp.pointing_error(target, noon, *BOSTON, cal)
    assert total < 0.01 and abs(dpan) < 0.01 and abs(dtilt) < 0.01
    assert sp.sun_target_pose(noon + timedelta(hours=12), *BOSTON, cal) is None
    assert sp.pointing_error(Pose(90, 90), noon + timedelta(hours=12), *BOSTON, cal) is None


@pytest.mark.parametrize("wind_from", [0, 45, 90, 180, 270, 315])
def test_stow_pose_is_flat_and_faces_downwind(wind_from):
    cal = Calibration(stow_tilt_offset_deg=0.0)
    pose = sp.stow_pose(wind_from, cal)
    assert pose.tilt == pytest.approx(cal.tilt_flat_angle)
    # with an offset, the tilt direction points away from the wind
    cal2 = Calibration(stow_tilt_offset_deg=10.0)
    pose2 = sp.stow_pose(wind_from, cal2)
    az, el = sp.pose_to_direction(pose2, cal2)
    assert el == pytest.approx(80.0, abs=0.01)
    diff = abs(((az - (wind_from + 180)) + 180) % 360 - 180)
    assert diff < 0.01
