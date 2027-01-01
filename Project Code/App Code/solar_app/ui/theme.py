"""Themes: Eco (default, friendly green), Dark, and Basic Light (plain, no eco artwork)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    key: str
    label: str
    eco: bool                 # show eco decorations (leaf icons, friendly wording, rounded cards)
    bg: str
    card: str
    text: str
    subtext: str
    accent: str
    accent_text: str
    border: str
    good: str
    warn: str
    severe: str
    sky_top: str
    sky_bottom: str
    ground: str
    panel: str
    panel_edge: str
    sun: str
    radius: int


THEMES: Dict[str, Theme] = {
    "eco": Theme("eco", "Eco (default)", True, bg="#EEF6EA", card="#FFFFFF", text="#24402B",
                 subtext="#5E7A63", accent="#2E9A5B", accent_text="#FFFFFF", border="#CFE3C8",
                 good="#2E9A5B", warn="#E8A317", severe="#D9534F", sky_top="#BFE5F7",
                 sky_bottom="#F4FBEA", ground="#7CC576", panel="#2F5D8A", panel_edge="#1D3C5A",
                 sun="#F7B52C", radius=14),
    "dark": Theme("dark", "Dark", False, bg="#161B1F", card="#1F262B", text="#E6EDF0",
                  subtext="#9AA8B0", accent="#4CC38A", accent_text="#0B1A12", border="#2D373E",
                  good="#4CC38A", warn="#F0B34A", severe="#EF6B6B", sky_top="#0E2236",
                  sky_bottom="#25384A", ground="#1F3B2A", panel="#5A8FC4", panel_edge="#A8CBEA",
                  sun="#FFC947", radius=8),
    "basic": Theme("basic", "Basic Light", False, bg="#F2F2F2", card="#FFFFFF", text="#202020",
                   subtext="#666666", accent="#1F6FB2", accent_text="#FFFFFF", border="#C8C8C8",
                   good="#2E7D32", warn="#B26A00", severe="#C62828", sky_top="#DCEBF7",
                   sky_bottom="#F5F5F5", ground="#BDBDBD", panel="#37474F", panel_edge="#000000",
                   sun="#F9A825", radius=3),
}


def get_theme(key: str) -> Theme:
    return THEMES.get(key, THEMES["eco"])


def stylesheet(t: Theme) -> str:
    return f"""
    QWidget {{ background: {t.bg}; color: {t.text}; font-family: 'Segoe UI', sans-serif; font-size: 10.5pt; }}
    QMainWindow, QDialog {{ background: {t.bg}; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-size: 15pt; font-weight: 600; }}
    QLabel#subtle {{ color: {t.subtext}; }}
    QLabel#bigvalue {{ font-size: 24pt; font-weight: 700; color: {t.accent}; }}
    QFrame#card {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {t.radius}px; }}
    QFrame#card QLabel {{ background: transparent; }}
    QWidget#plain {{ background: transparent; }}
    QTabWidget::pane {{ border: 1px solid {t.border}; border-radius: {t.radius}px; background: {t.bg}; top: -1px; }}
    QTabBar::tab {{ background: {t.card}; border: 1px solid {t.border}; padding: 8px 18px; margin-right: 3px;
                    border-top-left-radius: {t.radius}px; border-top-right-radius: {t.radius}px; color: {t.subtext}; }}
    QTabBar::tab:selected {{ background: {t.accent}; color: {t.accent_text}; border-color: {t.accent}; }}
    QTabBar::tab:hover:!selected {{ color: {t.text}; }}
    QPushButton {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {t.radius}px;
                   padding: 6px 14px; }}
    QPushButton:hover {{ border-color: {t.accent}; }}
    QPushButton:disabled {{ color: {t.subtext}; }}
    QPushButton#primary {{ background: {t.accent}; color: {t.accent_text}; border-color: {t.accent}; font-weight: 600; }}
    QPushButton#danger {{ background: {t.severe}; color: #FFFFFF; border-color: {t.severe}; font-weight: 600; }}
    QToolButton#info {{ background: {t.card}; border: 1px solid {t.border}; border-radius: 10px;
                        min-width: 20px; max-width: 20px; min-height: 20px; max-height: 20px;
                        color: {t.accent}; font-weight: 700; }}
    QToolButton#info:hover {{ border-color: {t.accent}; }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QListWidget, QTableWidget {{
        background: {t.card}; border: 1px solid {t.border}; border-radius: {t.radius // 2 + 1}px; padding: 4px; }}
    QComboBox QAbstractItemView {{ background: {t.card}; selection-background-color: {t.accent};
                                   selection-color: {t.accent_text}; }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0px; border: none; }}
    QSlider::groove:horizontal {{ height: 6px; background: {t.border}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ background: {t.accent}; width: 18px; margin: -6px 0; border-radius: 9px; }}
    QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 3px; }}
    QProgressBar {{ background: {t.border}; border: none; border-radius: 6px; text-align: center; height: 14px; }}
    QProgressBar::chunk {{ background: {t.accent}; border-radius: 6px; }}
    QCheckBox::indicator {{ width: 18px; height: 18px; }}
    QStatusBar {{ background: {t.card}; border-top: 1px solid {t.border}; }}
    QGroupBox {{ border: 1px solid {t.border}; border-radius: {t.radius}px; margin-top: 14px; padding: 12px 8px 8px 8px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {t.subtext}; }}
    QScrollArea {{ border: none; }}
    QFrame#banner {{ border-radius: {t.radius}px; }}
    """


def apply_theme(app: QApplication, key: str) -> Theme:
    t = get_theme(key)
    app.setStyleSheet(stylesheet(t))
    return t


def qcolor(hex_color: str, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c
