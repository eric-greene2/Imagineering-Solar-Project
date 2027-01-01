from datetime import datetime, timedelta, timezone

import pytest

from solar_app.core.models import Calibration, DeviceMode, Pose, WeatherSnapshot
from solar_app.core.settings import HazardSettings
from solar_app.services import hazard as hz

T0 = datetime(2024, 6, 20, 15, 0, tzinfo=timezone.utc)


def wx(wind=10, gust=15, code=0, rain=0.0, direction=270, when=T0, forecast=None):
    return WeatherSnapshot(timestamp=when, wind_speed_kmh=wind, wind_gust_kmh=gust,
                           wind_direction_deg=direction, precipitation_mm=rain, cloud_cover_pct=20,
                           weather_code=code, temperature_c=20, forecast=forecast or [])


def test_assess_levels():
    cfg = HazardSettings()
    assert hz.assess(wx(), cfg).level == hz.Level.NONE
    assert hz.assess(wx(gust=65), cfg).level == hz.Level.WARNING
    assert hz.assess(wx(wind=45, gust=50), cfg).level == hz.Level.WARNING
    assert hz.assess(wx(gust=95), cfg).level == hz.Level.SEVERE
    assert hz.assess(wx(code=96), cfg).level == hz.Level.SEVERE        # hail
    assert hz.assess(wx(code=95), cfg).level == hz.Level.WARNING       # thunderstorm
    assert hz.assess(wx(rain=10), cfg).level == hz.Level.WATCH
    assert not hz.assess(wx(rain=10), cfg).needs_stow


def test_hail_setting_can_be_disabled():
    cfg = HazardSettings(stow_on_hail=False, stow_on_thunderstorm=False)
    assert hz.assess(wx(code=96), cfg).level == hz.Level.NONE


def test_rising_wind_gives_watch_and_forecast_gives_watch():
    cfg = HazardSettings()
    prev = wx(wind=8, when=T0)
    now = wx(wind=24, gust=30, when=T0 + timedelta(minutes=10))
    assert hz.assess(now, cfg, prev).level == hz.Level.WATCH
    fc = [{"wind_gust_kmh": 20}, {"wind_gust_kmh": 70, "weather_code": 1}]
    assert hz.assess(wx(forecast=fc), cfg).level == hz.Level.WATCH


@pytest.mark.parametrize("wind_from", [0, 90, 180, 270])
def test_exposure_classification(wind_from):
    cal = Calibration()
    flat = hz.stow_target(wind_from, cal)
    assert hz.exposure(flat, cal, wind_from) == "safe"
    into = sp_pose(wind_from, 40, cal)
    away = sp_pose(wind_from + 180, 40, cal)
    assert hz.exposure(into, cal, wind_from) == "facing_wind"
    assert hz.exposure(away, cal, wind_from) == "exposed"


def sp_pose(az, el, cal):
    from solar_app.services.solar_position import direction_to_pose
    return direction_to_pose(az % 360, el, cal)


def storm():
    return hz.assess(wx(gust=70), HazardSettings())


def test_countdown_then_stow():
    cfg = HazardSettings(mode="countdown", countdown_s=30)
    c = hz.HazardController(cfg, Calibration())
    ev = c.update(storm(), now=0, data_time=0, device_mode=DeviceMode.AUTO)
    assert [e.kind for e in ev] == ["countdown_start"]
    assert c.remaining(10) == pytest.approx(20)
    assert c.update(storm(), 10, 10, DeviceMode.AUTO) == []
    ev = c.update(storm(), 31, 31, DeviceMode.AUTO)
    assert "stow" in [e.kind for e in ev]
    assert c.state == hz.StowState.STOWED


def test_cancel_countdown_snoozes_then_asks_again():
    cfg = HazardSettings(mode="countdown", countdown_s=30)
    c = hz.HazardController(cfg, Calibration())
    c.update(storm(), 0, 0, DeviceMode.AUTO)
    c.cancel_countdown(5)
    assert c.state == hz.StowState.SNOOZED
    assert c.update(storm(), 100, 100, DeviceMode.AUTO) == []
    ev = c.update(storm(), 700, 700, DeviceMode.AUTO)    # snooze (600 s) elapsed -> state SAFE
    ev += c.update(storm(), 701, 701, DeviceMode.AUTO)
    assert "countdown_start" in [e.kind for e in ev]


def test_auto_mode_stows_immediately_without_prompt():
    c = hz.HazardController(HazardSettings(mode="auto"), Calibration())
    ev = c.update(storm(), 0, 0, DeviceMode.AUTO)
    kinds = [e.kind for e in ev]
    assert "stow" in kinds and "countdown_start" not in kinds
    stow_evt = [e for e in ev if e.kind == "stow"][0]
    assert stow_evt.wind_from_deg == 270


def test_countdown_cancelled_when_hazard_passes():
    c = hz.HazardController(HazardSettings(countdown_s=60), Calibration())
    c.update(storm(), 0, 0, DeviceMode.AUTO)
    safe = hz.assess(wx(), HazardSettings())
    c.update(safe, 5, 5, DeviceMode.AUTO)
    assert c.state == hz.StowState.SAFE


def test_resume_after_safe_period_only():
    cfg = HazardSettings(mode="auto", resume_safe_minutes=15)
    c = hz.HazardController(cfg, Calibration())
    c.update(storm(), 0, 0, DeviceMode.AUTO)
    safe = hz.assess(wx(), cfg)
    assert c.update(safe, 10, 100, DeviceMode.STOW) == []
    assert c.update(storm(), 20, 200, DeviceMode.STOW) == []   # relapse resets the timer
    assert c.update(safe, 30, 300, DeviceMode.STOW) == []
    ev = c.update(safe, 40, 300 + 15 * 60, DeviceMode.STOW)
    assert [e.kind for e in ev] == ["resume"]
    assert c.state == hz.StowState.SAFE


def test_override_warns_once_and_severe_interrupts():
    c = hz.HazardController(HazardSettings(), Calibration())
    ev = c.update(storm(), 0, 0, DeviceMode.MANUAL)
    assert [e.kind for e in ev] == ["override_warning"]
    assert c.update(storm(), 1, 1, DeviceMode.MANUAL) == []
    severe = hz.assess(wx(gust=120), HazardSettings())
    ev = c.update(severe, 2, 2, DeviceMode.MANUAL, override_limit_interrupt=True)
    assert [e.kind for e in ev] == ["override_ended", "stow"]


def test_severe_does_not_interrupt_when_setting_off():
    c = hz.HazardController(HazardSettings(), Calibration())
    severe = hz.assess(wx(gust=120), HazardSettings())
    ev = c.update(severe, 0, 0, DeviceMode.MANUAL, override_limit_interrupt=False)
    assert [e.kind for e in ev] == ["override_warning"]
