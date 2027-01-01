"""Replay synthetic light traces through the tracker policy."""
import math
import random

from solar_app.core.models import Pose, TrackerState
from solar_app.services.tracker import Tracker, TrackerConfig, explain

SAMPLE_S = 5.0
HOURS = 10


def run(cloud_fn, mount_offset=0.0, seed=1, hours=HOURS, cfg=None):
    """Simulate a day. Sun pan sweeps 0->180 deg. Returns metrics."""
    rng = random.Random(seed)
    tracker = Tracker(cfg or TrackerConfig())
    pose = Pose(0.0, 90.0)
    moves = 0
    errors = []
    states = {}
    steps = int(hours * 3600 / SAMPLE_S)
    for i in range(steps):
        t = i * SAMPLE_S
        true_sun = 180.0 * t / (hours * 3600.0)
        ff = Pose(max(0.0, min(180.0, true_sun - mount_offset)), 90.0)
        beam, diffuse, skew = cloud_fn(t, rng)
        m = true_sun - pose.pan
        s = math.tanh(m / 8.0)
        left = 0.5 * diffuse + beam * 0.5 * (1 - s) - skew
        right = 0.5 * diffuse + beam * 0.5 * (1 + s) + skew
        left += rng.gauss(0, 0.01)
        right += rng.gauss(0, 0.01)
        dec = tracker.update(t, max(0.0, left), max(0.0, right), pose, ff, Pose(0.0, 90.0))
        if dec.moved:
            moves += 1
            pose = dec.pose
        errors.append(abs(true_sun - pose.pan))
        states[dec.reason.state] = states.get(dec.reason.state, 0) + 1
    return {"moves": moves, "mean_err": sum(errors) / len(errors),
            "max_err": max(errors), "tracker": tracker, "states": states}


def clear(t, rng):
    return 1.0, 0.3, 0.0


def overcast(t, rng):
    return 0.0, 0.3, 0.0


def broken(t, rng):
    # short bright pockets (about 30-90 s) appearing at random, with a misleading skew
    slot = int(t // 30)
    r = random.Random(slot * 7919 + 3)
    if r.random() < 0.25:
        return 1.0, 0.3, r.choice([-0.35, 0.35])
    return 0.0, 0.3, 0.0


def test_clear_day_tracks_the_sun():
    res = run(clear)
    assert res["mean_err"] < 4.0
    assert res["max_err"] < 8.0
    assert res["moves"] < 200
    assert res["states"].get(TrackerState.TRACKING, 0) > 0


def test_broken_clouds_do_not_cause_chasing():
    res = run(broken)
    tr = res["tracker"]
    assert abs(tr.correction_deg) <= 3.0
    assert abs(tr.bias_deg) < 1.0
    assert res["mean_err"] < 8.0
    assert res["moves"] < 150          # roughly follows the sun path only
    assert res["states"].get(TrackerState.HOLD_CLOUDY, 0) > 0


def test_overcast_never_applies_sensor_correction():
    res = run(overcast)
    tr = res["tracker"]
    assert tr.correction_deg == 0.0 and tr.bias_deg == 0.0
    assert res["states"].get(TrackerState.HOLD_CLOUDY, 0) > 0.9 * sum(res["states"].values())
    assert res["mean_err"] < 8.0       # the calculated path alone keeps it close


def test_move_rate_respects_hourly_cap():
    cfg = TrackerConfig(max_moves_per_hour=6)
    res = run(clear, cfg=cfg, hours=3)
    assert res["moves"] <= 6 * 3 + 1


def test_slow_bias_learning_fixes_persistent_offset_under_clear_sky():
    res = run(clear, mount_offset=12.0, hours=8)
    tr = res["tracker"]
    assert tr.bias_deg > 4.0
    assert abs(tr.bias_deg) <= tr.cfg.bias_cap_deg
    assert res["mean_err"] < 6.0


def test_no_bias_learned_when_offset_seen_only_in_cloud():
    res = run(overcast, mount_offset=12.0, hours=8)
    assert res["tracker"].bias_deg == 0.0


def test_night_parks_and_is_explained():
    tr = Tracker()
    dec = tr.update(0.0, 0.0, 0.0, Pose(120.0, 30.0), None, Pose(0.0, 90.0))
    assert dec.reason.state == TrackerState.PARKED_NIGHT
    assert dec.pose.pan == 0.0
    assert "below the horizon" in explain(dec.reason)


def test_every_reason_code_has_an_explanation():
    from solar_app.core.models import TrackerReason
    for code in ["tracking_correction", "tracking_followpath", "tracking_confirming",
                 "hold_cloudy_dim", "hold_cloudy_variable", "hold_deadband", "hold_rate_limit",
                 "hold_cost", "parked_night", "stowed", "manual"]:
        text = explain(TrackerReason(TrackerState.TRACKING, code, {}, 10))
        assert len(text) > 20 and "Waiting for enough data" not in text
