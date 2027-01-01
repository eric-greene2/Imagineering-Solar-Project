"""Weather tab: local conditions, hazard status and forecast."""
from __future__ import annotations

import math
import threading
from datetime import datetime
from typing import List, Optional

import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..core import units as U
from ..core.controller import AppController
from ..core.models import WeatherSnapshot
from ..services import hazard as hz
from ..services.weather import WeatherError, compass, describe_code
from .theme import Theme
from .widgets import make_card, subtle_label, title_label


class WindCompass(QWidget):
    """Compass showing where the wind comes from, and which way the panel will hide."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.wind_from: Optional[float] = None
        self.setMinimumSize(150, 150)

    def set_wind(self, deg: Optional[float]) -> None:
        self.wind_from = deg
        self.update()

    def paintEvent(self, _e) -> None:
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        c = QPointF(w / 2, h / 2)
        r = min(w, h) / 2 - 16
        p.setPen(QPen(QColor(t.border), 2))
        p.setBrush(QColor(t.card))
        p.drawEllipse(c, r, r)
        p.setPen(QColor(t.subtext))
        f = p.font()
        f.setPointSizeF(9)
        f.setBold(True)
        p.setFont(f)
        for label, deg in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            a = math.radians(deg)
            p.drawText(QRectF(c.x() + math.sin(a) * (r + 9) - 8, c.y() - math.cos(a) * (r + 9) - 8, 16, 16),
                       Qt.AlignmentFlag.AlignCenter, label)
        if self.wind_from is None:
            return
        a = math.radians(self.wind_from)
        start = QPointF(c.x() + math.sin(a) * r * 0.85, c.y() - math.cos(a) * r * 0.85)
        end = QPointF(c.x() - math.sin(a) * r * 0.55, c.y() + math.cos(a) * r * 0.55)
        p.setPen(QPen(QColor(t.accent), 4))
        p.drawLine(start, end)
        # arrowhead at the downwind end
        dx, dy = end.x() - start.x(), end.y() - start.y()
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        head = QPolygonF([end, QPointF(end.x() - ux * 14 + uy * 7, end.y() - uy * 14 - ux * 7),
                          QPointF(end.x() - ux * 14 - uy * 7, end.y() - uy * 14 + ux * 7)])
        p.setBrush(QColor(t.accent))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(head)


class WeatherTab(QWidget):
    _search_done = Signal(object, str)

    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme
        self._results: List[dict] = []

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # ---- left column: conditions and hazard status
        left = QVBoxLayout()
        left.setSpacing(12)

        cur = make_card()
        cl = QGridLayout(cur)
        self.heading = title_label("Local weather")
        cl.addWidget(self.heading, 0, 0, 1, 2)
        self.place = subtle_label()
        cl.addWidget(self.place, 1, 0, 1, 2)
        self.cond = QLabel("--")
        self.cond.setObjectName("bigvalue")
        cl.addWidget(self.cond, 2, 0, 1, 2)
        self.details = QLabel("")
        self.details.setWordWrap(True)
        cl.addWidget(self.details, 3, 0)
        self.compass_w = WindCompass(theme)
        self.compass_w.setMinimumSize(170, 170)
        cl.addWidget(self.compass_w, 3, 1, 2, 1)
        self.source = subtle_label()
        cl.addWidget(self.source, 4, 0)
        self.refresh_btn = QPushButton("Refresh now (F5)")
        self.refresh_btn.setToolTip("Fetch the latest weather")
        self.refresh_btn.clicked.connect(self._refresh)
        cl.addWidget(self.refresh_btn, 5, 0)
        left.addWidget(cur)

        haz = make_card()
        hl = QVBoxLayout(haz)
        hl.addWidget(subtle_label("Panel safety"))
        self.haz_label = QLabel("--")
        self.haz_label.setObjectName("title")
        hl.addWidget(self.haz_label)
        self.haz_detail = subtle_label()
        hl.addWidget(self.haz_detail)
        left.addWidget(haz)

        loc = make_card()
        ll = QVBoxLayout(loc)
        ll.addWidget(subtle_label("Location"))
        self.loc_name = QLabel()
        self.loc_name.setWordWrap(True)
        ll.addWidget(self.loc_name)
        self.btn_device = QPushButton("Use my location")
        self.btn_device.setObjectName("primary")
        self.btn_device.clicked.connect(self.ctl.request_device_location)
        ll.addWidget(self.btn_device)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("City or ZIP code")
        self.search.returnPressed.connect(self._do_search)
        btn = QPushButton("Search")
        btn.clicked.connect(self._do_search)
        row.addWidget(self.search, 1)
        row.addWidget(btn)
        ll.addLayout(row)
        self.results = QComboBox()
        self.results.setVisible(False)
        self.results.activated.connect(self._pick_result)
        ll.addWidget(self.results)
        row2 = QHBoxLayout()
        self.lat = QDoubleSpinBox()
        self.lat.setRange(-90, 90)
        self.lat.setDecimals(4)
        self.lon = QDoubleSpinBox()
        self.lon.setRange(-180, 180)
        self.lon.setDecimals(4)
        use = QPushButton("Use lat/long")
        use.clicked.connect(self._use_latlon)
        row2.addWidget(QLabel("Lat"))
        row2.addWidget(self.lat)
        row2.addWidget(QLabel("Long"))
        row2.addWidget(self.lon)
        row2.addWidget(use)
        ll.addLayout(row2)
        self.loc_msg = subtle_label()
        ll.addWidget(self.loc_msg)
        self.demo_note = subtle_label()
        ll.addWidget(self.demo_note)
        self.sim_btn = QPushButton("Back to simulated weather")
        self.sim_btn.setToolTip("Use the demo scenario's weather again")
        self.sim_btn.clicked.connect(lambda: self.ctl.set_demo_weather_source("simulated"))
        ll.addWidget(self.sim_btn)
        left.addWidget(loc)
        left.addStretch(1)

        lw = QWidget()
        lw.setObjectName("plain")
        lw.setLayout(left)
        left.setContentsMargins(0, 0, 6, 0)
        scroll = QScrollArea()          # the column scrolls instead of squashing when a banner is showing
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(lw)
        scroll.setMinimumWidth(420)
        root.addWidget(scroll, 2)

        # ---- right: forecast chart
        right = make_card()
        rl = QVBoxLayout(right)
        rl.addWidget(subtle_label("Next 24 hours: wind and gusts"))
        self.plot = pg.PlotWidget()
        self.plot.setMenuEnabled(False)
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setAxisItems({"bottom": pg.DateAxisItem()})
        self.plot.addLegend(offset=(10, 10))
        self.wind_curve = self.plot.plot(pen=pg.mkPen(theme.accent, width=2), name="Wind")
        self.gust_curve = self.plot.plot(pen=pg.mkPen(theme.warn, width=2), name="Gusts")
        self.line_gust = pg.InfiniteLine(angle=0, pen=pg.mkPen(theme.severe, style=Qt.PenStyle.DashLine))
        self.plot.addItem(self.line_gust)
        rl.addWidget(self.plot, 1)
        self.fc_note = subtle_label()
        rl.addWidget(self.fc_note)
        root.addWidget(right, 3)

        ctl.weather_updated.connect(self.on_weather)
        ctl.weather_error.connect(self._on_error)
        ctl.settings_changed.connect(self._refresh_location)
        ctl.settings_changed.connect(self._update_demo_note)
        ctl.location_message.connect(self.loc_msg.setText)
        self._search_done.connect(self._on_search_done)
        self._refresh_location()
        self._update_demo_note()
        self.apply_theme(theme)
        if ctl.last_weather is not None:
            self.on_weather(ctl.last_weather, ctl.assessment)

    # ----------------------------------------------------------------- theme
    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.compass_w.theme = theme
        self.compass_w.update()
        self.heading.setText(("\U0001F324 " if theme.eco else "") + "Local weather")
        bg = QColor(theme.card)
        self.plot.setBackground(bg)
        fg = QColor(theme.subtext)
        for ax in ("bottom", "left"):
            self.plot.getAxis(ax).setPen(fg)
            self.plot.getAxis(ax).setTextPen(fg)
        self.wind_curve.setPen(pg.mkPen(theme.accent, width=2))
        self.gust_curve.setPen(pg.mkPen(theme.warn, width=2))
        self.line_gust.setPen(pg.mkPen(theme.severe, style=Qt.PenStyle.DashLine))

    def _update_demo_note(self) -> None:
        s = self.ctl.settings
        live = s.demo_mode and s.demo_weather == "live"
        self.sim_btn.setVisible(live)
        if not s.demo_mode:
            self.demo_note.setText("")
        elif live:
            self.demo_note.setText("Demo mode is using real weather for this location. Hazards and clouds are "
                                   "real; the panel, clock and sun are still simulated.")
        else:
            self.demo_note.setText("Demo mode shows simulated weather. Set a location above to test with "
                                   "real weather there.")

    def _refresh(self) -> None:
        self.ctl.refresh_weather()
        self.ctl.notify("Refreshing the weather\u2026", "info")

    # --------------------------------------------------------------- location
    def _refresh_location(self) -> None:
        s = self.ctl.settings
        self.loc_name.setText("%s\n(%.4f, %.4f)" % (s.location_name, s.latitude, s.longitude))
        self.place.setText(s.location_name)
        self.lat.setValue(s.latitude)
        self.lon.setValue(s.longitude)

    def _do_search(self) -> None:
        q = self.search.text().strip()
        if not q:
            return
        self.loc_msg.setText("Searching...")

        def run():
            try:
                res, err = self.ctl.weather_service.geocode(q), ""
            except WeatherError as exc:
                res, err = [], str(exc)
            self._search_done.emit(res, err)

        threading.Thread(target=run, daemon=True).start()

    def _on_search_done(self, res, err: str) -> None:
        if err:
            self.loc_msg.setText(err)
            return
        self._results = res
        if not res:
            self.loc_msg.setText("No places found. Try a different spelling.")
            self.results.setVisible(False)
            return
        self.results.clear()
        for r in res:
            self.results.addItem(r["name"])
        self.results.setVisible(True)
        self.loc_msg.setText("Pick a result from the list.")
        self._pick_result(0)

    def _pick_result(self, idx: int) -> None:
        if 0 <= idx < len(self._results):
            r = self._results[idx]
            self.ctl.set_manual_location(r["name"], r["latitude"], r["longitude"])
            self.loc_msg.setText("Location set to %s." % r["name"])

    def _use_latlon(self) -> None:
        lat, lon = self.lat.value(), self.lon.value()
        self.ctl.set_manual_location("Custom (%.3f, %.3f)" % (lat, lon), lat, lon)
        self.loc_msg.setText("Location updated.")

    # ---------------------------------------------------------------- weather
    def on_weather(self, w: WeatherSnapshot, a: hz.Assessment) -> None:
        units = self.ctl.settings.units
        self.cond.setText("%s  %s" % (U.temp(w.temperature_c, units), describe_code(w.weather_code)))
        self.details.setText(
            "Wind: %s from the %s\nGusts: %s\nPrecipitation: %s\nCloud cover: %.0f%%" % (
                U.speed(w.wind_speed_kmh, units), compass(w.wind_direction_deg),
                U.speed(w.wind_gust_kmh, units), U.precip(w.precipitation_mm, units), w.cloud_cover_pct))
        self.compass_w.set_wind(w.wind_direction_deg)
        label = {"open-meteo": "Live data from Open-Meteo", "cached": "Offline: showing saved data",
                 "demo": "Demo data (simulated)"}.get(w.source, w.source)
        if self.ctl.settings.demo_mode and w.source != "demo":
            label += " (demo panel)"
        self.source.setText("%s \u2014 %s" % (label, w.timestamp.astimezone().strftime("%H:%M")))

        names = {hz.Level.NONE: "All clear", hz.Level.WATCH: "Keep an eye on it",
                 hz.Level.WARNING: "Hazard: panel should stow", hz.Level.SEVERE: "Severe hazard: stow now"}
        colors = {hz.Level.NONE: self.theme.good, hz.Level.WATCH: self.theme.warn,
                  hz.Level.WARNING: self.theme.severe, hz.Level.SEVERE: self.theme.severe}
        prefix = ("\U0001F33F " if self.theme.eco and a.level == hz.Level.NONE else "")
        self.haz_label.setText(prefix + names[a.level])
        self.haz_label.setStyleSheet("color: %s;" % colors[a.level])
        detail = a.summary
        if a.needs_stow:
            detail += ". The panel will hide facing away from the wind (%s)." % compass((a.wind_from_deg + 180) % 360)
        self.haz_detail.setText(detail)

        rows = w.forecast or []
        if rows:
            xs = [datetime.fromisoformat(r["time"]).timestamp() for r in rows]
            self.wind_curve.setData(xs, [U.speed_value(r["wind_speed_kmh"], units) for r in rows])
            self.gust_curve.setData(xs, [U.speed_value(r["wind_gust_kmh"], units) for r in rows])
            self.line_gust.setValue(U.speed_value(self.ctl.settings.hazards.gust_kmh, units))
            peak = max(r["wind_gust_kmh"] for r in rows)
            self.fc_note.setText("Peak forecast gust: %s. Dashed line = your stow threshold (%s)." % (
                U.speed(peak, units), U.speed(self.ctl.settings.hazards.gust_kmh, units)))
        else:
            self.wind_curve.setData([], [])
            self.gust_curve.setData([], [])
            self.fc_note.setText("No forecast available.")

    def _on_error(self, msg: str) -> None:
        self.source.setText("Weather update failed: %s" % msg)
