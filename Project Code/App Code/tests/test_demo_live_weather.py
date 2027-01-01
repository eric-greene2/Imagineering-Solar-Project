"""Demo mode with real weather: a user-chosen location replaces the simulated weather only."""
from datetime import datetime, timedelta, timezone

import pytest

from solar_app.core.controller import AppController
from solar_app.core.models import DeviceMode, WeatherSnapshot
from solar_app.core.settings import SettingsStore
from solar_app.devices.simulated import SimulatedDevice, SimWorld
from solar_app.services import hazard as hz
from solar_app.ui.main_window import MainWindow
from solar_app.ui.theme import apply_theme


def snap(gust=15.0, wind=8.0, cloud=10.0, code=0, direction=200.0):
    return WeatherSnapshot(timestamp=datetime.now(timezone.utc), wind_speed_kmh=wind, wind_gust_kmh=gust,
                           wind_direction_deg=direction, precipitation_mm=0.0, cloud_cover_pct=cloud,
                           weather_code=code, temperature_c=5.0, forecast=[], source="open-meteo")


class FakeWeather:
    """Stands in for Open-Meteo. Returns a chosen snapshot per location."""

    def __init__(self):
        self.by_place = {}
        self.calls = []

    def __call__(self, lat, lon, retries=2):
        self.calls.append((round(lat, 3), round(lon, 3)))
        return self.by_place.get((round(lat, 3), round(lon, 3)), snap())


@pytest.fixture()
def env(qapp, qtbot, tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.settings.sim_speed = 60.0
    fake = FakeWeather()
    ctl = AppController(store, tmp_path)
    ctl.weather_service.fetch = fake
    apply_theme(qapp, "eco")
    win = MainWindow(ctl)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(lambda: ctl.last_telemetry is not None, timeout=5000)
    yield ctl, win, fake
    ctl.shutdown()


def test_setting_a_location_switches_demo_to_real_weather(env, qtbot):
    ctl, win, fake = env
    assert ctl.settings.demo_weather == "simulated" and not fake.calls
    sim_device = ctl.device
    sim_clock_before = ctl.world.sim_time
    fake.by_place[(39.013, -114.123)] = snap(gust=66.0, wind=41.0, direction=200.0)
    ctl.set_manual_location("Baker, Nevada, United States", 39.013, -114.123)
    qtbot.waitUntil(lambda: ctl.last_weather is not None and ctl.last_weather.source == "open-meteo",
                    timeout=5000)
    assert ctl.settings.demo_weather == "live" and (39.013, -114.123) in fake.calls
    # the rest of demo mode is untouched
    assert ctl.settings.demo_mode and ctl.device is sim_device and isinstance(ctl.device, SimulatedDevice)
    assert ctl.world.sim_time >= sim_clock_before
    assert (ctl.world.latitude, ctl.world.longitude) == (39.013, -114.123)    # sun follows the place too
    # real weather drives the hazard logic
    assert ctl.assessment.level == hz.Level.WARNING
    qtbot.waitUntil(lambda: ctl.hazard.state == hz.StowState.COUNTDOWN, timeout=5000)
    assert "real weather for Baker" in win.status_label.text()
    assert win.weather.sim_btn.isVisibleTo(win.weather)


def test_live_demo_weather_stows_the_simulated_panel_away_from_the_wind(env, qtbot):
    ctl, _, fake = env
    ctl.settings.hazards.mode = "auto"
    fake.by_place[(39.013, -114.123)] = snap(gust=95.0, wind=50.0, direction=200.0)
    ctl.set_manual_location("Baker", 39.013, -114.123)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.STOW, timeout=8000)
    assert ctl.hazard.state == hz.StowState.STOWED


def test_choosing_a_scenario_goes_back_to_simulated_weather(env, qtbot):
    ctl, win, fake = env
    ctl.set_manual_location("Baker", 39.013, -114.123)
    qtbot.waitUntil(lambda: ctl.settings.demo_weather == "live", timeout=3000)
    ctl.set_scenario("windstorm")
    assert ctl.settings.demo_weather == "simulated"
    qtbot.waitUntil(lambda: ctl.last_weather is not None and ctl.last_weather.source == "demo", timeout=5000)
    assert ctl.world.live_weather is None
    assert "simulated panel and weather" in win.status_label.text()


def test_back_to_simulated_button_and_settings_selector(env, qtbot):
    ctl, win, fake = env
    st = win.settings_tab
    st.wx_source_box.setCurrentIndex(st.wx_source_box.findData("live"))
    st._wx_source_changed(0)
    qtbot.waitUntil(lambda: ctl.last_weather is not None and ctl.last_weather.source == "open-meteo",
                    timeout=5000)
    assert ctl.settings.demo_weather == "live"
    win.weather.sim_btn.click()
    assert ctl.settings.demo_weather == "simulated"
    assert st.wx_source_box.currentData() == "simulated"


def test_switching_source_leaves_a_stale_stow(env, qtbot):
    ctl, _, fake = env
    ctl.settings.hazards.mode = "auto"
    ctl.set_scenario("storm")
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.STOW, timeout=15000)
    fake.by_place[(1.0, 2.0)] = snap()             # calm real weather
    ctl.set_manual_location("Calm place", 1.0, 2.0)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.AUTO, timeout=8000)
    assert ctl.hazard.state == hz.StowState.SAFE


def test_late_answer_for_an_old_location_is_ignored(env, qtbot):
    ctl, _, fake = env
    ctl.set_manual_location("Here", 10.0, 20.0)
    qtbot.waitUntil(lambda: ctl.last_weather is not None and ctl.last_weather.source == "open-meteo",
                    timeout=5000)
    before = ctl.last_weather
    ctl._on_weather_fetched(snap(gust=200.0), "", 55.0, 66.0)     # not the current place
    assert ctl.last_weather is before


def test_live_weather_choice_survives_restart(qapp, tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.settings.demo_weather = "live"
    store.save()
    ctl = AppController(SettingsStore(tmp_path / "settings.json"), tmp_path, poll=False)
    assert ctl.uses_live_weather() and ctl.settings.demo_mode
    ctl.shutdown()


@pytest.mark.parametrize("cover,code,expect", [
    (0, 0, "sun"), (100, 3, "dark"), (50, 2, "mixed"), (30, 63, "dark"), (10, 45, "dark"),
])
def test_real_cloud_cover_shades_the_simulated_panel(cover, code, expect):
    w = SimWorld(start=datetime(2024, 6, 20, 16, 0, tzinfo=timezone.utc))
    w.set_live_weather(snap(cloud=cover, code=code))
    beams = []
    for i in range(200):
        beams.append(w.cloud(w.sim_time + timedelta(seconds=30 * i))[0])
    if expect == "sun":
        assert min(beams) == 1.0
    elif expect == "dark":
        assert max(beams) == 0.0
    else:
        assert 0.0 in beams and max(beams) > 0.6


def test_app_sends_location_calibration_and_clock_to_a_real_panel(qapp, qtbot, tmp_path):
    from solar_app.devices import mock_server
    dev = SimulatedDevice(world=SimWorld())
    srv, _, dev = mock_server.start(dev)
    try:
        store = SettingsStore(tmp_path / "settings.json")
        s = store.settings
        s.demo_mode, s.pico_address, s.pico_port = False, "127.0.0.1", srv.server_address[1]
        s.latitude, s.longitude = 10.5, 20.25
        s.calibration.base_heading_deg = 123.0
        ctl = AppController(store, tmp_path)
        ctl.weather_service.fetch = FakeWeather()
        qtbot.waitUntil(lambda: dev.world.latitude == 10.5, timeout=8000)
        assert dev.world.longitude == 20.25 and dev.cal.base_heading_deg == 123.0
        # a calibration change is pushed again
        s.calibration.base_heading_deg = 200.0
        ctl.apply_settings()
        qtbot.waitUntil(lambda: dev.cal.base_heading_deg == 200.0, timeout=5000)
        assert isinstance(ctl._device_config()["unix_time"], int)
        ctl.shutdown()
    finally:
        srv.shutdown()


def test_no_clock_explanation():
    from solar_app.core.models import TrackerReason, TrackerState
    from solar_app.services.tracker import explain
    text = explain(TrackerReason(TrackerState.HOLD_DEADBAND, "hold_deadband", {"no_clock": 1, "difference": 0.01}))
    assert "well aligned" in text or "agree" in text
    assert "clock isn't set" in text
