"""Manual Override tab: set exact base and top angles, with a time limit and hazard warnings."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from ..core.units import format_duration, parse_duration_minutes

from ..core.controller import AppController
from ..core.models import DeviceMode, Pose, Telemetry
from ..services import hazard as hz
from ..services import solar_position as sp
from ..services.weather import compass
from .panel_view import PanelView
from .theme import Theme
from .widgets import make_card, subtle_label, title_label


class AngleControl(QWidget):
    """Slider plus spin box kept in sync."""

    def __init__(self, name: str, lo: float, hi: float, on_change, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.name = QLabel(name)
        self.name.setMinimumWidth(90)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(lo * 10), int(hi * 10))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        self.spin.setDecimals(1)
        self.spin.setSuffix("\u00b0")
        self.spin.setSingleStep(1.0)
        lay.addWidget(self.name)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        self._on_change = on_change
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

    def value(self) -> float:
        return self.spin.value()

    def set_value(self, v: float, silent: bool = False) -> None:
        if silent:
            self.slider.blockSignals(True)
            self.spin.blockSignals(True)
        self.slider.setValue(int(round(v * 10)))
        self.spin.setValue(v)
        if silent:
            self.slider.blockSignals(False)
            self.spin.blockSignals(False)

    def set_range(self, lo: float, hi: float) -> None:
        self.slider.setRange(int(lo * 10), int(hi * 10))
        self.spin.setRange(lo, hi)

    def _from_slider(self, v: int) -> None:
        self.spin.blockSignals(True)
        self.spin.setValue(v / 10.0)
        self.spin.blockSignals(False)
        self._on_change()

    def _from_spin(self, v: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v * 10)))
        self.slider.blockSignals(False)
        self._on_change()


class OverrideTab(QWidget):
    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme
        self._edited = False
        self._tel: Optional[Telemetry] = None

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        left = make_card()
        ll = QVBoxLayout(left)
        self.heading = title_label("Manual override")
        ll.addWidget(self.heading)
        ll.addWidget(subtle_label("Solid panel = where it is now. Dashed outline = the position you are setting."))
        self.view = PanelView(theme)
        ll.addWidget(self.view, 1)
        root.addWidget(left, 3)

        right = QVBoxLayout()
        right.setSpacing(12)

        ctrl = make_card()
        cl = QVBoxLayout(ctrl)
        cal = ctl.settings.calibration
        self.pan = AngleControl("Base (pan)", cal.pan_min, cal.pan_max, self._on_edit)
        self.tilt = AngleControl("Top (tilt)", cal.tilt_min, cal.tilt_max, self._on_edit)
        cl.addWidget(self.pan)
        cl.addWidget(self.tilt)
        self.target_label = subtle_label()
        cl.addWidget(self.target_label)
        self.hazard_warn = QLabel()
        self.hazard_warn.setWordWrap(True)
        self.hazard_warn.setVisible(False)
        cl.addWidget(self.hazard_warn)
        row = QHBoxLayout()
        self.apply_btn = QPushButton("Apply position")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self._apply)
        self.auto_btn = QPushButton("Return to automatic")
        self.auto_btn.clicked.connect(self._auto)
        row.addWidget(self.apply_btn)
        row.addWidget(self.auto_btn)
        cl.addLayout(row)
        quick = QHBoxLayout()
        sun_btn = QPushButton("Aim at the sun")
        sun_btn.clicked.connect(self._aim_sun)
        flat_btn = QPushButton("Lay flat")
        flat_btn.clicked.connect(self._lay_flat)
        quick.addWidget(sun_btn)
        quick.addWidget(flat_btn)
        cl.addLayout(quick)
        right.addWidget(ctrl)

        status = make_card()
        sl = QVBoxLayout(status)
        sl.addWidget(subtle_label("Override status"))
        self.status_label = QLabel("Automatic tracking is active.")
        self.status_label.setObjectName("title")
        self.status_label.setWordWrap(True)
        sl.addWidget(self.status_label)
        self.time_label = QLabel()
        self.time_label.setObjectName("bigvalue")
        sl.addWidget(self.time_label)

        # time limit for the next override (before applying)
        self.limit_row = QWidget()
        self.limit_row.setObjectName("plain")
        lr = QHBoxLayout(self.limit_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.addWidget(QLabel("Time limit for the next override"))
        self.limit_box = QComboBox()
        self.limit_box.setEditable(True)
        for text in ("15 min", "30 min", "1 h", "2 h", "No limit"):
            self.limit_box.addItem(text)
        self.limit_box.setToolTip("Pick one or type your own: 45, 1h30, 1:30 or none.")
        self.limit_box.lineEdit().setPlaceholderText("e.g. 45, 1h30, none")
        lr.addWidget(self.limit_box, 1)
        sl.addWidget(self.limit_row)

        # editing the timer of a running override
        self.timer_box = QWidget()
        self.timer_box.setObjectName("plain")
        tl = QVBoxLayout(self.timer_box)
        tl.setContentsMargins(0, 0, 0, 0)
        quick = QHBoxLayout()
        for label, minutes in (("\u22125 min", -5), ("+5 min", 5), ("+15 min", 15), ("+30 min", 30), ("+1 h", 60)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, m=minutes: self.ctl.extend_override(m))
            quick.addWidget(b)
        tl.addLayout(quick)
        custom = QHBoxLayout()
        self.time_edit = QLineEdit()
        self.time_edit.setPlaceholderText("Type a time: 45, 1h30, 1:30")
        self.time_edit.returnPressed.connect(self._set_time)
        self.time_edit.setToolTip("Enter sets the time left. Use Add to add to the time left.")
        add_btn = QPushButton("Add")
        add_btn.setToolTip("Add the typed time to the time left")
        add_btn.clicked.connect(self._add_time)
        set_btn = QPushButton("Set")
        set_btn.setToolTip("Replace the time left with the typed time")
        set_btn.clicked.connect(self._set_time)
        nolimit_btn = QPushButton("No limit")
        nolimit_btn.setToolTip("Keep the override until you cancel it")
        nolimit_btn.clicked.connect(lambda: self.ctl.set_override_time(0))
        custom.addWidget(self.time_edit, 1)
        custom.addWidget(add_btn)
        custom.addWidget(set_btn)
        custom.addWidget(nolimit_btn)
        tl.addLayout(custom)
        self.cancel_btn = QPushButton("Cancel override now")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self.ctl.cancel_override)
        tl.addWidget(self.cancel_btn)
        sl.addWidget(self.timer_box)
        right.addWidget(status)
        right.addStretch(1)

        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._apply)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._apply)
        QShortcut(QKeySequence("Esc"), self, activated=self._discard_edits)

        wrap = QWidget()
        wrap.setLayout(right)
        root.addWidget(wrap, 2)

        ctl.telemetry.connect(self.on_telemetry)
        ctl.banner_changed.connect(self._refresh_status)
        ctl.weather_updated.connect(lambda *_: self._refresh_target())
        ctl.settings_changed.connect(self._calibration_changed)
        self.apply_theme(theme)
        self._sync_limit_default()
        self._refresh_status()

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.view.set_theme(theme)
        self.heading.setText(("\U0001F33F " if theme.eco else "") + "Manual override")

    # ------------------------------------------------------------------ logic
    def _calibration_changed(self) -> None:
        cal = self.ctl.settings.calibration
        self.pan.set_range(cal.pan_min, cal.pan_max)
        self.tilt.set_range(cal.tilt_min, cal.tilt_max)
        self._sync_limit_default()

    def _sync_limit_default(self) -> None:
        minutes = self.ctl.settings.override_limit_min
        self.limit_box.setCurrentText("No limit" if minutes <= 0 else format_duration(minutes * 60.0))

    def _target(self) -> Pose:
        return Pose(self.pan.value(), self.tilt.value())

    def _on_edit(self) -> None:
        self._edited = True
        self._refresh_target()

    def _refresh_target(self) -> None:
        s = self.ctl.settings
        cal = s.calibration
        tgt = self._target()
        az, el = sp.pose_to_direction(tgt, cal)
        self.target_label.setText("Target: facing %s, %.0f\u00b0 above the horizon" % (compass(az), el))
        a = self.ctl.assessment
        warn = ""
        if self.ctl.last_weather is not None and a.level >= hz.Level.WATCH:
            ex = hz.exposure(tgt, cal, a.wind_from_deg)
            if a.needs_stow and ex == "facing_wind":
                warn = "Danger: this position faces into the wind (from the %s) during a hazard." % compass(a.wind_from_deg)
            elif a.needs_stow and ex == "exposed":
                warn = "Warning: this position is tilted and exposed during a hazard (%s)." % a.summary
            elif ex != "safe":
                warn = "Heads up: %s. A tilted panel is more exposed." % a.summary
        if warn:
            self.hazard_warn.setText(warn)
            self.hazard_warn.setStyleSheet("color: %s; font-weight: 600;" % (
                self.theme.severe if a.needs_stow else self.theme.warn))
            self.hazard_warn.setVisible(True)
        else:
            self.hazard_warn.setVisible(False)
        self._update_view()

    def _update_view(self) -> None:
        s = self.ctl.settings
        tel = self._tel
        pose = Pose(tel.pan, tel.tilt) if tel else self._target()
        sun = None
        if tel:
            sun = sp.sun_position(tel.timestamp, s.latitude, s.longitude)
        ghost = self._target() if self._edited else None
        self.view.set_state(pose, s.calibration, sun, ghost)

    def on_telemetry(self, tel: Telemetry) -> None:
        self._tel = tel
        if not self._edited:
            self.pan.set_value(tel.pan, silent=True)
            self.tilt.set_value(tel.tilt, silent=True)
            self._refresh_target()
        else:
            self._update_view()
        self._refresh_status()

    def _confirm_risky(self, tgt: Pose) -> bool:
        cal = self.ctl.settings.calibration
        a = self.ctl.assessment
        t = self._tel
        reasons = []
        if t is not None and t.mode == DeviceMode.STOW:
            reasons.append("The panel is currently stowed to protect it from a weather hazard.")
        if self.ctl.last_weather is not None and a.needs_stow and hz.exposure(tgt, cal, a.wind_from_deg) != "safe":
            reasons.append("This position is exposed to the current hazard: %s." % a.summary)
        if not reasons:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Move the panel anyway?")
        box.setText("\n\n".join(reasons) + "\n\nMoving it could damage the panel.")
        go = box.addButton("Move anyway", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is go

    def _read_minutes(self, text: str, allow_zero: bool, widget=None) -> Optional[float]:
        """Parse a typed duration. Shows an error and returns None if it can't be used."""
        minutes = parse_duration_minutes(text)
        bad = minutes is None or minutes > 24 * 60 or minutes < 0 or (minutes == 0 and not allow_zero)
        if bad:
            self.ctl.notify("Couldn't use '%s'. Try 45, 1h30, 1:30 (up to 24 h)." % text.strip(), "error")
            if widget is not None:
                widget.setFocus()
                widget.selectAll() if hasattr(widget, "selectAll") else None
            return None
        return minutes

    def _apply(self) -> None:
        tgt = self._target()
        limit = None
        if not self.ctl.override_active() and self.ctl._override_since is None:
            limit = self._read_minutes(self.limit_box.currentText(), True, self.limit_box.lineEdit())
            if limit is None:
                return
        if not self._confirm_risky(tgt):
            return
        self.ctl.set_manual(tgt.pan, tgt.tilt, None if limit is None else int(round(limit)))
        self._edited = False

    def _auto(self) -> None:
        if self.ctl._override_since is not None:
            self.ctl.cancel_override()
        else:
            self.ctl.return_to_auto()
        self._edited = False

    def _discard_edits(self) -> None:
        """Esc: drop the slider changes and show the real position again."""
        if not self._edited:
            return
        self._edited = False
        if self._tel is not None:
            self.pan.set_value(self._tel.pan, silent=True)
            self.tilt.set_value(self._tel.tilt, silent=True)
        self._refresh_target()
        self.ctl.notify("Changes discarded. Showing the panel's real position.", "info")

    def _add_time(self) -> None:
        m = self._read_minutes(self.time_edit.text(), False, self.time_edit)
        if m is not None:
            self.ctl.extend_override(m)
            self.time_edit.clear()

    def _set_time(self) -> None:
        m = self._read_minutes(self.time_edit.text(), True, self.time_edit)
        if m is not None:
            self.ctl.set_override_time(m)
            self.time_edit.clear()

    def _aim_sun(self) -> None:
        s = self.ctl.settings
        if self._tel is None:
            return
        az, el = sp.sun_position(self._tel.timestamp, s.latitude, s.longitude)
        if el < 3:
            self.target_label.setText("The sun is too low to aim at.")
            return
        pose = sp.direction_to_pose(az, el, s.calibration)
        self.pan.set_value(pose.pan, silent=True)
        self.tilt.set_value(pose.tilt, silent=True)
        self._on_edit()
        self.ctl.notify("Target set to the sun. Press Apply position to move the panel.", "info")

    def _lay_flat(self) -> None:
        cal = self.ctl.settings.calibration
        self.tilt.set_value(cal.tilt_flat_angle, silent=True)
        self._on_edit()
        self.ctl.notify("Target set to flat. Press Apply position to move the panel.", "info")

    def _refresh_status(self) -> None:
        t = self._tel
        rem = self.ctl.override_remaining_s()
        active = self.ctl._override_since is not None or (t is not None and t.mode == DeviceMode.MANUAL)
        self.timer_box.setVisible(active)
        self.limit_row.setVisible(not active)
        self.auto_btn.setText("Cancel override" if active else "Return to automatic")
        if active:
            self.status_label.setText("You are in control.")
            if rem is None:
                self.time_label.setText("No time limit")
            else:
                m, s = divmod(int(rem), 60)
                h, m = divmod(m, 60)
                self.time_label.setText(("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s)))
                self.time_label.setToolTip("Time left until the panel returns to automatic tracking")
        elif t is not None and t.mode == DeviceMode.STOW:
            self.status_label.setText("Panel is stowed for safety.")
            self.time_label.setText("")
        else:
            self.status_label.setText("Automatic tracking is active.")
            self.time_label.setText("")
