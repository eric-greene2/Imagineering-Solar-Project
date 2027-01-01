"""Live Status tab: what the panel is doing right now."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ..core.controller import AppController
from ..core.models import Alert, DeviceMode, Pose, Severity, Telemetry, TrackerState
from ..services import solar_position as sp
from ..services.tracker import explain
from ..services.weather import compass
from .panel_view import PanelView
from .theme import Theme
from .widgets import info_button, make_card, show_info, subtle_label, title_label


class LiveTab(QWidget):
    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme
        self._tel: Optional[Telemetry] = None

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # left: graphic and its caption
        left = make_card()
        ll = QVBoxLayout(left)
        self.heading = title_label("Your panel right now")
        ll.addWidget(self.heading)
        self.view = PanelView(theme)
        ll.addWidget(self.view, 1)
        self.pose_label = QLabel("Waiting for data...")
        self.sun_label = subtle_label()
        self.clock_label = subtle_label()
        ll.addWidget(self.pose_label)
        ll.addWidget(self.sun_label)
        ll.addWidget(self.clock_label)
        root.addWidget(left, 3)

        # right column
        right = QVBoxLayout()
        right.setSpacing(12)

        status = make_card()
        sl = QVBoxLayout(status)
        row = QHBoxLayout()
        row.addWidget(subtle_label("Tracker state"))
        row.addStretch(1)
        self.info_btn = info_button("Why is the panel in this state?")
        self.info_btn.clicked.connect(self._show_why)
        row.addWidget(self.info_btn)
        sl.addLayout(row)
        self.state_label = QLabel("--")
        self.state_label.setObjectName("title")
        sl.addWidget(self.state_label)
        self.mode_label = subtle_label()
        sl.addWidget(self.mode_label)
        right.addWidget(status)

        power = make_card()
        pl = QGridLayout(power)
        pl.addWidget(subtle_label("Power output"), 0, 0, 1, 3)
        self.power_label = QLabel("0.00 W")
        self.power_label.setObjectName("bigvalue")
        pl.addWidget(self.power_label, 1, 0, 1, 3)
        self.volt_label = subtle_label("-- V")
        self.amp_label = subtle_label("-- mA")
        self.cmp_label = subtle_label()
        pl.addWidget(self.volt_label, 2, 0)
        pl.addWidget(self.amp_label, 2, 1)
        pl.addWidget(self.cmp_label, 2, 2)
        right.addWidget(power)

        sensors = make_card()
        sv = QVBoxLayout(sensors)
        sv.addWidget(subtle_label("Light sensors"))
        self.left_bar = self._bar("Left")
        self.right_bar = self._bar("Right")
        sv.addLayout(self.left_bar[0])
        sv.addLayout(self.right_bar[0])
        right.addWidget(sensors)

        alerts = make_card()
        av = QVBoxLayout(alerts)
        arow = QHBoxLayout()
        arow.addWidget(subtle_label("Recent activity"))
        arow.addStretch(1)
        clear_btn = QPushButton("Clear")
        clear_btn.setToolTip("Clear this list (it does not change anything on the panel)")
        clear_btn.clicked.connect(self._clear_alerts)
        arow.addWidget(clear_btn)
        av.addLayout(arow)
        self.alert_list = QListWidget()
        self.alert_list.setMinimumHeight(120)
        av.addWidget(self.alert_list)
        right.addWidget(alerts, 1)

        wrap = QWidget()
        wrap.setLayout(right)
        root.addWidget(wrap, 2)

        ctl.telemetry.connect(self.on_telemetry)
        ctl.alert_added.connect(self._add_alert)
        ctl.device_rebuilt.connect(self._reset)
        for a in reversed(list(ctl.alerts)):
            self._add_alert(a)
        self.apply_theme(theme)

    # ----------------------------------------------------------------- setup
    def _bar(self, name: str):
        row = QHBoxLayout()
        lab = QLabel(name)
        lab.setMinimumWidth(40)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setFormat("%p%")
        row.addWidget(lab)
        row.addWidget(bar, 1)
        return row, bar

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.view.set_theme(theme)
        self.heading.setText(("\U0001F33F " if theme.eco else "") + "Your panel right now")
        self._recolor_alerts()

    def _clear_alerts(self) -> None:
        self.alert_list.clear()
        self.ctl.alerts.clear()
        self.ctl.notify("Activity list cleared", "info")

    def _color_item(self, item: QListWidgetItem) -> None:
        sev = item.data(Qt.ItemDataRole.UserRole)
        color = {Severity.INFO.value: self.theme.text, Severity.WARNING.value: self.theme.warn,
                 Severity.SEVERE.value: self.theme.severe}.get(sev, self.theme.text)
        item.setForeground(QColor(color))

    def _recolor_alerts(self) -> None:
        for i in range(self.alert_list.count()):
            self._color_item(self.alert_list.item(i))

    def _reset(self) -> None:
        self._tel = None
        self.pose_label.setText("Waiting for data...")
        self.sun_label.setText("")
        self.alert_list.clear()

    # ---------------------------------------------------------------- updates
    def on_telemetry(self, tel: Telemetry) -> None:
        self._tel = tel
        s = self.ctl.settings
        cal = s.calibration
        pose = Pose(tel.pan, tel.tilt)
        az, el = sp.sun_position(tel.timestamp, s.latitude, s.longitude)
        self.view.set_state(pose, cal, (az, el))

        paz, pel = sp.pose_to_direction(pose, cal)
        self.pose_label.setText("Panel: base %.0f\u00b0, top %.0f\u00b0  \u2014  facing %s, %.0f\u00b0 above the horizon"
                                % (tel.pan, tel.tilt, compass(paz), pel))
        dev = self.view.deviation()
        if el >= 0:
            extra = ""
            if dev is not None:
                extra = "  \u2014  off by %.1f\u00b0 (base %+.1f\u00b0, top %+.1f\u00b0)" % dev
            self.sun_label.setText("Sun: %s, %.0f\u00b0 above the horizon%s" % (compass(az), el, extra))
        else:
            self.sun_label.setText("The sun is below the horizon.")
        local = tel.timestamp.astimezone()
        prefix = "Demo clock: " if s.demo_mode else "Device time: "
        self.clock_label.setText(prefix + local.strftime("%a %H:%M:%S"))

        reason = tel.tracker
        self.state_label.setText(reason.state.label)
        color = {TrackerState.TRACKING: self.theme.good, TrackerState.STOWED: self.theme.severe,
                 TrackerState.MANUAL: self.theme.warn}.get(reason.state, self.theme.text)
        self.state_label.setStyleSheet("color: %s;" % color)
        self.mode_label.setText("Mode: %s" % {DeviceMode.AUTO: "Automatic", DeviceMode.MANUAL: "Manual override",
                                              DeviceMode.STOW: "Stowed"}[tel.mode])

        self.power_label.setText("%.2f W" % tel.power_w)
        self.volt_label.setText("%.1f V" % tel.voltage_v)
        self.amp_label.setText("%.0f mA" % (tel.current_a * 1000))
        if tel.comparison_power_w is not None:
            self.cmp_label.setText("Fixed panel: %.2f W" % tel.comparison_power_w)
        else:
            self.cmp_label.setText("")
        self.left_bar[1].setValue(int(round(tel.ldr_left * 100)))
        self.right_bar[1].setValue(int(round(tel.ldr_right * 100)))

    def _show_why(self) -> None:
        if self._tel is None:
            show_info(self, "Tracker state", "No data yet. Connect to the panel or turn on demo mode.")
            return
        r = self._tel.tracker
        show_info(self, r.state.label, explain(r))

    def _add_alert(self, a: Alert) -> None:
        stamp = a.timestamp.astimezone().strftime("%H:%M:%S")
        text = "%s  %s" % (stamp, a.title)
        if a.message:
            text += " \u2014 " + a.message
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, a.severity.value)
        self._color_item(item)
        self.alert_list.insertItem(0, item)
        while self.alert_list.count() > 100:
            self.alert_list.takeItem(self.alert_list.count() - 1)
