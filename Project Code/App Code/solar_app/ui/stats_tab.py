"""Statistics tab: power averages, history charts, comparison panel and CSV export."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import pyqtgraph as pg
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QProgressDialog, QPushButton, QVBoxLayout, QWidget)

from ..core.controller import AppController
from ..services.storage import local_tz_offset_s, rolling_summary
from .theme import Theme
from .widgets import make_card, subtle_label, title_label

RANGES = [("Last hour", 3600.0), ("Last 24 hours", 86400.0), ("Last 7 days", 7 * 86400.0),
          ("Last 30 days", 30 * 86400.0)]


class StatTile(QWidget):
    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.cap = subtle_label(caption)
        self.val = QLabel("--")
        self.val.setObjectName("bigvalue")
        lay.addWidget(self.cap)
        lay.addWidget(self.val)

    def set(self, text: str) -> None:
        self.val.setText(text)


def _w(v: Optional[float]) -> str:
    return "--" if v is None else "%.2f W" % v


class StatsTab(QWidget):
    def __init__(self, ctl: AppController, theme: Theme, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.theme = theme

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        top = make_card()
        tl = QGridLayout(top)
        self.heading = title_label("Power statistics")
        tl.addWidget(self.heading, 0, 0, 1, 5)
        self.t_now = StatTile("Right now")
        self.t_5 = StatTile("Average, 5 min")
        self.t_1h = StatTile("Average, 1 hour")
        self.t_day = StatTile("Average today")
        self.t_wh = StatTile("Energy today")
        for i, t in enumerate((self.t_now, self.t_5, self.t_1h, self.t_day, self.t_wh)):
            tl.addWidget(t, 1, i)
        self.compare_label = QLabel()
        self.compare_label.setWordWrap(True)
        tl.addWidget(self.compare_label, 2, 0, 1, 5)
        root.addWidget(top)

        charts = QHBoxLayout()
        charts.setSpacing(12)
        c1 = make_card()
        c1l = QVBoxLayout(c1)
        head = QHBoxLayout()
        head.addWidget(subtle_label("Power over time"))
        head.addStretch(1)
        self.range_box = QComboBox()
        for name, _ in RANGES:
            self.range_box.addItem(name)
        self.range_box.setCurrentIndex(min(len(RANGES) - 1, max(0, ctl.settings.stats_range)))
        self.range_box.currentIndexChanged.connect(self.refresh)
        head.addWidget(self.range_box)
        c1l.addLayout(head)
        self.plot = self._plot(date_axis=True)
        self.tracked_curve = self.plot.plot(pen=pg.mkPen(theme.accent, width=2), name="Tracking panel")
        self.fixed_curve = self.plot.plot(pen=pg.mkPen(theme.warn, width=2), name="Fixed panel")
        c1l.addWidget(self.plot, 1)
        charts.addWidget(c1, 3)

        c2 = make_card()
        c2l = QVBoxLayout(c2)
        c2l.addWidget(subtle_label("Energy per day (Wh), last 14 days"))
        self.bars = self._plot(date_axis=False)
        self.bar_tracked = pg.BarGraphItem(x=[], height=[], width=0.35, brush=theme.accent)
        self.bar_fixed = pg.BarGraphItem(x=[], height=[], width=0.35, brush=theme.warn)
        self.bars.addItem(self.bar_tracked)
        self.bars.addItem(self.bar_fixed)
        c2l.addWidget(self.bars, 1)
        charts.addWidget(c2, 2)
        root.addLayout(charts, 1)

        buttons = QHBoxLayout()
        self.export_btn = QPushButton("Export CSV")
        self.export_btn.clicked.connect(self._export)
        self.backfill_btn = QPushButton("Generate 14 days of demo history")
        self.backfill_btn.clicked.connect(self._backfill)
        self.clear_btn = QPushButton("Clear history")
        self.clear_btn.clicked.connect(self._clear)
        buttons.addWidget(self.export_btn)
        buttons.addWidget(self.backfill_btn)
        buttons.addWidget(self.clear_btn)
        buttons.addStretch(1)
        self.rec_label = subtle_label()
        buttons.addWidget(self.rec_label)
        root.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self._maybe_refresh)
        self.timer.start()
        ctl.device_rebuilt.connect(self._rebuilt)
        self.apply_theme(theme)
        self._rebuilt()

    def _plot(self, date_axis: bool) -> pg.PlotWidget:
        axes = {"bottom": pg.DateAxisItem()} if date_axis else {}
        p = pg.PlotWidget(axisItems=axes)
        p.setMenuEnabled(False)
        p.showGrid(x=True, y=True, alpha=0.25)
        p.setLabel("left", "W" if date_axis else "Wh")
        if date_axis:
            p.addLegend(offset=(10, 10))
        return p

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.heading.setText(("\u2600\ufe0f " if theme.eco else "") + "Power statistics")
        for plot in (self.plot, self.bars):
            plot.setBackground(theme.card)
            for ax in ("bottom", "left"):
                plot.getAxis(ax).setPen(theme.subtext)
                plot.getAxis(ax).setTextPen(theme.subtext)
        self.tracked_curve.setPen(pg.mkPen(theme.accent, width=2))
        self.fixed_curve.setPen(pg.mkPen(theme.warn, width=2))
        self.bar_tracked.setOpts(brush=theme.accent)
        self.bar_fixed.setOpts(brush=theme.warn)

    # --------------------------------------------------------------- refresh
    def _rebuilt(self) -> None:
        demo = self.ctl.settings.demo_mode
        self.backfill_btn.setVisible(demo)
        self.rec_label.setText("Recording demo data separately from real data." if demo else
                               "Recording real panel data.")
        self.refresh()

    def _maybe_refresh(self) -> None:
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        st = self.ctl.storage
        if st is None:
            return
        now = self.ctl.data_time()
        tz = local_tz_offset_s(now)
        sm = rolling_summary(st, now, tz)
        self.t_now.set(_w(sm["now_w"]))
        self.t_5.set(_w(sm["avg_5min_w"]))
        self.t_1h.set(_w(sm["avg_1h_w"]))
        self.t_day.set(_w(sm["avg_today_w"]))
        self.t_wh.set("%.2f Wh" % sm["today_wh"])
        cmp_wh = sm["today_comparison_wh"]
        if cmp_wh is None:
            self.compare_label.setText("Comparison panel: not connected. A second fixed panel with its own "
                                       "INA219 will appear here once it is built.")
        elif cmp_wh > 0.001:
            gain = (sm["today_wh"] / cmp_wh - 1.0) * 100.0
            self.compare_label.setText("Today the tracking panel produced %.2f Wh versus %.2f Wh for a fixed "
                                       "panel (%+.0f%%)." % (sm["today_wh"], cmp_wh, gain))
        else:
            self.compare_label.setText("Comparison panel connected. Waiting for sunlight to compare.")

        span = RANGES[self.range_box.currentIndex()][1]
        pts = st.series(now - span, now, 500)
        xs = [p[0] for p in pts]
        self.tracked_curve.setData(xs, [p[1] for p in pts])
        fx = [(p[0], p[2]) for p in pts if p[2] is not None]
        self.fixed_curve.setData([a for a, _ in fx], [b for _, b in fx])

        days = st.daily_energy(now - 14 * 86400, now, tz)
        idx = list(range(len(days)))
        self.bar_tracked.setOpts(x=[i - 0.18 for i in idx], height=[d.tracked_wh for d in days])
        self.bar_fixed.setOpts(x=[i + 0.18 for i in idx],
                               height=[d.comparison_wh or 0.0 for d in days])
        ax = self.bars.getAxis("bottom")
        ax.setTicks([[(i, d.day[5:]) for i, d in enumerate(days)]])

    # --------------------------------------------------------------- actions
    def _export(self) -> None:
        if self.ctl.storage is None:
            return
        name = "solar_history_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M")
        path, _ = QFileDialog.getSaveFileName(self, "Export history", name, "CSV files (*.csv)")
        if not path:
            return
        try:
            n = self.ctl.storage.export_csv(path)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.rec_label.setText("\u2714 Exported %d rows." % n)
        self.ctl.notify("Exported %d rows to %s" % (n, path))
        QMessageBox.information(self, "Export complete", "Saved %d rows to\n%s" % (n, path))

    def _backfill(self) -> None:
        dlg = QProgressDialog("Generating demo history...", None, 0, 0, self)
        dlg.setWindowTitle("Please wait")
        dlg.setMinimumDuration(0)
        dlg.show()
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        n = self.ctl.backfill_demo_history(14)
        dlg.close()
        self.refresh()
        self.rec_label.setText("\u2714 Added %d demo samples." % n)
        self.ctl.notify("Demo history generated: 14 days of sample data added")

    def _clear(self) -> None:
        if QMessageBox.question(self, "Clear history", "Delete all saved history for this mode?") == \
                QMessageBox.StandardButton.Yes:
            if self.ctl.storage is not None:
                self.ctl.storage.clear()
            self.refresh()
            self.ctl.notify("History cleared")
