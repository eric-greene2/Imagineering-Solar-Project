"""Settings tab: appearance, demo mode, connection, weather protection, override and history."""
from __future__ import annotations

import threading

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from ..core.controller import AppController
from ..devices.base import DeviceError
from ..devices.http_device import HttpDevice
from ..devices.simulated import SCENARIOS
from .theme import THEMES, Theme
from .widgets import subtle_label, title_label

SPEEDS = [("Real time (1x)", 1.0), ("10x", 10.0), ("1 minute per second (60x)", 60.0),
          ("5 minutes per second (300x)", 300.0), ("10 minutes per second (600x)", 600.0)]
JUMPS = [("Sunrise", "sunrise"), ("Morning", "morning"), ("Noon", "noon"), ("Afternoon", "afternoon"),
         ("Sunset", "sunset"), ("Night", "night")]


class SettingsTab(QWidget):
    _test_done = Signal(bool, str)

    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        self.heading = title_label("Settings")
        outer.addWidget(self.heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # ---- appearance
        g = QGroupBox("Appearance")
        f = QFormLayout(g)
        self.theme_box = QComboBox()
        for key, t in THEMES.items():
            self.theme_box.addItem(t.label, key)
        self.units_box = QComboBox()
        self.units_box.addItem("Metric (km/h, \u00b0C, mm)", "metric")
        self.units_box.addItem("Imperial (mph, \u00b0F, in)", "imperial")
        f.addRow("Theme", self.theme_box)
        f.addRow("Units", self.units_box)
        lay.addWidget(g)

        # ---- demo
        g = QGroupBox("Demo mode (simulated data)")
        v = QVBoxLayout(g)
        self.demo_check = QCheckBox("Use simulated data instead of a real panel")
        v.addWidget(self.demo_check)
        v.addWidget(subtle_label("Demo mode runs a simulated panel, sun, clouds and weather so you can try "
                                 "every feature before the hardware is finished. Demo and real data are "
                                 "stored separately."))
        f = QFormLayout()
        self.scenario_box = QComboBox()
        for k, label in SCENARIOS.items():
            self.scenario_box.addItem(label, k)
        self.scenario_box.activated.connect(self._scenario_changed)
        self.speed_box = QComboBox()
        for label, val in SPEEDS:
            self.speed_box.addItem(label, val)
        self.speed_box.activated.connect(self._speed_changed)
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(-15, 15)
        self.offset_spin.setSuffix("\u00b0")
        self.offset_spin.setDecimals(1)
        self.wx_source_box = QComboBox()
        self.wx_source_box.addItem("Simulated (use the scenario below)", "simulated")
        self.wx_source_box.addItem("Real weather at my chosen location", "live")
        self.wx_source_box.setToolTip("Real weather drives hazard warnings, stowing and cloud shading. "
                                      "The panel, clock and sun stay simulated.")
        self.wx_source_box.activated.connect(self._wx_source_changed)
        f.addRow("Weather", self.wx_source_box)
        self.wx_source_note = subtle_label()
        f.addRow(self.wx_source_note)
        f.addRow("Scenario", self.scenario_box)
        f.addRow("Clock speed", self.speed_box)
        f.addRow("Simulated mounting error", self.offset_spin)
        v.addLayout(f)
        jr = QHBoxLayout()
        jr.addWidget(QLabel("Jump to:"))
        self.jump_buttons = {}
        for label, key in JUMPS:
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, k=key, lb=label: self._jump(k, lb))
            jr.addWidget(b)
            self.jump_buttons[key] = (b, label)
        jr.addStretch(1)
        v.addLayout(jr)
        self.demo_msg = QLabel()
        self.demo_msg.setWordWrap(True)
        v.addWidget(self.demo_msg)
        lay.addWidget(g)
        self.demo_widgets = (self.scenario_box, self.speed_box, self.wx_source_box)

        # ---- connection
        g = QGroupBox("Connection to the panel (Raspberry Pi Pico 2 W)")
        f = QFormLayout(g)
        self.addr_edit = QLineEdit()
        self.addr_edit.setPlaceholderText("e.g. 192.168.1.50")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.poll_spin = QDoubleSpinBox()
        self.poll_spin.setRange(0.5, 30)
        self.poll_spin.setSuffix(" s")
        row = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test_connection)
        self.test_label = subtle_label()
        row.addWidget(self.test_btn)
        row.addWidget(self.test_label, 1)
        f.addRow("Address", self.addr_edit)
        f.addRow("Port", self.port_spin)
        f.addRow("Update every", self.poll_spin)
        f.addRow(row)
        lay.addWidget(g)

        # ---- weather protection
        g = QGroupBox("Weather protection")
        f = QFormLayout(g)
        self.haz_mode = QComboBox()
        self.haz_mode.addItem("Warn me first, then stow after a countdown", "countdown")
        self.haz_mode.addItem("Stow automatically, no prompt", "auto")
        self.countdown = QSpinBox()
        self.countdown.setRange(10, 600)
        self.countdown.setSuffix(" s")
        self.wind_spin = QDoubleSpinBox()
        self.wind_spin.setRange(10, 200)
        self.wind_spin.setSuffix(" km/h")
        self.gust_spin = QDoubleSpinBox()
        self.gust_spin.setRange(10, 250)
        self.gust_spin.setSuffix(" km/h")
        self.emerg_spin = QDoubleSpinBox()
        self.emerg_spin.setRange(20, 300)
        self.emerg_spin.setSuffix(" km/h")
        self.hail_check = QCheckBox("Stow for hail")
        self.thunder_check = QCheckBox("Stow for thunderstorms")
        self.resume_spin = QSpinBox()
        self.resume_spin.setRange(1, 240)
        self.resume_spin.setSuffix(" min")
        f.addRow("When a hazard is found", self.haz_mode)
        f.addRow("Warning countdown", self.countdown)
        f.addRow("Sustained wind limit", self.wind_spin)
        f.addRow("Gust limit", self.gust_spin)
        f.addRow("Extreme gust limit", self.emerg_spin)
        f.addRow(self.hail_check)
        f.addRow(self.thunder_check)
        f.addRow("Resume tracking after safe for", self.resume_spin)
        lay.addWidget(g)

        # ---- override
        g = QGroupBox("Manual override")
        f = QFormLayout(g)
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 1440)
        self.limit_spin.setSuffix(" min")
        self.limit_spin.setSpecialValueText("No limit")
        self.interrupt_check = QCheckBox("Extreme hazards end a manual override and stow the panel")
        f.addRow("Time limit", self.limit_spin)
        f.addRow(self.interrupt_check)
        lay.addWidget(g)

        # ---- history
        g = QGroupBox("History")
        f = QFormLayout(g)
        self.retention_spin = QSpinBox()
        self.retention_spin.setRange(7, 3650)
        self.retention_spin.setSuffix(" days")
        f.addRow("Keep history for", self.retention_spin)
        lay.addWidget(g)
        lay.addStretch(1)

        bar = QHBoxLayout()
        save = QPushButton("Save settings")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        revert = QPushButton("Revert")
        revert.clicked.connect(self.load)
        self.msg = subtle_label()
        bar.addWidget(save)
        bar.addWidget(revert)
        bar.addWidget(self.msg, 1)
        outer.addLayout(bar)

        reset_all = QPushButton("Reset all settings")
        reset_all.setToolTip("Restore every setting, including calibration, to its default")
        reset_all.clicked.connect(self._reset_all)
        bar.addWidget(reset_all)

        self._loading = False
        self._dirty = False
        self._test_done.connect(self._on_test_done)
        self.demo_check.toggled.connect(self._demo_toggled)
        self.theme_box.activated.connect(self._theme_chosen)
        ctl.settings_changed.connect(self._sync_wx_source)
        # anything on the form (except the instantly-applied theme, scenario and speed) marks unsaved changes
        for sig in (self.units_box.currentIndexChanged, self.demo_check.toggled, self.offset_spin.valueChanged,
                    self.addr_edit.textChanged, self.port_spin.valueChanged, self.poll_spin.valueChanged,
                    self.haz_mode.currentIndexChanged, self.countdown.valueChanged,
                    self.wind_spin.valueChanged, self.gust_spin.valueChanged, self.emerg_spin.valueChanged,
                    self.hail_check.toggled, self.thunder_check.toggled, self.resume_spin.valueChanged,
                    self.limit_spin.valueChanged, self.interrupt_check.toggled,
                    self.retention_spin.valueChanged):
            sig.connect(self._mark_dirty)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self._save)
        self.load()

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme

    # ------------------------------------------------------------------ load
    def _mark_dirty(self, *_args) -> None:
        if self._loading:
            return
        self._dirty = True
        self.msg.setText("\u25CF You have unsaved changes (Ctrl+S to save)")
        self.msg.setStyleSheet("color: %s; font-weight: 600;" % self.theme.warn)

    def _theme_chosen(self, _i: int) -> None:
        key = self.theme_box.currentData()
        self.ctl.settings.theme = key
        self.ctl.apply_settings()
        self.ctl.notify("Theme changed to %s" % self.theme_box.currentText())

    def _reset_all(self) -> None:
        r = QMessageBox.question(self, "Reset all settings",
                                 "Restore every setting, including calibration and weather limits, to its default?")
        if r != QMessageBox.StandardButton.Yes:
            return
        from ..core.settings import AppSettings
        self.ctl.store.settings = AppSettings()
        self.ctl.apply_settings(rebuild=True)
        self.load()
        self.msg.setText("\u2714 All settings restored to defaults")
        self.msg.setStyleSheet("color: %s; font-weight: 600;" % self.theme.good)
        self.ctl.notify("All settings restored to defaults")

    def load(self) -> None:
        self._loading = True
        try:
            self._load_values()
        finally:
            self._loading = False
        self._dirty = False
        self.msg.setText("")

    def _load_values(self) -> None:
        s = self.ctl.settings
        self.theme_box.setCurrentIndex(max(0, self.theme_box.findData(s.theme)))
        self.units_box.setCurrentIndex(max(0, self.units_box.findData(s.units)))
        self.demo_check.blockSignals(True)
        self.demo_check.setChecked(s.demo_mode)
        self.demo_check.blockSignals(False)
        self.scenario_box.setCurrentIndex(max(0, self.scenario_box.findData(s.sim_scenario)))
        self._sync_wx_source()
        idx = min(range(len(SPEEDS)), key=lambda i: abs(SPEEDS[i][1] - s.sim_speed))
        self.speed_box.setCurrentIndex(idx)
        self.offset_spin.setValue(s.sim_mount_offset_deg)
        self.addr_edit.setText(s.pico_address)
        self.port_spin.setValue(s.pico_port)
        self.poll_spin.setValue(s.poll_interval_s)
        h = s.hazards
        self.haz_mode.setCurrentIndex(max(0, self.haz_mode.findData(h.mode)))
        self.countdown.setValue(h.countdown_s)
        self.wind_spin.setValue(h.sustained_wind_kmh)
        self.gust_spin.setValue(h.gust_kmh)
        self.emerg_spin.setValue(h.emergency_gust_kmh)
        self.hail_check.setChecked(h.stow_on_hail)
        self.thunder_check.setChecked(h.stow_on_thunderstorm)
        self.resume_spin.setValue(h.resume_safe_minutes)
        self.limit_spin.setValue(s.override_limit_min)
        self.interrupt_check.setChecked(s.override_hazard_interrupt)
        self.retention_spin.setValue(s.retention_days)
        self._demo_toggled(s.demo_mode)

    def _demo_toggled(self, on: bool) -> None:
        for w in self.demo_widgets:
            w.setEnabled(on)
        self.addr_edit.setEnabled(not on)
        self.port_spin.setEnabled(not on)
        self.test_btn.setEnabled(not on)

    # ---------------------------------------------------------------- actions
    def _confirm_inline(self, text: str) -> None:
        """Show a green confirmation next to the demo controls for a few seconds."""
        self.demo_msg.setText("\u2714 " + text)
        self.demo_msg.setStyleSheet("color: %s; font-weight: 600;" % self.theme.good)
        self._later(4000, lambda t=text: self._clear_inline(t))

    def _later(self, ms: int, fn) -> None:
        """Run ``fn`` after ``ms`` milliseconds. The timer belongs to this widget, so it dies with it."""
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(fn)
        t.timeout.connect(t.deleteLater)
        t.start(ms)

    def _clear_inline(self, text: str) -> None:
        if self.demo_msg.text().endswith(text):
            self.demo_msg.setText("")

    def _jump(self, key: str, label: str) -> None:
        if not self.ctl.settings.demo_mode:
            self.demo_msg.setText("Turn on demo mode (and Save) to move the demo clock.")
            self.demo_msg.setStyleSheet("color: %s;" % self.theme.warn)
            return
        self.ctl.jump_time(key)
        btn, base = self.jump_buttons[key]
        btn.setText("\u2714 " + base)
        btn.setObjectName("primary")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

        def restore():
            btn.setText(base)
            btn.setObjectName("")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self._later(1500, restore)
        local = self.ctl.world.sim_time.astimezone().strftime("%A %H:%M") if self.ctl.world else ""
        self._confirm_inline("Demo clock moved to %s (now %s)" % (label.lower(), local))

    def _sync_wx_source(self) -> None:
        s = self.ctl.settings
        self.wx_source_box.setCurrentIndex(max(0, self.wx_source_box.findData(s.demo_weather)))
        if s.demo_weather == "live":
            self.wx_source_note.setText("Using real weather for %s. Choosing a scenario switches back to "
                                        "simulated weather." % s.location_name)
        else:
            self.wx_source_note.setText("Setting a location on the Weather tab switches to real weather there.")

    def _wx_source_changed(self, _i: int) -> None:
        if not self.ctl.settings.demo_mode:
            return
        src = self.wx_source_box.currentData()
        self.ctl.set_demo_weather_source(src)
        self._confirm_inline("Weather: %s" % ("real data for %s" % self.ctl.settings.location_name
                                               if src == "live" else "simulated scenario"))

    def _scenario_changed(self, _i: int) -> None:
        if self.ctl.settings.demo_mode:
            self.ctl.set_scenario(self.scenario_box.currentData())
            self._confirm_inline("Scenario changed to %s" % self.scenario_box.currentText()
                                 + (" (weather is simulated again)" if self.wx_source_box.currentData() == "live"
                                    else ""))
            self._sync_wx_source()

    def _speed_changed(self, _i: int) -> None:
        if self.ctl.settings.demo_mode:
            self.ctl.set_sim_speed(self.speed_box.currentData())
            self._confirm_inline("Clock speed set to %s" % self.speed_box.currentText())

    def _save(self) -> None:
        s = self.ctl.settings
        was = (s.demo_mode, s.pico_address, s.pico_port)
        addr = self.addr_edit.text().strip()
        if not self.demo_check.isChecked() and not addr:
            QMessageBox.warning(self, "Address needed", "Enter the panel's address, or turn on demo mode.")
            return
        h = s.hazards
        if self.gust_spin.value() > self.emerg_spin.value():
            QMessageBox.warning(self, "Check the values", "The gust limit must not be higher than the extreme gust limit.")
            return
        s.theme = self.theme_box.currentData()
        s.units = self.units_box.currentData()
        s.demo_mode = self.demo_check.isChecked()
        s.sim_scenario = self.scenario_box.currentData()
        s.sim_speed = self.speed_box.currentData()
        s.sim_mount_offset_deg = self.offset_spin.value()
        s.pico_address = addr
        s.pico_port = self.port_spin.value()
        s.poll_interval_s = self.poll_spin.value()
        h.mode = self.haz_mode.currentData()
        h.countdown_s = self.countdown.value()
        h.sustained_wind_kmh = self.wind_spin.value()
        h.gust_kmh = self.gust_spin.value()
        h.emergency_gust_kmh = self.emerg_spin.value()
        h.stow_on_hail = self.hail_check.isChecked()
        h.stow_on_thunderstorm = self.thunder_check.isChecked()
        h.resume_safe_minutes = self.resume_spin.value()
        s.override_limit_min = self.limit_spin.value()
        s.override_hazard_interrupt = self.interrupt_check.isChecked()
        s.retention_days = self.retention_spin.value()
        rebuild = was != (s.demo_mode, s.pico_address, s.pico_port)
        self.ctl.apply_settings(rebuild=rebuild)
        text = "Settings saved" + (". Reconnected with the new connection settings" if rebuild else "")
        self._dirty = False
        self.msg.setText("\u2714 " + text)
        self.msg.setStyleSheet("color: %s; font-weight: 600;" % self.theme.good)
        self.ctl.notify(text)

    def _test_connection(self) -> None:
        addr, port = self.addr_edit.text().strip(), self.port_spin.value()
        if not addr:
            self.test_label.setText("Enter an address first.")
            return
        self.test_label.setText("Testing...")
        self.test_btn.setEnabled(False)

        def run():
            try:
                tel = HttpDevice(addr, port, timeout_s=3.0).get_telemetry()
                self._test_done.emit(True, "Connected. Firmware: %s" % tel.firmware)
            except DeviceError as exc:
                self._test_done.emit(False, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _on_test_done(self, ok: bool, msg: str) -> None:
        self.test_btn.setEnabled(not self.demo_check.isChecked())
        self.test_label.setText(("\u2714 " if ok else "\u2716 ") + msg)
        self.ctl.notify(msg, "success" if ok else "error")
