"""The Pico's sun maths and tracker must behave exactly like the desktop app's versions."""
import math
import random
from datetime import datetime, timedelta, timezone

import pytest

import sunpos
import tracker as pico_tracker
from solar_app.core.models import Calibration, Pose
from solar_app.services import solar_position as app_sp
from solar_app.services.tracker import Tracker as AppTracker

PLACES = [(42.3601, -71.0589), (39.013, -114.123), (0.0, 0.0), (-33.87, 151.21), (64.8, -147.7), (51.5, 0.0)]


@pytest.mark.parametrize("lat,lon", PLACES)
def test_sun_position_matches_app(lat, lon):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rng = random.Random(1)
    for _ in range(300):
        t = start + timedelta(seconds=rng.randrange(0, 3 * 365 * 86400))
        a_az, a_el = app_sp.sun_position(t, lat, lon)
        p_az, p_el = sunpos.sun_position(int(t.timestamp()), lat, lon)
        assert p_el == pytest.approx(a_el, abs=0.01)
        if a_el > -5 and abs(lat) < 80:
            d = abs((p_az - a_az + 180) % 360 - 180)
            assert d < 0.05


def test_sun_position_reference_boston_solstice_noon():
    best = max((sunpos.sun_position(int(datetime(2026, 6, 21, 15, 0, tzinfo=timezone.utc).timestamp()) + m * 60,
                                    42.3601, -71.0589) for m in range(0, 180, 2)), key=lambda x: x[1])
    assert best[1] == pytest.approx(90 - 42.3601 + 23.44, abs=0.2)
    assert best[0] == pytest.approx(180.0, abs=1.5)


CALS = [dict(base_heading_deg=90.0, base_direction=1, tilt_flat_angle=90.0, tilt_sign=1),
        dict(base_heading_deg=270.0, base_direction=-1, tilt_flat_angle=80.0, tilt_sign=-1),
        dict(base_heading_deg=10.0, base_direction=1, tilt_flat_angle=100.0, tilt_sign=1)]


@pytest.mark.parametrize("c", CALS)
def test_pose_conversions_match_app(c):
    full = dict(c, pan_min=0.0, pan_max=180.0, tilt_min=0.0, tilt_max=180.0, stow_tilt_offset_deg=0.0)
    app_cal = Calibration(**full)
    for az in range(0, 360, 15):
        for el in (0, 10, 45, 80, 90):
            a = app_sp.direction_to_pose(az, el, app_cal)
            p = sunpos.direction_to_pose(az, el, full)
            assert p[0] == pytest.approx(a.pan, abs=1e-9) and p[1] == pytest.approx(a.tilt, abs=1e-9)
            assert sunpos.pose_to_direction(p[0], p[1], full) == pytest.approx(
                app_sp.pose_to_direction(a, app_cal), abs=1e-9)


def _trace(kind, seed):
    rng = random.Random(seed)

    def light(t, pan, sun_pan):
        slot = int(t // 30)
        r = random.Random(slot * 7919 + seed)
        if kind == "clear":
            beam, diffuse, skew = 1.0, 0.3, 0.0
        elif kind == "overcast":
            beam, diffuse, skew = 0.0, 0.3, 0.0
        else:
            beam, diffuse, skew = (1.0, 0.3, r.choice([-0.35, 0.35])) if r.random() < 0.25 else (0.0, 0.3, 0.0)
        s = math.tanh((sun_pan - pan) / 8.0)
        return (max(0.0, 0.5 * diffuse + beam * 0.5 * (1 - s) - skew + rng.gauss(0, 0.01)),
                max(0.0, 0.5 * diffuse + beam * 0.5 * (1 + s) + skew + rng.gauss(0, 0.01)))
    return light


@pytest.mark.parametrize("kind,offset", [("clear", 0.0), ("broken", 0.0), ("overcast", 0.0), ("clear", 12.0)])
def test_tracker_decisions_match_app_step_by_step(kind, offset):
    light = _trace(kind, 5)
    app, pico = AppTracker(), pico_tracker.Tracker()
    pose_a, pose_p = Pose(0.0, 90.0), (0.0, 90.0)
    hours, step = 8, 5
    for i in range(int(hours * 3600 / step)):
        t = i * step
        sun_pan = 180.0 * t / (hours * 3600.0)
        ff = max(0.0, min(180.0, sun_pan - offset))
        night = (i // 720) == 3 and (i % 720) < 60          # a short "night" each run to test parking
        left, right = light(t, pose_a.pan, sun_pan)
        da = app.update(t, left, right, pose_a, None if night else Pose(ff, 90.0), Pose(0.0, 90.0))
        pp, rp, moved_p = pico.update(t, left, right, pose_p, None if night else (ff, 90.0), (0.0, 90.0))
        assert (da.reason.state.value, da.reason.code, da.moved) == (rp.state, rp.code, moved_p), (i, t)
        assert pp[0] == pytest.approx(da.pose.pan) and pp[1] == pytest.approx(da.pose.tilt)
        if da.moved:
            pose_a, pose_p = da.pose, pp
    assert pico.bias_deg == pytest.approx(app.bias_deg)


def test_reason_codes_are_understood_by_the_app():
    from solar_app.core.models import TrackerState
    for state in (pico_tracker.TRACKING, pico_tracker.HOLD_CLOUDY, pico_tracker.HOLD_DEADBAND,
                  pico_tracker.HOLD_RATE_LIMIT, pico_tracker.PARKED_NIGHT, pico_tracker.STOWED, pico_tracker.MANUAL):
        TrackerState(state)
