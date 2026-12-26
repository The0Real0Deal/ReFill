"""
Centralized Light & Dark Theme system for ReFill with Windows OS Auto-Sync.
Uses integer border widths and constant-geometry hover/checked states to eliminate
sub-pixel DPI jitter and repaint flickering on Windows.
"""

from __future__ import annotations

import os

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PyQt6.QtWidgets import QApplication, QWidget


def detect_os_theme() -> str:
    """Detects the current OS theme ('light' or 'dark') using Qt 6 styleHints and Windows Registry fallback."""
    app = QApplication.instance()
    if app is not None:
        try:
            scheme = app.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return "light"
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
        except Exception:
            pass

    if os.name == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except Exception:
            pass

    return "dark"


def resolve_theme(pref: str) -> str:
    """Resolves user preference ('system' | 'light' | 'dark') to concrete 'light' or 'dark'."""
    p = (pref or "system").strip().lower()
    if p == "light":
        return "light"
    if p == "dark":
        return "dark"
    return detect_os_theme()


PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0A0A0C",
        "surface": "#121217",
        "surface_elev": "#191921",
        "surface_hover": "#252531",
        "surface_pressed": "#303040",
        "sidebar_bg": "#101015",
        "card_bg": "#16161D",
        "card_selected_bg": "#1D1D27",
        "border": "#262632",
        "border_strong": "#38384A",
        "text": "#FAFAFA",
        "text_sec": "#D4D4D8",
        "text_muted": "#9494A3",
        "icon_primary": "#FAFAFA",
        "icon_sec": "#D4D4D8",
        "icon_muted": "#9494A3",
        "accent": "#E11D48",
        "accent_hover": "#BE123C",
        "accent_pressed": "#9F1239",
        "accent_soft": "#FB7185",
        "accent_tint": "#2A151D",
        "accent_tint_border": "#6B1F34",
        "tool_active_bg": "rgba(225, 29, 72, 0.24)",
        "canvas_bg": "#0A0A0C",
        "scroll_track": "#13131A",
        "scroll_border": "#262634",
        "scroll_handle": "#68687E",
        "scroll_handle_hover": "#9292AE",
        "slider_track": "#2B2B38",
        "slider_border": "#3E3E50",
        "shimmer_idle": "#1E1E26",
        "shimmer_base": "#18181F",
        "shimmer_mid": "#525264",
    },
    "light": {
        "bg": "#EAEEF4",
        "surface": "#F8FAFC",
        "surface_elev": "#EFF3F8",
        "surface_hover": "#E2E8F0",
        "surface_pressed": "#CBD5E1",
        "sidebar_bg": "#E8ECF2",
        "card_bg": "#F8FAFC",
        "card_selected_bg": "#FFFFFF",
        "border": "#D5DCE6",
        "border_strong": "#B8C3D4",
        "text": "#0F172A",
        "text_sec": "#334155",
        "text_muted": "#64748B",
        "icon_primary": "#0F172A",
        "icon_sec": "#334155",
        "icon_muted": "#64748B",
        "accent": "#E11D48",
        "accent_hover": "#BE123C",
        "accent_pressed": "#9F1239",
        "accent_soft": "#E11D48",
        "accent_tint": "#FFF1F2",
        "accent_tint_border": "#FDA4AF",
        "tool_active_bg": "#FFE4E6",
        "canvas_bg": "#DFE4EC",
        "scroll_track": "#E2E7F0",
        "scroll_border": "#CBD4E1",
        "scroll_handle": "#8A96A8",
        "scroll_handle_hover": "#5D6B80",
        "slider_track": "#D8E0EC",
        "slider_border": "#B8C4D6",
        "shimmer_idle": "#DCE3EE",
        "shimmer_base": "#DCE3EE",
        "shimmer_mid": "#B8C5D8",
    },
}


def get_palette(theme: str) -> dict[str, str]:
    return PALETTES["light" if theme == "light" else "dark"]


def main_window_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QMainWindow {{
    background-color: {p['bg']};
    color: {p['text']};
    font-size: 13px;
}}
QToolBar {{
    background-color: {p['surface']};
    border: none;
    border-bottom: 1px solid {p['border']};
    padding: 8px 18px;
    spacing: 8px;
}}
QToolBar QPushButton {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 500;
}}
QToolBar QPushButton:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
}}
QToolBar QPushButton:pressed {{
    background-color: {p['surface_pressed']};
}}
QToolBar QPushButton:disabled {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p['text_muted']};
}}
QToolBar QPushButton#openBtn {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    padding: 8px 16px;
}}
QToolBar QPushButton#openBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['border_strong']};
    color: {p['text']};
}}
QToolBar QPushButton#openBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QToolBar QPushButton#saveBtn {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    border-radius: 8px;
    font-size: 13px;
    font-weight: 700;
    padding: 9px 22px;
}}
QToolBar QPushButton#saveBtn:hover {{
    background-color: {p['accent_hover']};
    border: 1px solid {p['accent_hover']};
    color: #FFFFFF;
}}
QToolBar QPushButton#saveBtn:pressed {{
    background-color: {p['accent_pressed']};
    border: 1px solid {p['accent_pressed']};
    color: #FFFFFF;
}}
QToolBar QPushButton#saveBtn:disabled {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p['text_muted']};
}}
QFrame#selectionModesGroup {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 9px;
}}
QLabel#selectionModesLabel {{
    color: {p['text_sec']};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    border: none;
    padding-left: 4px;
    padding-right: 4px;
}}
QToolBar QPushButton#toolModeBtn {{
    background-color: {p['surface']};
    color: {p['text_sec']};
    border: 2px solid {p['border']};
    border-radius: 7px;
    padding: 0px;
}}
QToolBar QPushButton#toolModeBtn:hover {{
    background-color: {p['surface_hover']};
    border: 2px solid {p['border_strong']};
}}
QToolBar QPushButton#toolModeBtn:checked {{
    background-color: {p['tool_active_bg']};
    border: 2px solid {p['accent']};
}}
QToolBar QPushButton#iconTopBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 7px 13px;
    font-size: 12px;
    font-weight: 600;
}}
QToolBar QPushButton#iconTopBtn:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
}}
QToolBar QPushButton#iconOnlyTopBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0px;
}}
QToolBar QPushButton#iconOnlyTopBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['border']};
}}
QToolBar QPushButton#iconOnlyTopBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QToolBar QPushButton#quotaPillBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border']};
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QToolBar QPushButton#quotaPillBtn:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
}}
QToolBar QPushButton#quotaPillBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QToolBar QPushButton#quotaPillBtn[quotaState="low"] {{
    background-color: {p['accent_tint']};
    color: {p['accent_soft']};
    border: 1px solid {p['accent_tint_border']};
}}
QToolBar QPushButton#quotaPillBtn[quotaState="low"]:hover {{
    border: 1px solid {p['accent']};
    color: {p['text']};
}}
QToolBar QPushButton#quotaPillBtn[quotaState="empty"] {{
    background-color: {p['accent_tint']};
    color: {p['accent']};
    border: 1px solid {p['accent']};
    font-weight: 700;
}}
QToolBar QPushButton#quotaPillBtn[quotaState="empty"]:hover {{
    background-color: {p['accent']};
    color: #FFFFFF;
}}
QToolBar QPushButton#quotaPillBtn[quotaState="pro"] {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border_strong']};
    font-weight: 700;
}}
QToolBar QPushButton#quotaPillBtn[quotaState="pro"]:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
}}
QDockWidget, QDockWidget#thumbDock {{
    background-color: {p['sidebar_bg']};
    color: {p['text_sec']};
    font-size: 12px;
    font-weight: 700;
    border: none;
}}
QDockWidget::title, QDockWidget#thumbDock::title {{
    background-color: {p['sidebar_bg']};
    color: {p['text_sec']};
    padding: 11px 14px;
    border-bottom: 1px solid {p['border']};
}}
QScrollArea, QScrollArea#thumbScroll {{
    background-color: {p['sidebar_bg']};
    border: none;
    border-right: 1px solid {p['border']};
    border-left: 1px solid {p['border']};
}}
QWidget#thumbViewport, QWidget#thumbContainer {{
    background-color: {p['sidebar_bg']};
}}
/* High-Contrast Sleek Scrollbars */
QScrollBar:vertical {{
    background: {p['scroll_track']};
    width: 15px;
    margin: 0px;
    border-left: 1px solid {p['scroll_border']};
}}
QScrollBar::handle:vertical {{
    background: {p['scroll_handle']};
    border-radius: 6px;
    min-height: 46px;
    margin: 2px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p['scroll_handle_hover']};
}}
QScrollBar::handle:vertical:pressed {{
    background: {p['accent']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: {p['scroll_track']};
    height: 15px;
    margin: 0px;
    border-top: 1px solid {p['scroll_border']};
}}
QScrollBar::handle:horizontal {{
    background: {p['scroll_handle']};
    border-radius: 6px;
    min-width: 46px;
    margin: 2px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {p['scroll_handle_hover']};
}}
QScrollBar::handle:horizontal:pressed {{
    background: {p['accent']};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
QStatusBar {{
    background-color: {p['surface']};
    color: {p['text_muted']};
    border-top: 1px solid {p['border']};
    font-size: 12px;
    min-height: 28px;
    padding: 4px 16px;
}}
QStatusBar QLabel {{
    color: {p['text_sec']};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}}
QStatusBar::item {{
    border: none;
}}
QMessageBox {{
    background-color: {p['surface']};
    color: {p['text']};
}}
QMessageBox QLabel {{
    color: {p['text_sec']};
    font-size: 13px;
}}
QMessageBox QPushButton {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 7px;
    padding: 7px 16px;
    font-size: 12px;
    font-weight: 600;
}}
QMessageBox QPushButton:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
}}
"""


def empty_overlay_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QFrame#emptyStateCard {{
    background-color: {p['surface']};
    border: 2px dashed {p['border_strong']};
    border-radius: 18px;
}}
QFrame#emptyStateCard[dragActive="true"] {{
    background-color: {p['accent_tint']};
    border: 2px dashed {p['accent']};
    border-radius: 18px;
}}
QFrame#emptyIconBadge {{
    background-color: {p['accent_tint']};
    border: 1px solid {p['accent_tint_border']};
    border-radius: 28px;
}}
QLabel#emptyTitle {{
    color: {p['text']};
    font-size: 20px;
    font-weight: 700;
    background: transparent;
    border: none;
}}
QLabel#emptySub {{
    color: {p['text_muted']};
    font-size: 13px;
    font-weight: 400;
    background: transparent;
    border: none;
}}
QLabel#emptyFormats {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 500;
    background: transparent;
    border: none;
    padding: 0px;
}}
QPushButton#emptyOpenBtn {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    border-radius: 11px;
    padding: 14px 34px;
    font-size: 15px;
    font-weight: 700;
}}
QPushButton#emptyOpenBtn:hover {{
    background-color: {p['accent_hover']};
    border: 1px solid {p['accent_hover']};
}}
QPushButton#emptyOpenBtn:pressed {{
    background-color: {p['accent_pressed']};
    border: 1px solid {p['accent_pressed']};
}}
"""


def zoom_dock_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QFrame#canvasZoomDock {{
    background-color: {p['surface']};
    border: 1px solid {p['border_strong']};
    border-radius: 12px;
}}
QPushButton#zoomBtn {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 0px;
}}
QPushButton#zoomBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
    color: {p['text']};
}}
QPushButton#zoomBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QPushButton#zoomPctBtn {{
    background-color: transparent;
    color: {p['text']};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 4px 8px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#zoomPctBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['border']};
    color: {p['accent']};
}}
"""


def zoom_menu_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QMenu {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 10px;
    padding: 5px;
    font-size: 12px;
    font-weight: 600;
}}
QMenu::item {{
    padding: 7px 16px;
    border-radius: 6px;
    color: {p['text_sec']};
}}
QMenu::item:selected {{
    background-color: {p['tool_active_bg']};
    color: {p['text']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['border']};
    margin: 4px 8px;
}}
"""


def floating_bar_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QFrame#floatingGenBar {{
    background-color: {p['surface']};
    border: 1px solid {p['border_strong']};
    border-radius: 14px;
}}
QLineEdit {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 2px solid {p['border_strong']};
    border-radius: 9px;
    padding: 7px 14px;
    font-size: 14px;
    font-weight: 500;
    selection-background-color: {p['accent']};
}}
QLineEdit:focus {{
    background-color: {p['surface']};
    border: 2px solid {p['accent']};
}}
QPushButton#confirmBtn {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    border-radius: 9px;
    padding: 9px 20px;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#confirmBtn:hover {{
    background-color: {p['accent_hover']};
    border: 1px solid {p['accent_hover']};
}}
QPushButton#confirmBtn:pressed {{
    background-color: {p['accent_pressed']};
    border: 1px solid {p['accent_pressed']};
}}
QPushButton#confirmBtn:disabled {{
    background-color: {p['border']};
    border: 1px solid {p['border']};
    color: {p['text_muted']};
}}
QPushButton#secBtn {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 9px;
    padding: 9px 15px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#secBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
}}
QPushButton#secBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QPushButton#secBtn:disabled {{
    background-color: transparent;
    color: {p['text_muted']};
    border: 1px solid {p['border']};
}}
QFrame#formatToolbar {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QFrame#nudgeCard {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QLabel#nudgeLabel {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QPushButton#quickDateBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 0px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#quickDateBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
    color: {p['text']};
}}
QFrame#vSep {{
    background-color: {p['border_strong']};
    max-width: 1px;
    min-width: 1px;
    border: none;
}}
QPushButton#iconToggleBtn {{
    background-color: {p['surface']};
    color: {p['text_sec']};
    border: 1px solid {p['border']};
    border-radius: 7px;
    padding: 0px;
}}
QPushButton#iconToggleBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['border_strong']};
}}
QPushButton#iconToggleBtn:checked {{
    background-color: {p['accent']};
    border: 1px solid {p['accent']};
    color: #FFFFFF;
}}
QPushButton#fontArrowBtn, QPushButton#nudgeBtn {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 7px;
    padding: 0px;
}}
QPushButton#fontArrowBtn:hover, QPushButton#nudgeBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
}}
QPushButton#fontArrowBtn:pressed, QPushButton#nudgeBtn:pressed {{
    background-color: {p['accent']};
    border: 1px solid {p['accent']};
}}
QLabel {{
    color: {p['text_sec']};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
    border: none;
}}
QLabel#editHeaderLbl {{
    color: {p['text']};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#fontBadge {{
    color: {p['text']};
    background-color: {p['surface']};
    border: 1px solid {p['border_strong']};
    border-radius: 7px;
    font-size: 12px;
    font-weight: 600;
    padding: 3px 10px;
}}
QFrame#footerSep {{
    background-color: {p['border']};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QPushButton#advancedToggleBtn {{
    background-color: transparent;
    color: {p['text_muted']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#advancedToggleBtn:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
}}
QFrame#advancedPanel {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QLabel#keyHintPrimary {{
    color: rgba(255, 255, 255, 0.85);
    background-color: rgba(255, 255, 255, 0.16);
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 10px;
    font-weight: 600;
}}
QLabel#keyHintSec {{
    color: {p['text_muted']};
    background-color: {p['surface']};
    border: 1px solid {p['border_strong']};
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 10px;
    font-weight: 600;
}}
QLabel#btnTextPrimary {{
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
    border: none;
}}
QLabel#btnTextSec {{
    color: {p['text']};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QLabel#dragHintLbl {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 500;
    background: transparent;
    border: none;
}}
QLabel#statusLbl {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 400;
}}
QSlider::groove:horizontal {{
    height: 8px;
    background: {p['slider_track']};
    border: 1px solid {p['slider_border']};
    border-radius: 4px;
}}
QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #E11D48, stop:1 #FB7185);
    border: 1px solid #E11D48;
    border-radius: 4px;
}}
QSlider::add-page:horizontal {{
    background: {p['slider_track']};
    border-radius: 4px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid #E11D48;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{
    background: #FFF1F2;
    border: 2px solid #FB7185;
}}
QSlider::handle:horizontal:pressed {{
    background: #FFE4E6;
    border: 2px solid #BE123C;
}}
"""


def settings_dialog_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QDialog {{
    background-color: {p['surface']};
    border: 1px solid {p['border_strong']};
}}
QLabel#titleLbl {{
    color: {p['text']};
    font-size: 16px;
    font-weight: 700;
    background: transparent;
    border: none;
}}
QLabel#secLbl {{
    color: {p['text_muted']};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QPushButton#langBtn, QPushButton#themeBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 2px solid {p['border']};
    border-radius: 8px;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#langBtn:hover, QPushButton#themeBtn:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
    border: 2px solid {p['border_strong']};
}}
QPushButton#langBtn:checked, QPushButton#themeBtn:checked {{
    background-color: {p['accent_tint']};
    color: {p['text']};
    border: 2px solid {p['accent']};
}}
QPushButton#closeSettingsBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 8px 20px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#closeSettingsBtn:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
}}
QPushButton#deactivateBtn {{
    background-color: {p['accent_tint']};
    color: {p['accent']};
    border: 1px solid {p['accent_tint_border']};
    border-radius: 7px;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#deactivateBtn:hover {{
    background-color: {p['accent']};
    border: 1px solid {p['accent']};
    color: #FFFFFF;
}}
QFrame#licenseCard {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 9px;
}}
QLabel#licenseStatusLbl {{
    color: {p['text']};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
    border: none;
}}
QLabel#licenseSubLbl {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 500;
    background: transparent;
    border: none;
}}
QPushButton#openLicenseBtn {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    border-radius: 7px;
    padding: 7px 14px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#openLicenseBtn:hover {{
    background-color: {p['accent_hover']};
    border: 1px solid {p['accent_hover']};
}}
"""


def trial_dialog_qss(theme: str) -> str:
    p = get_palette(theme)
    return f"""
QDialog {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
}}
QLabel#trialBadge {{
    background-color: {p['accent_tint']};
    color: {p['accent_soft']};
    border: 1px solid {p['accent_tint_border']};
    border-radius: 11px;
    padding: 4px 11px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#trialHeadline {{
    color: {p['text']};
    font-size: 19px;
    font-weight: 800;
    background: transparent;
    border: none;
}}
QLabel#trialBody {{
    color: {p['text_sec']};
    font-size: 13px;
    font-weight: 400;
    background: transparent;
    border: none;
}}
QFrame#activationStepsCard {{
    background-color: {p['surface_elev']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QLabel#activationStepsTitle {{
    color: {p['text']};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
    border: none;
}}
QLabel#trialStepNum {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 800;
}}
QLabel#trialStepText {{
    color: {p['text_sec']};
    font-size: 12px;
    font-weight: 400;
    background: transparent;
    border: none;
}}
QPushButton#pasteKeyBtn {{
    background-color: {p['surface_elev']};
    color: {p['text_sec']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#pasteKeyBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
    color: {p['text']};
}}
QPushButton#pasteKeyBtn:disabled {{
    color: {p['text_muted']};
    border: 1px solid {p['border']};
}}
QPushButton#purchaseBtn {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    border-radius: 9px;
    padding: 12px 20px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#purchaseBtn:hover {{
    background-color: {p['accent_hover']};
    border: 1px solid {p['accent_hover']};
}}
QPushButton#purchaseBtn:pressed {{
    background-color: {p['accent_pressed']};
    border: 1px solid {p['accent_pressed']};
}}
QPushButton#purchaseBtn:disabled {{
    background-color: {p['border']};
    border: 1px solid {p['border']};
    color: {p['text_muted']};
}}
QFrame#trialDivider {{
    background-color: {p['border']};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QLabel#activationSectionLbl {{
    color: {p['text_muted']};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QLineEdit#licenseKeyInput {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 13px;
    font-weight: 600;
    selection-background-color: {p['accent']};
}}
QLineEdit#licenseKeyInput:focus {{
    background-color: {p['surface']};
    border: 1px solid {p['accent']};
}}
QLineEdit#licenseKeyInput:disabled {{
    color: {p['text_muted']};
}}
QPushButton#activateInlineBtn {{
    background-color: {p['surface_elev']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 9px 16px;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#activateInlineBtn:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['accent']};
}}
QPushButton#activateInlineBtn:pressed {{
    background-color: {p['surface_pressed']};
}}
QPushButton#activateInlineBtn:disabled {{
    color: {p['text_muted']};
    border: 1px solid {p['border']};
}}
QLabel#trialErrorLbl {{
    color: {p['accent_soft']};
    background-color: {p['accent_tint']};
    border: 1px solid {p['accent_tint_border']};
    border-radius: 7px;
    padding: 8px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#trialSuccessLbl {{
    color: #10B981;
    background-color: rgba(16, 185, 129, 0.10);
    border: 1px solid rgba(16, 185, 129, 0.35);
    border-radius: 7px;
    padding: 8px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#dismissTrialBtn {{
    background-color: transparent;
    color: {p['text_muted']};
    border: none;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#dismissTrialBtn:hover {{
    color: {p['text']};
}}
"""


class _DialogOpenAnimator(QObject):
    """Smooth fade-in + subtle upward slide-in animation for any QDialog window."""

    def __init__(self, dialog: QWidget, duration_ms: int = 185, slide_px: int = 12):
        super().__init__(dialog)
        self._dlg = dialog
        self._duration_ms = duration_ms
        self._slide_px = slide_px
        self._animated_once = False
        self._target_pos: QPoint | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self._duration_ms)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        self._anim.finished.connect(self._on_finished)

    def eventFilter(self, obj, event):
        if obj is self._dlg and event.type() == QEvent.Type.Show and not self._animated_once:
            self._animated_once = True
            self._dlg.setWindowOpacity(0.0)
            QTimer.singleShot(0, self._start_animation)
        return super().eventFilter(obj, event)

    def _start_animation(self):
        if not self._dlg.isVisible():
            return
        self._target_pos = QPoint(self._dlg.pos())
        self._dlg.move(self._target_pos.x(), self._target_pos.y() + self._slide_px)
        self._anim.start()

    def _on_step(self, value):
        t = float(value)
        self._dlg.setWindowOpacity(max(0.0, min(1.0, t)))
        if self._target_pos is not None:
            dy = int(round((1.0 - t) * self._slide_px))
            self._dlg.move(self._target_pos.x(), self._target_pos.y() + dy)

    def _on_finished(self):
        self._dlg.setWindowOpacity(1.0)
        if self._target_pos is not None:
            self._dlg.move(self._target_pos)


def install_dialog_open_animation(dialog: QWidget, duration_ms: int = 185, slide_px: int = 12) -> None:
    """Attaches a smooth, hardware-composited opening animation to a dialog window."""
    animator = _DialogOpenAnimator(dialog, duration_ms=duration_ms, slide_px=slide_px)
    dialog._open_animator = animator
    dialog.installEventFilter(animator)

