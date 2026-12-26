"""
Clean monochrome SVG vector icon library for ReFill.
Uses PyQt6.QtSvg.QSvgRenderer for crisp, HiDPI-ready vector icons with zero external dependencies.
"""

from __future__ import annotations

from functools import lru_cache
from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer


_SVG_PATHS: dict[str, str] = {
    # Documents & File Actions
    "file-open": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<line x1="12" y1="18" x2="12" y2="12"/>'
        '<polyline points="9 15 12 12 15 15"/>'
    ),
    "file-text": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<line x1="8" y1="13" x2="16" y2="13"/>'
        '<line x1="8" y1="17" x2="13" y2="17"/>'
    ),
    "save": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
        '<polyline points="17 21 17 13 7 13 7 21"/>'
        '<polyline points="7 3 7 8 15 8"/>'
    ),
    "undo": (
        '<path d="M3 7v6h6"/>'
        '<path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>'
    ),
    "redo": (
        '<path d="M21 7v6h-6"/>'
        '<path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3L21 13"/>'
    ),

    # Selection Modes
    "select-rect": (
        '<rect x="4" y="5" width="16" height="14" rx="2" stroke-dasharray="3.2 2.4"/>'
        '<circle cx="4" cy="5" r="1.5" fill="currentColor" stroke="none"/>'
        '<circle cx="20" cy="5" r="1.5" fill="currentColor" stroke="none"/>'
        '<circle cx="4" cy="19" r="1.5" fill="currentColor" stroke="none"/>'
        '<circle cx="20" cy="19" r="1.5" fill="currentColor" stroke="none"/>'
    ),
    "select-lasso": (
        '<path d="M7 17.5C3.8 15.5 3.5 10.5 7 7.5c3.5-3 9.5-3 12.5.5 2.5 2.8 1.8 7.2-1.8 9-2.8 1.4-6.4 1.2-8.7.5"/>'
        '<ellipse cx="7.5" cy="19" rx="2.6" ry="1.8"/>'
    ),
    "select-polygon": (
        '<polygon points="5,17 7,6 17,4 20,14 13,20"/>'
        '<circle cx="5" cy="17" r="1.6" fill="currentColor" stroke="none"/>'
        '<circle cx="7" cy="6" r="1.6" fill="currentColor" stroke="none"/>'
        '<circle cx="17" cy="4" r="1.6" fill="currentColor" stroke="none"/>'
        '<circle cx="20" cy="14" r="1.6" fill="currentColor" stroke="none"/>'
        '<circle cx="13" cy="20" r="1.6" fill="currentColor" stroke="none"/>'
    ),

    # Zoom & Navigation
    "zoom-in": (
        '<circle cx="11" cy="11" r="7"/>'
        '<line x1="21" y1="21" x2="16.65" y2="16.65"/>'
        '<line x1="11" y1="8" x2="11" y2="14"/>'
        '<line x1="8" y1="11" x2="14" y2="11"/>'
    ),
    "zoom-out": (
        '<circle cx="11" cy="11" r="7"/>'
        '<line x1="21" y1="21" x2="16.65" y2="16.65"/>'
        '<line x1="8" y1="11" x2="14" y2="11"/>'
    ),
    "fit-screen": (
        '<polyline points="15 3 21 3 21 9"/>'
        '<polyline points="9 21 3 21 3 15"/>'
        '<line x1="21" y1="3" x2="14" y2="10"/>'
        '<line x1="3" y1="21" x2="10" y2="14"/>'
    ),

    # Primary Actions
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x-close": (
        '<line x1="18" y1="6" x2="6" y2="18"/>'
        '<line x1="6" y1="6" x2="18" y2="18"/>'
    ),
    "eraser": (
        '<path d="M20 20H7L3 16a2 2 0 0 1 0-2.83l9.17-9.17a2 2 0 0 1 2.83 0l5.66 5.66a2 2 0 0 1 0 2.83L13 20"/>'
        '<line x1="8.5" y1="10.5" x2="15.5" y2="17.5"/>'
    ),
    "sparkles": (
        '<path d="M12 3l1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8z"/>'
        '<path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/>'
    ),

    # Top Utility Icons
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 '
        '1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 '
        '1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 '
        '4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 '
        '0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 '
        '2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 '
        '0-1.51 1z"/>'
    ),
    "guide": (
        '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>'
        '<path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>'
    ),
    "help": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/>'
        '<circle cx="12" cy="17" r="0.8" fill="currentColor" stroke="none"/>'
    ),

    # Text Editing & Styling Icons
    "font-size": (
        '<polyline points="4 7 4 4 20 4 20 7"/>'
        '<line x1="12" y1="4" x2="12" y2="20"/>'
        '<line x1="9" y1="20" x2="15" y2="20"/>'
    ),
    "tone": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor" stroke="none"/>'
    ),
    "rotate": (
        '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/>'
        '<polyline points="21 3 21 8 16 8"/>'
    ),
    "stroke-weight": (
        '<line x1="4" y1="6" x2="20" y2="6" stroke-width="1.5"/>'
        '<line x1="4" y1="12" x2="20" y2="12" stroke-width="2.6"/>'
        '<line x1="4" y1="18.5" x2="20" y2="18.5" stroke-width="3.8"/>'
    ),
    "blur": (
        '<circle cx="12" cy="12" r="3"/>'
        '<circle cx="12" cy="12" r="7" stroke-dasharray="2.5 2.5" opacity="0.8"/>'
        '<circle cx="12" cy="12" r="10" stroke-dasharray="1.5 3" opacity="0.5"/>'
    ),
    "stretch": (
        '<polyline points="7 8 3 12 7 16"/>'
        '<polyline points="17 8 21 12 17 16"/>'
        '<line x1="3" y1="12" x2="21" y2="12"/>'
    ),
    "bold": (
        '<path d="M6 4h8a4 4 0 0 1 4 4 4 4 0 0 1-4 4H6z"/>'
        '<path d="M6 12h9a4 4 0 0 1 4 4 4 4 0 0 1-4 4H6z"/>'
    ),
    "underline": (
        '<path d="M6 3v7a6 6 0 0 0 6 6 6 6 0 0 0 6-6V3"/>'
        '<line x1="4" y1="21" x2="20" y2="21"/>'
    ),
    "font-family": (
        '<path d="M4 20L10 4h4l6 16"/>'
        '<line x1="6.8" y1="14" x2="17.2" y2="14"/>'
    ),
    "align-left": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<line x1="4" y1="12" x2="14" y2="12"/>'
        '<line x1="4" y1="18" x2="17" y2="18"/>'
    ),
    "align-center": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<line x1="7" y1="12" x2="17" y2="12"/>'
        '<line x1="5" y1="18" x2="19" y2="18"/>'
    ),
    "align-right": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<line x1="10" y1="12" x2="20" y2="12"/>'
        '<line x1="7" y1="18" x2="20" y2="18"/>'
    ),
    "chevron-left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron-right": '<polyline points="9 18 15 12 9 6"/>',
    "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron-up": '<polyline points="18 15 12 9 6 15"/>',
    "grip": (
        '<circle cx="9" cy="6" r="1.2" fill="currentColor" stroke="none"/>'
        '<circle cx="15" cy="6" r="1.2" fill="currentColor" stroke="none"/>'
        '<circle cx="9" cy="12" r="1.2" fill="currentColor" stroke="none"/>'
        '<circle cx="15" cy="12" r="1.2" fill="currentColor" stroke="none"/>'
        '<circle cx="9" cy="18" r="1.2" fill="currentColor" stroke="none"/>'
        '<circle cx="15" cy="18" r="1.2" fill="currentColor" stroke="none"/>'
    ),
    "arrow-up": (
        '<line x1="12" y1="19" x2="12" y2="5"/>'
        '<polyline points="6 11 12 5 18 11"/>'
    ),
    "arrow-down": (
        '<line x1="12" y1="5" x2="12" y2="19"/>'
        '<polyline points="6 13 12 19 18 13"/>'
    ),
    "arrow-left": (
        '<line x1="19" y1="12" x2="5" y2="12"/>'
        '<polyline points="11 6 5 12 11 18"/>'
    ),
    "arrow-right": (
        '<line x1="5" y1="12" x2="19" y2="12"/>'
        '<polyline points="13 6 19 12 13 18"/>'
    ),
    "sliders": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<circle cx="9" cy="6" r="2" fill="#111113"/>'
        '<line x1="4" y1="12" x2="20" y2="12"/>'
        '<circle cx="15" cy="12" r="2" fill="#111113"/>'
        '<line x1="4" y1="18" x2="20" y2="18"/>'
        '<circle cx="11" cy="18" r="2" fill="#111113"/>'
    ),

    # Dialog / License Utility Icons
    "alert-triangle": (
        '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>'
        '<line x1="12" y1="9" x2="12" y2="13"/>'
        '<circle cx="12" cy="17" r="0.8" fill="currentColor" stroke="none"/>'
    ),
    "key": (
        '<circle cx="7.5" cy="15.5" r="4.5"/>'
        '<path d="M21 2l-9.6 9.6"/>'
        '<path d="M15.5 7.5l3 3L22 7l-3-3"/>'
    ),
    "refresh": (
        '<polyline points="23 4 23 10 17 10"/>'
        '<path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="8"/>'
        '<line x1="21" y1="21" x2="16.65" y2="16.65"/>'
    ),
    "external-link": (
        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
        '<polyline points="15 3 21 3 21 9"/>'
        '<line x1="10" y1="14" x2="21" y2="3"/>'
    ),
    "shield-check": (
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<polyline points="9 12 11 14 15 10"/>'
    ),

    # Theme Switcher Icons
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<line x1="12" y1="2" x2="12" y2="4"/>'
        '<line x1="12" y1="20" x2="12" y2="22"/>'
        '<line x1="4.93" y1="4.93" x2="6.34" y2="6.34"/>'
        '<line x1="17.66" y1="17.66" x2="19.07" y2="19.07"/>'
        '<line x1="2" y1="12" x2="4" y2="12"/>'
        '<line x1="20" y1="12" x2="22" y2="12"/>'
        '<line x1="6.34" y1="17.66" x2="4.93" y2="19.07"/>'
        '<line x1="19.07" y1="4.93" x2="17.66" y2="6.34"/>'
    ),
    "moon": (
        '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
    ),
    "monitor": (
        '<rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>'
        '<line x1="8" y1="21" x2="16" y2="21"/>'
        '<line x1="12" y1="17" x2="12" y2="21"/>'
    ),

    # Signature / Stamp / Quick Date Icons
    "pen-tool": (
        '<path d="M12 19l7-7 3 3-7 7-3-3z"/>'
        '<path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18l5-5z"/>'
        '<path d="M2 2l7.586 7.586"/>'
        '<circle cx="11" cy="11" r="2"/>'
    ),
    "calendar": (
        '<rect x="3" y="4" width="18" height="18" rx="2" ry="2"/>'
        '<line x1="16" y1="2" x2="16" y2="6"/>'
        '<line x1="8" y1="2" x2="8" y2="6"/>'
        '<line x1="3" y1="10" x2="21" y2="10"/>'
    ),
    "upload": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/>'
        '<line x1="12" y1="3" x2="12" y2="15"/>'
    ),
    "trash": (
        '<polyline points="3 6 5 6 21 6"/>'
        '<path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>'
    ),
}


@lru_cache(maxsize=256)
def render_svg_pixmap(
    name: str,
    color: str = "#E4E4E7",
    size: int = 20,
    stroke_width: float = 2.0,
) -> QPixmap:
    """Renders a named SVG icon to a crisp HiDPI QPixmap."""
    inner = _SVG_PATHS.get(name, _SVG_PATHS["file-text"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" color="{color}" '
        f'stroke-width="{stroke_width}" stroke-linecap="round" stroke-linejoin="round">'
        f"{inner}"
        f"</svg>"
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    dpr = 2
    px = size * dpr
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pixmap.setDevicePixelRatio(float(dpr))
    return pixmap


def get_icon(
    name: str,
    color: str = "#E4E4E7",
    size: int = 20,
    stroke_width: float = 2.0,
) -> QIcon:
    """Returns a QIcon for the requested vector icon name."""
    return QIcon(render_svg_pixmap(name, color=color, size=size, stroke_width=stroke_width))
