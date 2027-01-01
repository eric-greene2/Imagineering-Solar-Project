"""Main window: header, alert banner, the six tabs and the status bar."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import __version__
from ..core.controller import AppController
from ..core.models import DeviceMode
from ..services import hazard as hz
from .calibration_tab import CalibrationTab
from .live_tab import LiveTab
from .override_tab import OverrideTab
from .settings_tab import SettingsTab
from .stats_tab import StatsTab
from .theme import Theme, apply_theme, get_theme
from .weather_tab import WeatherTab
from .widgets import Banner, Toast

TAB_NAMES = [("Live Status", "\u2600\ufe0f"), ("Weather", "\U0001F324"), ("Override", "\U0001F39B"),
             ("Statistics", "\U0001F4C8"), ("Calibration", "\U0001F9ED"), ("Settings", "\u2699\ufe0f")]


class MainWindow(QMainWindow):
    def __init__(self, ctl: AppController):
        super().__init__()
        self.ctl = ctl
        self.theme = get_theme(ctl.settings.theme)
        self.setWindowTitle("Solar Panel Controller")
        self.resize(1240, 820)
        self.setMinimumSize(1020, 700)

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(14, 10, 14, 6)
        lay.setSpacing(8)

        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("title")
        self.tagline = QLabel()
        self.tagline.setObjectName("subtle")
        head.addWidget(self.title)
        head.addWidget(self.tagline)
        head.addStretch(1)
        self.help_btn = QPushButton("Shortcuts (F1)")
        self.help_btn.setToolTip("Show keyboard shortcuts")
        self.help_btn.clicked.connect(self.show_shortcuts)
        head.addWidget(self.help_btn)
        lay.addLayout(head)

        self.banner = Banner()
        lay.addWidget(self.banner)
        self.toast = Toast(self)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.live = LiveTab(ctl, self.theme)
        self.weather = WeatherTab(ctl, self.theme)
        self.override = OverrideTab(ctl, self.theme)
        self.stats = StatsTab(ctl, self.theme)
        self.calibration = CalibrationTab(ctl, self.theme)
        self.settings_tab = SettingsTab(ctl, self.theme)
        self.pages = [self.live, self.weather, self.override, self.stats, self.calibration, self.settings_tab]
        for page in self.pages:
            self.tabs.addTab(page, "")
        self._label_tabs()

        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self.version_label = QLabel("v%s" % __version__)
        self.version_label.setObjectName("subtle")
        self.statusBar().addPermanentWidget(self.version_label)
        self._conn_state, self._conn_msg = "connecting", "Connecting..."
        self._update_status()
        self._decorate()

        ctl.connection_changed.connect(self._on_connection)
        ctl.banner_changed.connect(self._update_banner)
        ctl.settings_changed.connect(self._settings_changed)
        ctl.device_rebuilt.connect(self._update_status)
        ctl.command_failed.connect(lambda m: self.toast.show_message(m, "error", 5000))
        ctl.notice.connect(self._on_notice)

        self._install_shortcuts()
        self._restore_window_state()

    # ------------------------------------------------------------- shortcuts
    SHORTCUTS = [
        ("Ctrl+1 \u2026 Ctrl+6", "Switch tab (Live, Weather, Override, Statistics, Calibration, Settings)"),
        ("Ctrl+Tab / Ctrl+Shift+Tab", "Next / previous tab"),
        ("F5", "Refresh the weather now"),
        ("F1", "Show this list"),
        ("Ctrl+Enter", "Override tab: apply the position"),
        ("Esc", "Override tab: discard slider changes"),
        ("Enter", "Override tab: set the typed time; Weather tab: search a place"),
        ("Ctrl+Q", "Quit"),
    ]

    def _install_shortcuts(self) -> None:
        for i in range(6):
            QShortcut(QKeySequence("Ctrl+%d" % (i + 1)), self, activated=lambda i=i: self.tabs.setCurrentIndex(i))
        QShortcut(QKeySequence("Ctrl+Tab"), self, activated=lambda: self._cycle(1))
        QShortcut(QKeySequence("Ctrl+Shift+Tab"), self, activated=lambda: self._cycle(-1))
        QShortcut(QKeySequence("F5"), self, activated=self._refresh_weather)
        QShortcut(QKeySequence("F1"), self, activated=self.show_shortcuts)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)

    def _cycle(self, step: int) -> None:
        self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def _refresh_weather(self) -> None:
        self.ctl.refresh_weather()
        self.ctl.notify("Refreshing the weather\u2026", "info")

    def show_shortcuts(self) -> None:
        rows = "".join("<tr><td style='padding-right:18px'><b>%s</b></td><td>%s</td></tr>" % r
                       for r in self.SHORTCUTS)
        QMessageBox.information(self, "Keyboard shortcuts", "<table>%s</table>" % rows)

    # --------------------------------------------------------- window memory
    def _restore_window_state(self) -> None:
        s = self.ctl.settings
        self.resize(max(1020, s.window_w), max(700, s.window_h))
        if s.window_x >= 0 and s.window_y >= 0:
            from PySide6.QtCore import QRect
            target = QRect(s.window_x, s.window_y, self.width(), self.height())
            if any(scr.availableGeometry().intersects(target) for scr in QApplication.screens()):
                self.move(s.window_x, s.window_y)
        if 0 <= s.last_tab < self.tabs.count():
            self.tabs.setCurrentIndex(s.last_tab)
        if s.window_maximized:
            self.showMaximized()

    def _save_window_state(self) -> None:
        s = self.ctl.settings
        s.window_maximized = self.isMaximized()
        g = self.normalGeometry() if self.isMaximized() else self.geometry()
        s.window_w, s.window_h, s.window_x, s.window_y = g.width(), g.height(), g.x(), g.y()
        s.last_tab = self.tabs.currentIndex()
        s.stats_range = self.stats.range_box.currentIndex()

    # ----------------------------------------------------------- confirmations
    def _on_notice(self, text: str, kind: str) -> None:
        self.toast.show_message(text, kind)
        self.statusBar().showMessage(text, 5000)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.toast.reposition()

    # ---------------------------------------------------------------- theming
    def _label_tabs(self) -> None:
        for i, (name, icon) in enumerate(TAB_NAMES):
            self.tabs.setTabText(i, ("%s  %s" % (icon, name)) if self.theme.eco else name)

    def _decorate(self) -> None:
        eco = self.theme.eco
        self.title.setText(("\U0001F33F " if eco else "") + "Solar Panel Controller")
        self.tagline.setText("Clean energy, following the sun" if eco else "")
        self._label_tabs()

    def _settings_changed(self) -> None:
        key = self.ctl.settings.theme
        if key != self.theme.key:
            self.set_theme(key)
        self._update_status()
        self._update_banner()

    def set_theme(self, key: str) -> None:
        app = QApplication.instance()
        self.theme = apply_theme(app, key)
        for page in self.pages:
            if hasattr(page, "apply_theme"):
                page.apply_theme(self.theme)
        self._decorate()
        self._update_banner()

    # ----------------------------------------------------------------- status
    def _on_connection(self, state: str, msg: str) -> None:
        self._conn_state, self._conn_msg = state, msg
        self._update_status()

    def _update_status(self) -> None:
        s = self.ctl.settings
        t = self.theme
        if s.demo_mode:
            if s.demo_weather == "live":
                color, text = t.warn, ("\u25CF Demo mode \u2014 simulated panel, real weather for %s"
                                       % s.location_name)
            else:
                color, text = t.warn, "\u25CF Demo mode \u2014 simulated panel and weather"
            if self._conn_state == "disconnected":
                color, text = t.severe, "\u25CF Demo device error: %s" % self._conn_msg
        elif self._conn_state == "connected":
            color, text = t.good, "\u25CF Connected to the panel"
        elif self._conn_state == "disconnected":
            color, text = t.severe, "\u25CF Not connected: %s" % self._conn_msg
        else:
            color, text = t.warn, "\u25CF Connecting..."
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: %s; font-weight: 600;" % color)

    # ----------------------------------------------------------------- banner
    def _update_banner(self) -> None:
        ctl, t = self.ctl, self.theme
        h = ctl.hazard
        tel = ctl.last_telemetry
        if h.state == hz.StowState.COUNTDOWN:
            import time as _t
            rem = int(round(h.remaining(_t.time())))
            self.banner.show_message(
                "Weather hazard: %s. Stowing the panel in %d s." % (ctl.assessment.summary, rem), t.severe,
                [("Stow now", ctl.stow_now), ("Cancel", ctl.cancel_countdown)])
            return
        if (tel is not None and tel.mode == DeviceMode.MANUAL and h.override_hazard_active
                and ctl.override_exposure() != "safe" and not ctl.override_kept):
            facing = ctl.override_exposure() == "facing_wind"
            self.banner.show_message(
                ("Your manual position faces into the wind. " if facing else "Your manual position is exposed. ")
                + "Hazard: %s." % ctl.assessment.summary, t.severe,
                [("Stow now", ctl.stow_now), ("Keep my position", ctl.keep_override_position)])
            return
        rem = ctl.override_remaining_s()
        if tel is not None and tel.mode == DeviceMode.MANUAL and rem is not None and rem <= 60:
            self.banner.show_message(
                "Manual override ends in %d s and the panel returns to automatic tracking." % int(rem), t.warn,
                [("+15 min", lambda: ctl.extend_override(15)), ("+1 h", lambda: ctl.extend_override(60)),
                 ("Cancel override", ctl.cancel_override)])
            return
        if tel is not None and tel.mode == DeviceMode.STOW:
            self.banner.show_message(
                "Panel is stowed for safety. Tracking resumes after %d min of safe weather."
                % ctl.settings.hazards.resume_safe_minutes, t.accent,
                [("Resume now", self._confirm_resume)])
            return
        self.banner.clear()

    def _confirm_resume(self) -> None:
        if self.ctl.assessment.needs_stow:
            r = QMessageBox.question(self, "Resume tracking?",
                                     "Weather hazard still detected: %s.\n\nResume anyway?" % self.ctl.assessment.summary)
            if r != QMessageBox.StandardButton.Yes:
                return
        self.ctl.return_to_auto()

    def closeEvent(self, event) -> None:
        s = self.ctl.settings
        tel = self.ctl.last_telemetry
        if (not s.demo_mode and tel is not None and tel.mode == DeviceMode.MANUAL
                and not getattr(self.ctl, "_closed", False)):
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Panel is in manual override")
            box.setText("The panel is still under manual control. If you close the app now it will stay "
                        "where it is and stop tracking the sun.")
            back = box.addButton("Return to automatic, then close", QMessageBox.ButtonRole.AcceptRole)
            keep = box.addButton("Close and leave it", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is back:
                try:
                    self.ctl.device.set_mode(DeviceMode.AUTO)
                except Exception:
                    pass
            elif clicked is not keep:
                event.ignore()
                return
        self._save_window_state()
        self.ctl.shutdown()
        super().closeEvent(event)
