"""Calibration tab: map servo angles to real compass directions."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from ..core.controller import AppController
from ..core.models import Calibration, Pose, Telemetry
from ..services import solar_position as sp
from ..services.weather import compass
from .panel_view import PanelView
from .theme import Theme
from .widgets import make_card, subtle_label, title_label

COMPASS_POINTS = [("North", 0), ("North-east", 45), ("East", 90), ("South-east", 135), ("South", 180),
                  ("South-west", 225), ("West", 270), ("North-west", 315)]


def _spin(lo: float, hi: float, step: float = 1.0, decimals: int = 1, suffix: str = "\u00b0") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    s.setSuffix(suffix)
    return s


class CalibrationTab(QWidget):
    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme
        self._tel: Optional[Telemetry] = None

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        form_card = make_card()
        fl = QVBoxLayout(form_card)
        self.heading = title_label("Calibration")
        fl.addWidget(self.heading)
        fl.addWidget(subtle_label(
            "Tell the app how the servos are mounted so the sun marker, stow direction and "
            "aim-at-the-sun feature point the right way. Stand behind the panel and look in the "
            "direction it faces when the base servo is at 0\u00b0."))
        form = QFormLayout()
        self.heading_spin = _spin(0, 359.9)
        self.dir_combo = QComboBox()
        self.dir_combo.addItem("Clockwise (viewed from above)", 1)
        self.dir_combo.addItem("Counter-clockwise", -1)
        self.flat_spin = _spin(0, 180)
        self.tilt_sign_combo = QComboBox()
        self.tilt_sign_combo.addItem("Higher angle tilts toward the base direction", 1)
        self.tilt_sign_combo.addItem("Higher angle tilts away from the base direction", -1)
        self.pan_min = _spin(0, 180)
        self.pan_max = _spin(0, 180)
        self.tilt_min = _spin(0, 180)
        self.tilt_max = _spin(0, 180)
        self.stow_offset = _spin(0, 60)
        form.addRow("Compass heading at base 0\u00b0", self.heading_spin)
        form.addRow("Base rotation direction", self.dir_combo)
        form.addRow("Top servo angle when flat", self.flat_spin)
        form.addRow("Top servo direction", self.tilt_sign_combo)
        form.addRow("Base minimum / maximum", self._pair(self.pan_min, self.pan_max))
        form.addRow("Top minimum / maximum", self._pair(self.tilt_min, self.tilt_max))
        form.addRow("Stow tilt (0\u00b0 = flat)", self.stow_offset)
        fl.addLayout(form)
        row = QHBoxLayout()
        save = QPushButton("Save calibration")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        reset = QPushButton("Reset to defaults")
        reset.clicked.connect(self._defaults)
        bias = QPushButton("Reset learned offset")
        bias.setToolTip("Clears the tracker's slow-learning sun-path offset.")
        bias.clicked.connect(self._reset_bias)
        row.addWidget(save)
        row.addWidget(reset)
        row.addWidget(bias)
        fl.addLayout(row)
        self.msg = subtle_label()
        fl.addWidget(self.msg)
        fl.addStretch(1)
        root.addWidget(form_card, 2)

        prev = make_card()
        pl = QVBoxLayout(prev)
        pl.addWidget(subtle_label("Check: choose a real direction and see which servo angles it needs."))
        self.view = PanelView(theme)
        pl.addWidget(self.view, 1)
        row2 = QHBoxLayout()
        self.dir_pick = QComboBox()
        for n, d in COMPASS_POINTS:
            self.dir_pick.addItem(n, d)
        self.dir_pick.setCurrentIndex(4)
        self.el_pick = _spin(5, 90)
        self.el_pick.setValue(45)
        row2.addWidget(QLabel("Point toward"))
        row2.addWidget(self.dir_pick)
        row2.addWidget(QLabel("Height"))
        row2.addWidget(self.el_pick)
        pl.addLayout(row2)
        self.result = QLabel()
        self.result.setWordWrap(True)
        pl.addWidget(self.result)
        send = QPushButton("Send test move to the panel")
        send.clicked.connect(self._send_test)
        pl.addWidget(send)
        root.addWidget(prev, 3)

        for w in (self.heading_spin, self.flat_spin, self.pan_min, self.pan_max, self.tilt_min,
                  self.tilt_max, self.stow_offset, self.el_pick):
            w.valueChanged.connect(self._preview)
        for c in (self.dir_combo, self.tilt_sign_combo, self.dir_pick):
            c.currentIndexChanged.connect(self._preview)

        ctl.telemetry.connect(self._on_telemetry)
        ctl.device_rebuilt.connect(self._load)
        self._load()
        self.apply_theme(theme)

    @staticmethod
    def _pair(a, b) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(a)
        lay.addWidget(b)
        return w

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.view.set_theme(theme)
        self.heading.setText(("\U0001F9ED " if theme.eco else "") + "Calibration")

    # ------------------------------------------------------------------ logic
    def _load(self) -> None:
        c = self.ctl.settings.calibration
        self._set_form(c)

    def _set_form(self, c: Calibration) -> None:
        widgets = (self.heading_spin, self.flat_spin, self.pan_min, self.pan_max, self.tilt_min, self.tilt_max,
                   self.stow_offset, self.dir_combo, self.tilt_sign_combo)
        for w in widgets:
            w.blockSignals(True)
        self.heading_spin.setValue(c.base_heading_deg)
        self.dir_combo.setCurrentIndex(0 if c.base_direction >= 0 else 1)
        self.flat_spin.setValue(c.tilt_flat_angle)
        self.tilt_sign_combo.setCurrentIndex(0 if c.tilt_sign >= 0 else 1)
        self.pan_min.setValue(c.pan_min)
        self.pan_max.setValue(c.pan_max)
        self.tilt_min.setValue(c.tilt_min)
        self.tilt_max.setValue(c.tilt_max)
        self.stow_offset.setValue(c.stow_tilt_offset_deg)
        for w in widgets:
            w.blockSignals(False)
        self._preview()

    def _form_calibration(self) -> Calibration:
        return Calibration(
            base_heading_deg=self.heading_spin.value(), base_direction=self.dir_combo.currentData(),
            tilt_flat_angle=self.flat_spin.value(), tilt_sign=self.tilt_sign_combo.currentData(),
            pan_min=self.pan_min.value(), pan_max=self.pan_max.value(),
            tilt_min=self.tilt_min.value(), tilt_max=self.tilt_max.value(),
            stow_tilt_offset_deg=self.stow_offset.value())

    def _validate(self, c: Calibration) -> Optional[str]:
        if c.pan_min >= c.pan_max:
            return "Base minimum must be smaller than the maximum."
        if c.tilt_min >= c.tilt_max:
            return "Top minimum must be smaller than the maximum."
        if not (c.tilt_min <= c.tilt_flat_angle <= c.tilt_max):
            return "The flat angle must be inside the top servo's range."
        return None

    def _preview(self) -> None:
        cal = self._form_calibration()
        az, el = float(self.dir_pick.currentData()), self.el_pick.value()
        pose = sp.direction_to_pose(az, el, cal)
        s = self.ctl.settings
        sun = sp.sun_position(self._tel.timestamp, s.latitude, s.longitude) if self._tel else None
        self.view.set_state(pose, cal, sun)
        self.result.setText("To point %s at %.0f\u00b0 height, set base to %.0f\u00b0 and top to %.0f\u00b0." % (
            self.dir_pick.currentText().lower(), el, pose.pan, pose.tilt))

    def _on_telemetry(self, tel: Telemetry) -> None:
        self._tel = tel
        self._preview()

    def _save(self) -> None:
        c = self._form_calibration()
        err = self._validate(c)
        if err:
            QMessageBox.warning(self, "Check the values", err)
            return
        self.ctl.settings.calibration = c
        self.ctl.apply_settings()
        self.msg.setText("\u2714 Calibration saved.")
        self.ctl.notify("Calibration saved. The sun marker and stow direction now use it.")

    def _defaults(self) -> None:
        self._set_form(Calibration())
        self.msg.setText("Defaults loaded. Press Save to keep them.")
        self.ctl.notify("Default calibration loaded. Press Save to keep it.", "info")

    def _reset_bias(self) -> None:
        self.ctl.reset_tracker_bias()
        self.msg.setText("Learned offset reset.")

    def _send_test(self) -> None:
        c = self._form_calibration()
        err = self._validate(c)
        if err:
            QMessageBox.warning(self, "Check the values", err)
            return
        if c.to_dict() != self.ctl.settings.calibration.to_dict():
            QMessageBox.information(self, "Save first", "Save the calibration, then send the test move.")
            return
        pose = sp.direction_to_pose(float(self.dir_pick.currentData()), self.el_pick.value(), c)
        self.ctl.set_manual(pose.pan, pose.tilt)
        self.msg.setText("\u2714 Test move sent. Return to automatic from the Override tab when finished.")
