import pytest

from solar_app.core.controller import AppController
from solar_app.core.models import DeviceMode, Pose
from solar_app.core.settings import SettingsStore
from solar_app.services import hazard as hz
from solar_app.services import solar_position as sp
from solar_app.ui.main_window import MainWindow
from solar_app.ui.theme import apply_theme


@pytest.fixture()
def app_env(qapp, qtbot, tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.settings.sim_speed = 300.0
    ctl = AppController(store, tmp_path)
    apply_theme(qapp, "eco")
    win = MainWindow(ctl)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(lambda: ctl.last_telemetry is not None, timeout=5000)
    yield ctl, win
    ctl.shutdown()


def test_window_has_six_tabs_and_demo_default(app_env):
    ctl, win = app_env
    assert [win.tabs.tabText(i).split()[-1] for i in range(6)] == \
        ["Status", "Weather", "Override", "Statistics", "Calibration", "Settings"]
    assert ctl.settings.demo_mode is True
    assert "Demo mode" in win.status_label.text()


def test_theme_switching_removes_eco_decorations(app_env, qtbot):
    ctl, win = app_env
    assert "\U0001F33F" in win.title.text()
    for key in ("dark", "basic", "eco"):
        ctl.settings.theme = key
        ctl.apply_settings()
        assert win.theme.key == key
    ctl.settings.theme = "basic"
    ctl.apply_settings()
    assert "\U0001F33F" not in win.title.text() and win.tagline.text() == ""
    assert "\u2600" not in win.tabs.tabText(0)


def test_windstorm_countdown_then_stow_away_from_wind(app_env, qtbot):
    ctl, win = app_env
    ctl.settings.hazards.countdown_s = 10
    ctl.set_scenario("windstorm")
    qtbot.waitUntil(lambda: ctl.hazard.state == hz.StowState.COUNTDOWN, timeout=15000)
    win._update_banner()
    assert win.banner.isVisible() and "Stowing" in win.banner.label.text()
    ctl.stow_now()
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.STOW, timeout=5000)
    cal = ctl.settings.calibration
    qtbot.waitUntil(lambda: abs(ctl.last_telemetry.tilt - cal.tilt_flat_angle) < 0.5, timeout=8000)
    t = ctl.last_telemetry
    az, el = sp.pose_to_direction(Pose(t.pan, t.tilt), cal)
    assert el > 89.0


def test_auto_stow_setting_skips_prompt(app_env, qtbot):
    ctl, _ = app_env
    ctl.settings.hazards.mode = "auto"
    ctl.apply_settings()
    ctl.set_scenario("storm")
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.STOW, timeout=15000)
    assert ctl.hazard.state == hz.StowState.STOWED


def test_cancel_countdown_snoozes(app_env, qtbot):
    ctl, _ = app_env
    ctl.set_scenario("windstorm")
    qtbot.waitUntil(lambda: ctl.hazard.state == hz.StowState.COUNTDOWN, timeout=15000)
    ctl.cancel_countdown()
    assert ctl.hazard.state == hz.StowState.SNOOZED
    qtbot.wait(1500)
    assert ctl.last_telemetry.mode != DeviceMode.STOW


def test_override_time_limit_returns_to_auto(app_env, qtbot):
    import time
    ctl, _ = app_env
    ctl.settings.override_limit_min = 30
    ctl.set_manual(60, 100)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    assert 29 * 60 < ctl.override_remaining_s() <= 30 * 60
    ctl._override_deadline = time.time() - 1          # pretend the time ran out
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.AUTO, timeout=5000)
    assert ctl.override_remaining_s() is None
    assert any("time ran out" in a.title for a in ctl.alerts)


def test_override_timer_can_be_set_extended_shortened_removed_and_cancelled(app_env, qtbot):
    ctl, _ = app_env
    ctl.set_manual(60, 100, limit_min=20)                   # per-override limit beats the default
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    assert 19 * 60 < ctl.override_remaining_s() <= 20 * 60
    ctl.extend_override(40)
    assert 59 * 60 < ctl.override_remaining_s() <= 60 * 60
    ctl.extend_override(-30)
    assert 29 * 60 < ctl.override_remaining_s() <= 30 * 60
    ctl.set_override_time(7)
    assert 6 * 60 < ctl.override_remaining_s() <= 7 * 60
    ctl.set_override_time(0)                                # no limit
    assert ctl.override_remaining_s() is None and ctl.override_active()
    ctl.extend_override(10)                                 # adding to "no limit" starts a limit
    assert 9 * 60 < ctl.override_remaining_s() <= 10 * 60
    ctl.cancel_override()
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.AUTO, timeout=5000)
    assert ctl.override_remaining_s() is None
    assert any("cancelled" in a.title.lower() for a in ctl.alerts)


def test_override_with_no_limit_never_expires(app_env, qtbot):
    ctl, _ = app_env
    ctl.set_manual(60, 100, limit_min=0)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    qtbot.wait(2500)
    assert ctl.last_telemetry.mode == DeviceMode.MANUAL and ctl.override_remaining_s() is None


def test_override_tab_typed_times(app_env, qtbot):
    ctl, win = app_env
    ov = win.override
    ov.limit_box.setCurrentText("1h30")
    ov._apply()
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    assert 89 * 60 < ctl.override_remaining_s() <= 90 * 60
    assert ov.timer_box.isVisibleTo(ov) and not ov.limit_row.isVisibleTo(ov)
    ov.time_edit.setText("45")
    ov._add_time()
    assert 134 * 60 < ctl.override_remaining_s() <= 135 * 60
    ov.time_edit.setText("1:15")
    ov._set_time()
    assert 74 * 60 < ctl.override_remaining_s() <= 75 * 60
    seen = []
    ctl.notice.connect(lambda text, kind: seen.append((text, kind)))
    ov.time_edit.setText("banana")
    ov._set_time()
    assert seen[-1][1] == "error" and "banana" in seen[-1][0]
    assert 74 * 60 < ctl.override_remaining_s() <= 75 * 60        # unchanged by the bad input
    ov.time_edit.setText("0")
    ov._add_time()                                                  # adding zero is rejected
    assert seen[-1][1] == "error"
    ov._auto()                                                      # button cancels on the spot
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.AUTO, timeout=5000)
    assert ov.limit_row.isVisibleTo(ov)


def test_override_tab_bad_limit_blocks_apply(app_env, qtbot):
    ctl, win = app_env
    win.override.limit_box.setCurrentText("soon")
    win.override._apply()
    qtbot.wait(1500)
    assert ctl.last_telemetry.mode == DeviceMode.AUTO


def test_override_escape_discards_slider_changes(app_env, qtbot):
    ctl, win = app_env
    ov = win.override
    real = ctl.last_telemetry.pan
    ov.pan.set_value(real + 20)
    assert ov._edited
    ov._discard_edits()
    assert not ov._edited and abs(ov.pan.value() - ctl.last_telemetry.pan) < 1.0


def test_tab_shortcuts_and_window_memory(qapp, qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    store = SettingsStore(tmp_path / "settings.json")
    store.settings.last_tab = 3
    ctl = AppController(store, tmp_path)
    apply_theme(qapp, "eco")
    win = MainWindow(ctl)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(win.isVisible)
    assert win.tabs.currentIndex() == 3                       # last tab restored
    from PySide6.QtGui import QKeySequence, QShortcut
    keys = {s.key().toString(): s for s in win.findChildren(QShortcut)}
    for k in ("Ctrl+1", "Ctrl+6", "F1", "F5", "Ctrl+Q", "Ctrl+S", "Ctrl+Return", "Esc"):
        assert k in keys, k
    keys["Ctrl+2"].activated.emit()           # offscreen windows can't take real key focus
    assert win.tabs.currentIndex() == 1
    win._cycle(-1)
    assert win.tabs.currentIndex() == 0
    win.resize(1100, 740)
    win.tabs.setCurrentIndex(4)
    win.close()
    saved = SettingsStore(tmp_path / "settings.json").settings
    assert saved.last_tab == 4 and saved.window_w == 1100 and saved.window_h == 740


def test_settings_unsaved_indicator_instant_theme_and_reset(app_env, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    ctl, win = app_env
    st = win.settings_tab
    assert not st._dirty
    st.countdown.setValue(90)
    assert st._dirty and "unsaved" in st.msg.text().lower()
    st._save()
    assert not st._dirty and ctl.settings.hazards.countdown_s == 90
    st.theme_box.setCurrentIndex(st.theme_box.findData("dark"))
    st._theme_chosen(0)                                       # applies immediately, no Save needed
    assert win.theme.key == "dark" and not st._dirty
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    st._reset_all()
    assert ctl.settings.hazards.countdown_s == 60 and ctl.settings.theme == "eco" and win.theme.key == "eco"
    assert st.countdown.value() == 60


def test_activity_list_can_be_cleared(app_env):
    ctl, win = app_env
    ctl.add_alert(__import__("solar_app.core.models", fromlist=["Severity"]).Severity.INFO, "hello")
    assert win.live.alert_list.count() >= 1
    win.live._clear_alerts()
    assert win.live.alert_list.count() == 0 and len(ctl.alerts) == 0


def test_override_hazard_warning_and_banner(app_env, qtbot):
    ctl, win = app_env
    cal = ctl.settings.calibration
    ctl.settings.override_hazard_interrupt = False   # keep the override even when gusts turn extreme
    ctl.set_scenario("windstorm")
    wind_from = ctl.world.weather().wind_direction_deg
    pose = sp.direction_to_pose(wind_from, 40, cal)      # tilted into the wind
    ctl.set_manual(pose.pan, pose.tilt)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    qtbot.waitUntil(lambda: ctl.hazard.override_hazard_active, timeout=15000)
    qtbot.waitUntil(lambda: ctl.override_exposure() == "facing_wind", timeout=8000)
    win._update_banner()
    assert win.banner.isVisible() and "faces into the wind" in win.banner.label.text()
    assert any(a.title == "Hazard while overriding" for a in ctl.alerts)
    ctl.keep_override_position()
    win._update_banner()
    assert not win.banner.isVisible() or "faces into the wind" not in win.banner.label.text()


def test_severe_hazard_ends_override(app_env, qtbot):
    ctl, _ = app_env
    ctl.settings.override_hazard_interrupt = True
    ctl.set_manual(30, 100)
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.MANUAL, timeout=5000)
    ctl.set_scenario("storm")        # hail = severe
    qtbot.waitUntil(lambda: ctl.last_telemetry.mode == DeviceMode.STOW, timeout=20000)
    assert any(a.title == "Manual override ended" for a in ctl.alerts)


def test_demo_toggle_rebuilds_with_separate_history(app_env, qtbot, tmp_path):
    ctl, _ = app_env
    assert (tmp_path / "history_demo.db").exists()
    ctl.settings.demo_mode = False
    ctl.settings.pico_address = "127.0.0.1"
    ctl.settings.pico_port = 9      # nothing listens here
    ctl.apply_settings(rebuild=True)
    assert (tmp_path / "history.db").exists()
    qtbot.waitUntil(lambda: ctl.connection._state == "disconnected", timeout=15000)


def test_demo_clock_jump_gives_visible_confirmation(app_env, qtbot):
    ctl, win = app_env
    win.tabs.setCurrentIndex(5)
    seen = []
    ctl.notice.connect(lambda text, kind: seen.append((text, kind)))
    btn, base = win.settings_tab.jump_buttons["sunset"]
    qtbot.mouseClick(btn, __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.MouseButton.LeftButton)
    assert seen and seen[-1][1] == "success" and "sunset" in seen[-1][0]
    assert win.toast.isVisible() and "sunset" in win.toast.text()
    assert btn.text().startswith("\u2714")
    assert "Demo clock moved to sunset" in win.settings_tab.demo_msg.text()
    assert "sunset" in win.statusBar().currentMessage()
    qtbot.waitUntil(lambda: btn.text() == base, timeout=4000)     # button returns to normal


def test_scenario_speed_and_save_confirm(app_env, qtbot):
    ctl, win = app_env
    seen = []
    ctl.notice.connect(lambda text, kind: seen.append(text))
    st = win.settings_tab
    st.scenario_box.setCurrentIndex(st.scenario_box.findData("overcast"))
    st._scenario_changed(0)
    st.speed_box.setCurrentIndex(2)
    st._speed_changed(0)
    st._save()
    assert any("Scenario set" in s for s in seen)
    assert any("Clock speed" in s for s in seen)
    assert any("Settings saved" in s for s in seen)
    assert "Scenario changed" in st.demo_msg.text() or "Clock speed" in st.demo_msg.text()


def test_live_tab_shows_info_and_sun_deviation(app_env):
    ctl, win = app_env
    assert win.live.state_label.text() != "--"
    assert "Sun:" in win.live.sun_label.text() or "below" in win.live.sun_label.text()
    from solar_app.services.tracker import explain
    assert len(explain(ctl.last_telemetry.tracker)) > 20
