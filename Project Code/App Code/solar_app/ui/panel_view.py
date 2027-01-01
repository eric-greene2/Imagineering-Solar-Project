"""Live graphic: the sun at its true position above a solar panel posed from the servo angles."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.models import Calibration, Pose
from ..services import solar_position as sp
from .theme import Theme, get_theme, qcolor

CAMERA_TILT = math.radians(28.0)     # camera sits south of the panel, looking slightly down


def _vec(az_deg: float, el_deg: float) -> Tuple[float, float, float]:
    """Unit vector (east, north, up) for a compass azimuth and elevation."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    return math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(v):
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _project(v) -> Tuple[float, float]:
    """3D (east, north, up) -> 2D (x right, y up) with a camera south of the scene."""
    return v[0], v[2] * math.cos(CAMERA_TILT) + v[1] * math.sin(CAMERA_TILT)


class PanelView(QWidget):
    def __init__(self, theme: Optional[Theme] = None, parent=None, show_ghost_label: bool = True):
        super().__init__(parent)
        self.theme = theme or get_theme("eco")
        self.pose = Pose(90.0, 90.0)
        self.cal = Calibration()
        self.sun: Optional[Tuple[float, float]] = None     # (azimuth, elevation) of the sun
        self.ghost: Optional[Pose] = None
        self.setMinimumSize(320, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    # ------------------------------------------------------------------ data
    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_state(self, pose: Pose, cal: Calibration, sun: Optional[Tuple[float, float]],
                  ghost: Optional[Pose] = None) -> None:
        self.pose, self.cal, self.sun, self.ghost = pose, cal, sun, ghost
        self.update()

    def deviation(self) -> Optional[Tuple[float, float, float]]:
        """(total, pan error, tilt error) in degrees, or None when the sun is down."""
        if self.sun is None or self.sun[1] < 0:
            return None
        az, el = self.sun
        paz, pel = sp.pose_to_direction(self.pose, self.cal)
        total = sp.angular_separation(paz, pel, az, el)
        ideal = sp.direction_to_pose(az, el, self.cal)
        return total, self.pose.pan - ideal.pan, self.pose.tilt - ideal.tilt

    # --------------------------------------------------------------- drawing
    def _panel_polygon(self, pose: Pose, c3, scale, origin) -> Tuple[QPolygonF, bool, tuple]:
        paz, pel = sp.pose_to_direction(pose, self.cal)
        n = _vec(paz, pel)
        up = (0.0, 0.0, 1.0)
        u = _cross(up, n)
        if abs(u[0]) + abs(u[1]) < 1e-6:
            u = (1.0, 0.0, 0.0)
        u = _norm(u)
        v = _norm(_cross(n, u))
        a, b = 0.23, 0.15
        corners3 = [tuple(c3[i] + sx * a * u[i] + sy * b * v[i] for i in range(3))
                    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        pts = []
        for p in corners3:
            x, y = _project(p)
            pts.append(QPointF(origin[0] + scale * x, origin[1] - scale * y))
        cam = (0.0, -math.cos(CAMERA_TILT), math.sin(CAMERA_TILT))
        front = sum(n[i] * cam[i] for i in range(3)) >= 0
        return QPolygonF(pts), front, (n, u, v)

    def paintEvent(self, _event) -> None:
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # sky
        rect = QRectF(0, 0, w, h)
        night = self.sun is not None and self.sun[1] < -3
        top, bottom = (QColor("#0F1B33"), QColor("#26324F")) if night else (QColor(t.sky_top), QColor(t.sky_bottom))
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, top)
        g.setColorAt(1, bottom)
        path = QPainterPath()
        path.addRoundedRect(rect, t.radius, t.radius)
        p.fillPath(path, QBrush(g))
        p.setClipPath(path)

        origin = (w / 2.0, h * 0.80)
        pole = 0.26
        below = (h - origin[1] - 30) / (1.12 * math.sin(CAMERA_TILT) + 0.05)
        above = (origin[1] - h * 0.42) / (pole * math.cos(CAMERA_TILT) + 0.5)
        scale = max(40.0, min(w * 0.34, below, above))
        text_col = QColor("#DDE6F2") if night else QColor(t.text)

        # sky arc across the top: the sun at its real position (east right, south centre)
        arc_r = max(60.0, min(w * 0.40, h * 0.30))
        arc_c = QPointF(w / 2.0, h * 0.36)
        pen_arc = QPen(QColor(t.border) if not night else QColor("#4A5A7A"), 1.4, Qt.PenStyle.DashLine)
        p.setPen(pen_arc)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(arc_c.x() - arc_r, arc_c.y() - arc_r, 2 * arc_r, 2 * arc_r), 0, 180 * 16)
        p.drawLine(QPointF(arc_c.x() - arc_r, arc_c.y()), QPointF(arc_c.x() + arc_r, arc_c.y()))
        f0 = p.font()
        f0.setPointSizeF(9)
        f0.setBold(True)
        p.setFont(f0)
        p.setPen(text_col)
        p.drawText(QRectF(arc_c.x() - arc_r - 26, arc_c.y() - 9, 22, 18), Qt.AlignmentFlag.AlignCenter, "W")
        p.drawText(QRectF(arc_c.x() + arc_r + 4, arc_c.y() - 9, 22, 18), Qt.AlignmentFlag.AlignCenter, "E")
        p.drawText(QRectF(arc_c.x() - 11, arc_c.y() - arc_r - 20, 22, 16), Qt.AlignmentFlag.AlignCenter, "S")

        # ground ellipse (horizon circle)
        er = 1.0 * scale
        ground = QRectF(origin[0] - er, origin[1] - er * math.sin(CAMERA_TILT), 2 * er,
                        2 * er * math.sin(CAMERA_TILT))
        if t.eco:
            p.setPen(Qt.PenStyle.NoPen)
            gc = QColor(t.ground)
            gc.setAlpha(150 if not night else 70)
            p.setBrush(gc)
            p.drawEllipse(ground)
        pen = QPen(QColor(t.border) if not night else QColor("#4A5A7A"), 1.2, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ground)

        # compass letters on the horizon circle
        f = p.font()
        f.setPointSizeF(9)
        f.setBold(True)
        p.setFont(f)
        p.setPen(text_col)
        for label, az in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            x, y = _project(_vec(az, 0))
            sx, sy = origin[0] + scale * 1.12 * x, origin[1] - scale * 1.12 * y
            p.drawText(QRectF(sx - 10, sy - 9, 20, 18), Qt.AlignmentFlag.AlignCenter, label)

        # panel centre and pole
        c3 = (0.0, 0.0, pole)
        cx, cy = _project(c3)
        centre = QPointF(origin[0] + scale * cx, origin[1] - scale * cy)
        base = QPointF(origin[0], origin[1])
        p.setPen(QPen(QColor(t.panel_edge), 3))
        p.drawLine(base, centre)

        # sun and the line from the panel to it
        if self.sun is not None and self.sun[1] >= -0.5:
            sv = _vec(self.sun[0], max(0.0, self.sun[1]))
            spt = QPointF(arc_c.x() + arc_r * sv[0], arc_c.y() - arc_r * sv[2])
            p.setPen(QPen(qcolor(t.sun, 150), 1.4, Qt.PenStyle.DotLine))
            p.drawLine(centre, spt)
            self._draw_sun(p, spt, max(10.0, arc_r * 0.1))
        elif self.sun is not None:
            p.setPen(text_col)
            p.drawText(QRectF(10, 8, 200, 20), Qt.AlignmentFlag.AlignLeft, "Sun is below the horizon")
            self._draw_moon(p, QPointF(w - 36, 34), 14)

        # ghost (target) outline, then the actual panel
        if self.ghost is not None:
            gpoly, _, _ = self._panel_polygon(self.ghost, c3, scale, origin)
            p.setPen(QPen(QColor(t.accent), 2, Qt.PenStyle.DashLine))
            p.setBrush(qcolor(t.accent, 40))
            p.drawPolygon(gpoly)

        poly, front, (n, u, v) = self._panel_polygon(self.pose, c3, scale, origin)
        p.setPen(QPen(QColor(t.panel_edge), 2))
        p.setBrush(QColor(t.panel) if front else QColor("#7C8B97"))
        p.drawPolygon(poly)
        if front:
            self._draw_cells(p, poly, t)

        # beam along the panel normal
        nx, ny = _project(tuple(c3[i] + n[i] * 0.42 for i in range(3)))
        tip = QPointF(origin[0] + scale * nx, origin[1] - scale * ny)
        p.setPen(QPen(QColor(t.accent), 2.2))
        p.drawLine(centre, tip)
        p.setBrush(QColor(t.accent))
        p.drawEllipse(tip, 3.5, 3.5)

        # deviation label
        dev = self.deviation()
        if dev is not None:
            ok = dev[0] < 5.0
            col = QColor(t.good if ok else t.warn)
            p.setPen(col)
            f2 = p.font()
            f2.setPointSizeF(10)
            f2.setBold(True)
            p.setFont(f2)
            p.drawText(QRectF(10, h - 30, w - 20, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "Panel is %.1f\u00b0 from the sun" % dev[0])
        p.end()

    def _draw_cells(self, p: QPainter, poly: QPolygonF, t: Theme) -> None:
        pts = [poly.at(i) for i in range(4)]
        p.setPen(QPen(qcolor("#FFFFFF", 90), 1))
        for k in (1, 2, 3):
            f = k / 4.0
            a = QPointF(pts[0].x() + (pts[1].x() - pts[0].x()) * f, pts[0].y() + (pts[1].y() - pts[0].y()) * f)
            b = QPointF(pts[3].x() + (pts[2].x() - pts[3].x()) * f, pts[3].y() + (pts[2].y() - pts[3].y()) * f)
            p.drawLine(a, b)
        a = QPointF((pts[0].x() + pts[3].x()) / 2, (pts[0].y() + pts[3].y()) / 2)
        b = QPointF((pts[1].x() + pts[2].x()) / 2, (pts[1].y() + pts[2].y()) / 2)
        p.drawLine(a, b)

    def _draw_sun(self, p: QPainter, c: QPointF, r: float) -> None:
        t = self.theme
        grad = QRadialGradient(c, r * 2.2)
        grad.setColorAt(0, qcolor(t.sun, 170))
        grad.setColorAt(1, qcolor(t.sun, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawEllipse(c, r * 2.2, r * 2.2)
        p.setPen(QPen(QColor(t.sun), 2))
        for i in range(8):
            a = math.radians(i * 45)
            p.drawLine(QPointF(c.x() + math.cos(a) * r * 1.2, c.y() + math.sin(a) * r * 1.2),
                       QPointF(c.x() + math.cos(a) * r * 1.7, c.y() + math.sin(a) * r * 1.7))
        p.setPen(QPen(QColor("#E59A00"), 1.5))
        p.setBrush(QColor(t.sun))
        p.drawEllipse(c, r, r)

    def _draw_moon(self, p: QPainter, c: QPointF, r: float) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E8E3C8"))
        p.drawEllipse(c, r, r)
        p.setBrush(QColor("#1B2742"))
        p.drawEllipse(QPointF(c.x() + r * 0.5, c.y() - r * 0.2), r * 0.85, r * 0.85)
