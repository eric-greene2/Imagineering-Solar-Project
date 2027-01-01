from datetime import datetime, timezone
from unittest import mock

import pytest

from solar_app.core.models import DeviceMode, Pose, TrackerState
from solar_app.devices.simulated import SimulatedDevice, SimWorld, SCENARIOS


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(scenario="clear", speed=1.0, **kw):
    world = SimWorld(scenario=scenario, speed=speed,
                     start=datetime(2024, 6, 20, 9, 0, tzinfo=timezone.utc))
    clock = FakeClock()
    patcher = mock.patch("solar_app.devices.simulated.time.monotonic", clock)
    patcher.start()
    dev = SimulatedDevice(world=world, **kw)
    return dev, world, clock, patcher


def run_hours(dev, world, clock, hours, poll_real_s=1.0):
    """Advance the sim by calling get_telemetry, with the real clock stepping poll_real_s."""
    sim_seconds = hours * 3600.0
    real_total = sim_seconds / world.speed
    out = []
    for _ in range(int(real_total / poll_real_s)):
        clock.t += poll_real_s
        out.append(dev.get_telemetry())
    return out


def test_full_clear_day_power_and_comparison():
    dev, world, clock, p = make(speed=1800.0)  # 30 sim-min per second
    try:
        world.jump_to("sunrise")
        tel = run_hours(dev, world, clock, 14)
        assert max(t.power_w for t in tel) > 2.5
        # tracker beats the fixed panel over a clear day
        tracked = sum(t.power_w for t in tel)
        fixed = sum(t.comparison_power_w for t in tel)
        assert tracked > fixed
        # no power at night
        world.jump_to("night")
        night = run_hours(dev, world, clock, 1)
        assert max(t.power_w for t in night) < 0.01
    finally:
        p.stop()


def test_overcast_holds_and_reports_cloudy():
    dev, world, clock, p = make(scenario="overcast", speed=600.0)
    try:
        world.jump_to("morning")
        tel = run_hours(dev, world, clock, 3)
        assert any(t.tracker.state == TrackerState.HOLD_CLOUDY for t in tel)
        assert dev.tracker.correction_deg == 0.0
    finally:
        p.stop()


def test_manual_and_stow_modes_hold_position():
    dev, world, clock, p = make(speed=60.0)
    try:
        world.jump_to("noon")
        run_hours(dev, world, clock, 0.1)
        dev.set_position(40, 120)
        tel = run_hours(dev, world, clock, 0.2)
        assert tel[-1].mode == DeviceMode.MANUAL
        assert tel[-1].pan == pytest.approx(40, abs=0.01) and tel[-1].tilt == pytest.approx(120, abs=0.01)
        assert tel[-1].tracker.state == TrackerState.MANUAL
        dev.stow(Pose(10, 90))
        tel = run_hours(dev, world, clock, 0.2)
        assert tel[-1].mode == DeviceMode.STOW and tel[-1].tracker.state == TrackerState.STOWED
        dev.set_mode(DeviceMode.AUTO)
        tel = run_hours(dev, world, clock, 0.5)
        assert tel[-1].mode == DeviceMode.AUTO
    finally:
        p.stop()


def test_servo_positions_are_clamped():
    dev, world, clock, p = make()
    try:
        dev.set_position(500, -40)
        t = run_hours(dev, world, clock, 0.05)[-1]
        assert 0 <= t.pan <= 180 and 0 <= t.tilt <= 180
    finally:
        p.stop()


def test_weather_scenarios_ramp_and_forecast():
    w = SimWorld(scenario="windstorm", start=datetime(2024, 6, 20, 15, 0, tzinfo=timezone.utc))
    calm = w.weather()
    w.advance(10 * 60)
    stormy = w.weather()
    assert stormy.wind_gust_kmh > calm.wind_gust_kmh + 30
    assert len(stormy.forecast) == 24
    w.set_scenario("storm")
    w.advance(10 * 60)
    assert w.weather().weather_code in (95, 96, 99)
    assert set(SCENARIOS) >= {"clear", "broken", "overcast", "windstorm", "storm"}


def test_telemetry_dict_round_trip():
    dev, world, clock, p = make()
    try:
        t = run_hours(dev, world, clock, 0.01)[-1]
        from solar_app.core.models import Telemetry
        t2 = Telemetry.from_dict(t.to_dict())
        assert t2.pan == t.pan and t2.mode == t.mode and t2.tracker.state == t.tracker.state
    finally:
        p.stop()
