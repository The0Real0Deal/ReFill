"""
משטח עבודה ולוח בקרה צף דו-שלבי (Progressive Disclosure Workspace & Floating UI) עבור ReFill:
- מצב ריק (Empty State): כרטיס פתיחה נקי במרכז עם כפתור ראשי בולט "פתח מסמך" ואייקון וקטורי.
- מצב מסמך פתוח: פקדי זום נגישים (+ / % / - / התאמה למסך) מעוגנים קבוע לפינת הקנבס (לא זזים בגלילה).
- אנימציית זום חלקה (OutCubic) עם רינדור יציב ללא QGraphicsEffect או הבהובי hover בחלונות.
- תמיכה מלאה בערכת נושא כהה (Dark) ובהירה (Light).
"""

from PyQt6.QtWidgets import (
    QApplication, QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsRectItem,
    QGraphicsPolygonItem, QFrame, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
    QLineEdit, QPushButton, QLabel, QSlider, QSizePolicy, QDialog, QCheckBox, QMenu
)
from PyQt6.QtGui import (
    QPixmap, QImage, QPainter, QColor, QPen, QBrush, QLinearGradient, QPainterPath,
    QFont, QMouseEvent, QWheelEvent, QKeyEvent, QKeySequence, QPolygonF
)
from PyQt6.QtCore import (
    Qt, QPoint, QPointF, QRect, QRectF, QSize, QTimer, QEvent,
    pyqtSignal, pyqtProperty, QPropertyAnimation, QEasingCurve
)
from datetime import date
import os

from mask_processor import CANDIDATE_FONTS
from ui_icons import get_icon, render_svg_pixmap
from theme import (
    get_palette, empty_overlay_qss, zoom_dock_qss, zoom_menu_qss,
    floating_bar_qss, install_dialog_open_animation
)

SUPPORTED_DROP_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def extract_supported_drop_path(mime_data) -> str | None:
    """Extracts the first supported local PDF/image file path from a Qt QMimeData object."""
    if mime_data is None or not mime_data.hasUrls():
        return None
    for url in mime_data.urls():
        if url.isLocalFile():
            local = url.toLocalFile()
            if os.path.isfile(local) and os.path.splitext(local)[1].lower() in SUPPORTED_DROP_EXTS:
                return local
    return None


def _nudge_step_for_modifiers(mods) -> float:
    if mods & Qt.KeyboardModifier.ShiftModifier:
        return 10.0
    if mods & Qt.KeyboardModifier.AltModifier:
        return 1.0
    return 3.0


class PromptLineEdit(QLineEdit):
    """תיבת קלט עם התאמת כיוון אוטומטית (RTL לעברית / LTR לאנגלית ומספרים) ותמיכה ב-Ctrl+Z ו-Esc."""
    undo_document_requested = pyqtSignal()
    escape_pressed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._default_lang = "he"
        self.textChanged.connect(self._update_text_direction)

    def set_default_language(self, lang: str):
        self._default_lang = lang if lang in ("he", "en") else "he"
        self._update_text_direction(self.text())

    def _update_text_direction(self, text: str):
        stripped = (text or "").strip()
        if not stripped:
            is_rtl = (self._default_lang != "en")
        else:
            direction: str | None = None
            for ch in stripped:
                cp = ord(ch)
                if 0x0590 <= cp <= 0x08FF:
                    direction = "rtl"
                    break
                if ch.isalpha():
                    direction = "ltr"
                    break
            # Pure numbers / dates / symbols (e.g. "1,250.00" or "19/11/2026") feel natural in LTR
            is_rtl = (direction == "rtl")

        target_dir = Qt.LayoutDirection.RightToLeft if is_rtl else Qt.LayoutDirection.LeftToRight
        target_align = (
            (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if is_rtl
            else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        )
        if self.layoutDirection() != target_dir:
            self.setLayoutDirection(target_dir)
        if self.alignment() != target_align:
            self.setAlignment(target_align)

    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.Type.ShortcutOverride and isinstance(e, QKeyEvent):
            if e.matches(QKeySequence.StandardKey.Undo) and not self.isUndoAvailable():
                self.undo_document_requested.emit()
                e.accept()
                return True
            if e.key() == Qt.Key.Key_Escape:
                self.escape_pressed.emit()
                e.accept()
                return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            e.accept()
            return
        if e.matches(QKeySequence.StandardKey.Undo) and not self.isUndoAvailable():
            self.undo_document_requested.emit()
            e.accept()
            return
        super().keyPressEvent(e)


class SkeletonShimmerBar(QWidget):
    """רכיב Skeleton Loader מינימליסטי ואלגנטי המחליף פסי טעינה גנריים."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(3)
        self._active = False
        self._phase = 0.0
        self._theme = "dark"
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme: str):
        self._theme = theme
        self.update()

    def set_active(self, active: bool):
        self._active = active
        if active:
            self._phase = 0.0
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.025) % 1.0
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        pal = get_palette(self._theme)

        painter.setPen(Qt.PenStyle.NoPen)
        if not self._active:
            painter.setBrush(QColor(pal["shimmer_idle"]))
            painter.drawRoundedRect(0, 0, w, h, 1.5, 1.5)
            return

        grad = QLinearGradient(0, 0, w, 0)
        p = self._phase
        c_base = QColor(pal["shimmer_base"])
        c_peak = QColor(pal["accent"])
        c_mid = QColor(pal["shimmer_mid"])

        grad.setColorAt(0.0, c_base)
        grad.setColorAt(max(0.0, min(1.0, p - 0.18)), c_base)
        grad.setColorAt(max(0.0, min(1.0, p - 0.06)), c_mid)
        grad.setColorAt(p, c_peak)
        grad.setColorAt(max(0.0, min(1.0, p + 0.06)), c_mid)
        grad.setColorAt(max(0.0, min(1.0, p + 0.18)), c_base)
        grad.setColorAt(1.0, c_base)

        painter.setBrush(QBrush(grad))
        painter.drawRoundedRect(0, 0, w, h, 1.5, 1.5)


class EmptyStateOverlay(QFrame):
    """מסך פתיחה נקי וממוקד כאשר טרם נטען מסמך — מציג כפתור 'פתח מסמך' ראשי ובולט."""
    open_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyStateCard")
        self.lang = "he"
        self.theme = "dark"
        self.setFixedWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 36, 36, 32)
        layout.setSpacing(14)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_badge = QFrame()
        icon_badge.setObjectName("emptyIconBadge")
        icon_badge.setFixedSize(56, 56)
        badge_l = QVBoxLayout(icon_badge)
        badge_l.setContentsMargins(0, 0, 0, 0)
        badge_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_lbl = QLabel()
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_lbl.setStyleSheet("background: transparent; border: none;")
        badge_l.addWidget(self.icon_lbl)
        layout.addWidget(icon_badge, 0, Qt.AlignmentFlag.AlignCenter)

        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("emptyTitle")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_title)

        self.lbl_sub = QLabel()
        self.lbl_sub.setObjectName("emptySub")
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_sub)

        layout.addSpacing(6)

        self.btn_open = QPushButton()
        self.btn_open.setObjectName("emptyOpenBtn")
        self.btn_open.setIcon(get_icon("file-open", color="#FFFFFF", size=20, stroke_width=2.1))
        self.btn_open.setIconSize(QSize(20, 20))
        self.btn_open.setMinimumHeight(50)
        self.btn_open.setMinimumWidth(220)
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.clicked.connect(self.open_clicked.emit)
        layout.addWidget(self.btn_open, 0, Qt.AlignmentFlag.AlignCenter)

        layout.addSpacing(4)

        self.lbl_formats = QLabel("PDF  ·  PNG  ·  JPG  ·  WEBP")
        self.lbl_formats.setObjectName("emptyFormats")
        self.lbl_formats.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_formats, 0, Qt.AlignmentFlag.AlignCenter)

        self.setProperty("dragActive", False)
        self.set_theme("dark")
        self.set_language("he")
        self.adjustSize()

    def set_drag_active(self, active: bool):
        if bool(self.property("dragActive")) != bool(active):
            self.setProperty("dragActive", bool(active))
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def set_theme(self, theme: str):
        self.theme = theme
        pal = get_palette(theme)
        self.setStyleSheet(empty_overlay_qss(theme))
        self.icon_lbl.setPixmap(render_svg_pixmap("file-text", color=pal["accent_soft"], size=26, stroke_width=1.9))

    def set_language(self, lang: str):
        self.lang = lang
        is_en = (lang == "en")
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft)
        if is_en:
            self.lbl_title.setText("Open a Document to Start")
            self.lbl_sub.setText("Click below, drag & drop a PDF or image here, or press Ctrl+V to paste a screenshot.")
            self.btn_open.setText("  Open Document")
        else:
            self.lbl_title.setText("פתח מסמך כדי להתחיל")
            self.lbl_sub.setText("לחץ למטה, גרור קובץ PDF או תמונה לכאן, או לחץ Ctrl+V להדבקת צילום מסך.")
            self.btn_open.setText("  פתח מסמך")
        self.adjustSize()


class CanvasZoomDock(QFrame):
    """סרגל זום נגיש ומעוגן קבוע לפינת הקנבס (+ / % עם תפריט מהיר / - / התאמה למסך)."""
    zoom_in_clicked = pyqtSignal()
    zoom_out_clicked = pyqtSignal()
    fit_clicked = pyqtSignal()
    fit_width_clicked = pyqtSignal()
    zoom_100_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("canvasZoomDock")
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.lang = "he"
        self.theme = "dark"

        row = QHBoxLayout(self)
        row.setContentsMargins(7, 6, 7, 6)
        row.setSpacing(6)

        self.btn_zoom_out = QPushButton()
        self.btn_zoom_out.setObjectName("zoomBtn")
        self.btn_zoom_out.setFixedSize(34, 34)
        self.btn_zoom_out.setIconSize(QSize(17, 17))
        self.btn_zoom_out.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_zoom_out.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_zoom_out.clicked.connect(self.zoom_out_clicked.emit)
        row.addWidget(self.btn_zoom_out)

        self.btn_pct = QPushButton("100%")
        self.btn_pct.setObjectName("zoomPctBtn")
        self.btn_pct.setFixedSize(62, 34)
        self.btn_pct.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pct.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_pct.clicked.connect(self._open_zoom_menu)
        row.addWidget(self.btn_pct)

        self.btn_zoom_in = QPushButton()
        self.btn_zoom_in.setObjectName("zoomBtn")
        self.btn_zoom_in.setFixedSize(34, 34)
        self.btn_zoom_in.setIconSize(QSize(17, 17))
        self.btn_zoom_in.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_zoom_in.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_zoom_in.clicked.connect(self.zoom_in_clicked.emit)
        row.addWidget(self.btn_zoom_in)

        self.btn_fit = QPushButton()
        self.btn_fit.setObjectName("zoomBtn")
        self.btn_fit.setFixedSize(34, 34)
        self.btn_fit.setIconSize(QSize(16, 16))
        self.btn_fit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_fit.clicked.connect(self.fit_clicked.emit)
        row.addWidget(self.btn_fit)

        self.set_theme("dark")
        self.set_language("he")
        self.setFixedSize(self.sizeHint())
        self.hide()

    def _open_zoom_menu(self):
        is_en = (self.lang == "en")
        menu = QMenu(self)
        menu.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        menu.setStyleSheet(zoom_menu_qss(self.theme))

        act_page = menu.addAction("Fit to Page" if is_en else "התאם לעמוד")
        act_width = menu.addAction("Fit to Width" if is_en else "התאם לרוחב")
        menu.addSeparator()
        act_100 = menu.addAction("100%")

        act_page.triggered.connect(self.fit_clicked.emit)
        act_width.triggered.connect(self.fit_width_clicked.emit)
        act_100.triggered.connect(self.zoom_100_clicked.emit)

        menu_sz = menu.sizeHint()
        global_pos = self.btn_pct.mapToGlobal(QPoint(0, -menu_sz.height() - 6))
        menu.exec(global_pos)

    def set_theme(self, theme: str):
        self.theme = theme
        pal = get_palette(theme)
        self.setStyleSheet(zoom_dock_qss(theme))
        self.btn_zoom_out.setIcon(get_icon("zoom-out", color=pal["icon_primary"], size=17, stroke_width=2.1))
        self.btn_zoom_in.setIcon(get_icon("zoom-in", color=pal["icon_primary"], size=17, stroke_width=2.1))
        self.btn_fit.setIcon(get_icon("fit-screen", color=pal["icon_sec"], size=16, stroke_width=2.0))

    def set_zoom_percent(self, zoom_factor: float):
        self.btn_pct.setText(f"{int(round(zoom_factor * 100))}%")

    def set_language(self, lang: str):
        self.lang = lang
        is_en = (lang == "en")
        self.btn_zoom_in.setToolTip("Zoom In (+)" if is_en else "הגדל תצוגה (+)")
        self.btn_zoom_out.setToolTip("Zoom Out (-)" if is_en else "הקטן תצוגה (-)")
        self.btn_fit.setToolTip("Fit to Page" if is_en else "התאם לעמוד")
        self.btn_pct.setToolTip("Click for zoom presets" if is_en else "לחץ לבחירת רמת זום")


class FloatingGenFillBar(QFrame):
    """
    לוח בקרה צף דו-שלבי (Two-Stage Progressive Floating Bar):
    - ניתן לגרירה חופשית מהכותרת או מכל אזור רקע ריק.
    - שלב 'input': תיבת הקלדה עם התאמת כיוון אוטומטית (עברית/אנגלית) + כפתור תאריך.
    - שלב 'edit': פקדים חיוניים בלבד (גופן, הדגשה/קו תחתון, גודל, חצי מיקום) + 'התאמות מתקדמות' מתקפלות (מקופל כברירת מחדל), ללא תיבות ערכים מספריים.
    - שורת כפתורים תחתונה אחידה ('אשר [Enter]' ו-'ביטול [Esc]' בדיוק באותו מיקום בשני השלבים).
    """
    generate_ai_clicked = pyqtSignal(str)
    erase_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()
    accept_clicked = pyqtSignal()
    style_slider_changed = pyqtSignal(dict)
    nudge_requested = pyqtSignal(float, float)
    stage_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("floatingGenBar")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._updating = False
        self.current_font_idx = 0
        self.current_align = "center"
        self.lang = "he"
        self.theme = "dark"
        self.stage = "input"

        # Draggable popover state & entrance animation
        self._is_dragging_bar = False
        self._drag_start_global = QPoint()
        self._drag_start_pos = QPoint()
        self.user_dragged = False
        self._open_anim = QPropertyAnimation(self, b"pos", self)
        self._open_anim.setDuration(165)
        self._open_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 12, 16, 13)
        main_layout.setSpacing(10)

        # =====================================================================
        # DRAGGABLE HEADER (Shared across Step 1, Step 2, and Stamp mode)
        # =====================================================================
        self.header_bar = QWidget()
        self.header_bar.setCursor(Qt.CursorShape.OpenHandCursor)
        hdr_row = QHBoxLayout(self.header_bar)
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(7)

        self.grip_icon = QLabel()
        self.grip_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hdr_row.addWidget(self.grip_icon)

        self.hdr_icon = QLabel()
        self.hdr_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hdr_row.addWidget(self.hdr_icon)

        self.lbl_edit_header = QLabel()
        self.lbl_edit_header.setObjectName("editHeaderLbl")
        self.lbl_edit_header.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hdr_row.addWidget(self.lbl_edit_header)
        hdr_row.addStretch()

        self.lbl_key_hint = QLabel()
        self.lbl_key_hint.setObjectName("dragHintLbl")
        self.lbl_key_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hdr_row.addWidget(self.lbl_key_hint)
        main_layout.addWidget(self.header_bar)

        # =====================================================================
        # STAGE 1: Post-Selection Input Container (Auto-Direction Text Box + Quick Date)
        # =====================================================================
        self.input_stage_widget = QWidget()
        self.input_stage_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        input_layout = QVBoxLayout(self.input_stage_widget)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(8)

        prompt_row = QHBoxLayout()
        prompt_row.setContentsMargins(0, 0, 0, 0)
        prompt_row.setSpacing(8)

        self.txt_prompt = PromptLineEdit()
        self.txt_prompt.setMinimumHeight(40)
        self.txt_prompt.returnPressed.connect(self._on_submit)
        self.txt_prompt.escape_pressed.connect(self.cancel_clicked.emit)
        prompt_row.addWidget(self.txt_prompt, 1)

        self.btn_quick_date = QPushButton()
        self.btn_quick_date.setObjectName("quickDateBtn")
        self.btn_quick_date.setFixedHeight(40)
        self.btn_quick_date.setIconSize(QSize(15, 15))
        self.btn_quick_date.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quick_date.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_quick_date.clicked.connect(self._insert_today_date)
        prompt_row.addWidget(self.btn_quick_date)

        input_layout.addLayout(prompt_row)
        main_layout.addWidget(self.input_stage_widget)

        # =====================================================================
        # STAGE 2: Post-Generation Editing Menu (Essential Controls + Collapsible Advanced)
        # =====================================================================
        self.edit_stage_widget = QWidget()
        self.edit_stage_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        edit_layout = QVBoxLayout(self.edit_stage_widget)
        edit_layout.setContentsMargins(0, 0, 0, 0)
        edit_layout.setSpacing(10)

        # Top Essential Row: [Font + Bold/Underline + Size Slider] beside [Compact D-Pad]
        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(12)

        controls_col = QVBoxLayout()
        controls_col.setContentsMargins(0, 0, 0, 0)
        controls_col.setSpacing(10)

        # Quick Format Toolbar: Font Selector | Bold & Underline
        self.format_bar = QFrame()
        self.format_bar.setObjectName("formatToolbar")
        fmt_row = QHBoxLayout(self.format_bar)
        fmt_row.setContentsMargins(8, 5, 8, 5)
        fmt_row.setSpacing(6)

        self.font_ico = QLabel()
        fmt_row.addWidget(self.font_ico)

        self.btn_font_prev = QPushButton()
        self.btn_font_prev.setObjectName("fontArrowBtn")
        self.btn_font_prev.setFixedSize(28, 28)
        self.btn_font_prev.setIconSize(QSize(14, 14))
        self.btn_font_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_font_prev.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_font_prev.clicked.connect(lambda: self._cycle_font(-1))
        fmt_row.addWidget(self.btn_font_prev)

        self.lbl_font_num = QLabel()
        self.lbl_font_num.setObjectName("fontBadge")
        self.lbl_font_num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_font_num.setMinimumWidth(112)
        self.lbl_font_num.setFixedHeight(28)
        fmt_row.addWidget(self.lbl_font_num)

        self.btn_font_next = QPushButton()
        self.btn_font_next.setObjectName("fontArrowBtn")
        self.btn_font_next.setFixedSize(28, 28)
        self.btn_font_next.setIconSize(QSize(14, 14))
        self.btn_font_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_font_next.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_font_next.clicked.connect(lambda: self._cycle_font(1))
        fmt_row.addWidget(self.btn_font_next)

        sep1 = QFrame()
        sep1.setObjectName("vSep")
        sep1.setFixedHeight(20)
        fmt_row.addWidget(sep1)

        self.btn_bold = QPushButton()
        self.btn_bold.setObjectName("iconToggleBtn")
        self.btn_bold.setCheckable(True)
        self.btn_bold.setFixedSize(32, 28)
        self.btn_bold.setIconSize(QSize(14, 14))
        self.btn_bold.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bold.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_bold.toggled.connect(self._on_toggle_style_btn)
        fmt_row.addWidget(self.btn_bold)

        self.btn_underline = QPushButton()
        self.btn_underline.setObjectName("iconToggleBtn")
        self.btn_underline.setCheckable(True)
        self.btn_underline.setFixedSize(32, 28)
        self.btn_underline.setIconSize(QSize(14, 14))
        self.btn_underline.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_underline.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_underline.toggled.connect(self._on_toggle_style_btn)
        fmt_row.addWidget(self.btn_underline)

        fmt_row.addStretch()
        controls_col.addWidget(self.format_bar)

        # All sliders always visible in a clean 2-column grid (no collapsible section, no numeric boxes)
        self._slider_icons: list[tuple[QLabel, str]] = []
        sliders_grid = QGridLayout()
        sliders_grid.setContentsMargins(2, 2, 2, 0)
        sliders_grid.setHorizontalSpacing(18)
        sliders_grid.setVerticalSpacing(6)
        self.cell_size, self.lbl_size, self.sld_size = self._add_slider_cell(sliders_grid, 0, 0, "font-size", 6, 120, 20)
        self.cell_rot, self.lbl_rot, self.sld_rot = self._add_slider_cell(sliders_grid, 0, 1, "rotate", -80, 80, 0)
        self.cell_dark, self.lbl_dark, self.sld_dark = self._add_slider_cell(sliders_grid, 1, 0, "tone", -75, 75, 0)
        self.cell_blur, self.lbl_blur, self.sld_blur = self._add_slider_cell(sliders_grid, 1, 1, "blur", 0, 220, 80)
        self.cell_stroke, self.lbl_stroke, self.sld_stroke = self._add_slider_cell(sliders_grid, 2, 0, "stroke-weight", -50, 150, 0)
        self.cell_stretch, self.lbl_stretch, self.sld_stretch = self._add_slider_cell(sliders_grid, 2, 1, "stretch", 65, 145, 100)
        sliders_grid.setColumnStretch(0, 1)
        sliders_grid.setColumnStretch(1, 1)
        controls_col.addLayout(sliders_grid)
        body_row.addLayout(controls_col, 1)

        # Side Panel: Compact 2D Inverted-T D-Pad
        self.nudge_card = QFrame()
        self.nudge_card.setObjectName("nudgeCard")
        nudge_card_l = QVBoxLayout(self.nudge_card)
        nudge_card_l.setContentsMargins(10, 8, 10, 10)
        nudge_card_l.setSpacing(6)
        nudge_card_l.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_nudge = QLabel()
        self.lbl_nudge.setObjectName("nudgeLabel")
        self.lbl_nudge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nudge_card_l.addWidget(self.lbl_nudge)

        nudge_wrap = QWidget()
        nudge_wrap.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        nudge_grid = QGridLayout(nudge_wrap)
        nudge_grid.setContentsMargins(0, 0, 0, 0)
        nudge_grid.setHorizontalSpacing(4)
        nudge_grid.setVerticalSpacing(4)

        self.btn_nudge_up = self._make_nudge_btn(0.0, -3.0)
        self.btn_nudge_left = self._make_nudge_btn(-3.0, 0.0)
        self.btn_nudge_down = self._make_nudge_btn(0.0, 3.0)
        self.btn_nudge_right = self._make_nudge_btn(3.0, 0.0)

        nudge_grid.addWidget(self.btn_nudge_up, 0, 1)
        nudge_grid.addWidget(self.btn_nudge_left, 1, 0)
        nudge_grid.addWidget(self.btn_nudge_down, 1, 1)
        nudge_grid.addWidget(self.btn_nudge_right, 1, 2)
        nudge_card_l.addWidget(nudge_wrap, 0, Qt.AlignmentFlag.AlignCenter)

        body_row.addWidget(self.nudge_card, 0, Qt.AlignmentFlag.AlignTop)
        edit_layout.addLayout(body_row)

        main_layout.addWidget(self.edit_stage_widget)

        # =====================================================================
        # UNIFIED FOOTER (Identical bottom placement for Confirm & Cancel across Steps 1 & 2)
        # =====================================================================
        footer_sep = QFrame()
        footer_sep.setObjectName("footerSep")
        main_layout.addWidget(footer_sep)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(8)

        # Start side: Erase button (Step 1 only) OR muted drag/arrow hint (Step 2 / Stamp)
        self.btn_erase = QPushButton()
        self.btn_erase.setObjectName("secBtn")
        self.btn_erase.setIconSize(QSize(15, 15))
        self.btn_erase.setMinimumHeight(38)
        self.btn_erase.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_erase.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_erase.clicked.connect(self.erase_clicked.emit)
        footer_row.addWidget(self.btn_erase)

        self.lbl_drag_hint = QLabel()
        self.lbl_drag_hint.setObjectName("dragHintLbl")
        self.lbl_drag_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        footer_row.addWidget(self.lbl_drag_hint)

        footer_row.addStretch()

        # End side (anchored at bottom-left in RTL / bottom-right in LTR)
        self.btn_cancel = QPushButton()
        self.btn_cancel.setObjectName("secBtn")
        self.btn_cancel.setIconSize(QSize(14, 14))
        self.btn_cancel.setMinimumHeight(38)
        self.btn_cancel.setMinimumWidth(92)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_cancel.clicked.connect(self.cancel_clicked.emit)
        footer_row.addWidget(self.btn_cancel)

        self.btn_confirm = QPushButton()
        self.btn_confirm.setObjectName("confirmBtn")
        self.btn_confirm.setIconSize(QSize(15, 15))
        self.btn_confirm.setMinimumHeight(38)
        self.btn_confirm.setMinimumWidth(112)
        self.btn_confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_confirm.clicked.connect(self._on_confirm_clicked)
        footer_row.addWidget(self.btn_confirm)

        main_layout.addLayout(footer_row)

        # Bottom Shimmer Loader
        self.progress_bar = SkeletonShimmerBar(self)
        main_layout.addWidget(self.progress_bar)

        self.set_theme("dark")
        self.set_language("he")
        self.set_stage("input")
        self.hide()

    # -------------------------------------------------------------------------
    # Draggable Popover Support (Header or empty background area)
    # -------------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child is None or not isinstance(child, (QPushButton, QSlider, QLineEdit)):
                self._is_dragging_bar = True
                self._drag_start_global = event.globalPosition().toPoint()
                self._drag_start_pos = self.pos()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._is_dragging_bar:
            delta = event.globalPosition().toPoint() - self._drag_start_global
            target = self._drag_start_pos + delta
            parent = self.parentWidget()
            if parent is not None:
                vp = parent.viewport().geometry() if hasattr(parent, "viewport") else parent.rect()
                min_x = vp.left() + 8
                max_x = max(min_x, vp.right() - self.width() - 8)
                min_y = vp.top() + 8
                max_y = max(min_y, vp.bottom() - self.height() - 8)
                target = QPoint(
                    max(min_x, min(max_x, target.x())),
                    max(min_y, min(max_y, target.y())),
                )
            self.move(target)
            self.user_dragged = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._is_dragging_bar and event.button() == Qt.MouseButton.LeftButton:
            self._is_dragging_bar = False
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_clicked.emit()
            event.accept()
            return
        if self.stage in ("edit", "stamp"):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.accept_clicked.emit()
                event.accept()
                return
            step = _nudge_step_for_modifiers(event.modifiers())
            if event.key() == Qt.Key.Key_Left:
                self.nudge_requested.emit(-step, 0.0)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Right:
                self.nudge_requested.emit(step, 0.0)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Up:
                self.nudge_requested.emit(0.0, -step)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Down:
                self.nudge_requested.emit(0.0, step)
                event.accept()
                return
        super().keyPressEvent(event)

    def _on_confirm_clicked(self):
        if self.stage == "input":
            self._on_submit()
        else:
            self.accept_clicked.emit()

    def animate_show_at(self, target_pos: QPoint):
        """פותח את חלונית העריכה הצפה באנימציית החלקה חלקה ואלגנטית."""
        self._open_anim.stop()
        start_pos = QPoint(target_pos.x(), target_pos.y() + 10)
        self.move(start_pos)
        self.show()
        self.raise_()
        self._open_anim.setStartValue(start_pos)
        self._open_anim.setEndValue(target_pos)
        self._open_anim.start()

    def _insert_today_date(self):
        today_str = date.today().strftime("%d/%m/%Y")
        self.txt_prompt.setText(today_str)
        self.txt_prompt.setFocus()
        self.txt_prompt.selectAll()

    def _add_slider_cell(
        self,
        grid: QGridLayout,
        row: int,
        col: int,
        icon_name: str,
        min_v: int,
        max_v: int,
        val: int,
    ) -> tuple[QWidget, QLabel, QSlider]:
        wrap = QWidget()
        cell = QHBoxLayout(wrap)
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(6)

        ico = QLabel()
        ico.setFixedWidth(16)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._slider_icons.append((ico, icon_name))
        cell.addWidget(ico)

        lbl = QLabel()
        lbl.setFixedWidth(44)
        cell.addWidget(lbl)

        sld = self._make_ltr_slider(min_v, max_v, val)
        cell.addWidget(sld, 1)

        grid.addWidget(wrap, row, col)
        return wrap, lbl, sld

    def _make_nudge_btn(self, dx: float, dy: float) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("nudgeBtn")
        btn.setFixedSize(28, 26)
        btn.setIconSize(QSize(13, 13))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setAutoRepeat(True)
        btn.setAutoRepeatDelay(220)
        btn.setAutoRepeatInterval(38)

        def _emit_nudge(_checked=False, x=dx, y=dy):
            scale = _nudge_step_for_modifiers(QApplication.keyboardModifiers()) / 3.0
            self.nudge_requested.emit(x * scale, y * scale)

        btn.clicked.connect(_emit_nudge)
        return btn

    def _refresh_toggle_icons(self):
        pal = get_palette(self.theme)
        for btn, name, sz, sw in [
            (self.btn_bold, "bold", 14, 2.3),
            (self.btn_underline, "underline", 14, 2.1),
        ]:
            col = "#FFFFFF" if btn.isChecked() else pal["icon_primary"]
            btn.setIcon(get_icon(name, color=col, size=sz, stroke_width=sw))

    def _on_toggle_style_btn(self):
        self._refresh_toggle_icons()
        self._emit_sliders()

    def set_theme(self, theme: str):
        self.theme = theme
        pal = get_palette(theme)
        self.setStyleSheet(floating_bar_qss(theme))
        self.progress_bar.set_theme(theme)

        self.grip_icon.setPixmap(render_svg_pixmap("grip", color=pal["icon_muted"], size=14, stroke_width=2.0))
        self.btn_quick_date.setIcon(get_icon("calendar", color=pal["icon_sec"], size=15, stroke_width=2.0))
        self.btn_erase.setIcon(get_icon("eraser", color=pal["icon_primary"], size=15, stroke_width=2.0))
        self.btn_confirm.setIcon(get_icon("check", color="#FFFFFF", size=15, stroke_width=2.4))
        self.btn_cancel.setIcon(get_icon("x-close", color=pal["icon_muted"], size=14, stroke_width=2.1))
        self._update_header_icon()
        self.font_ico.setPixmap(render_svg_pixmap("font-family", color=pal["icon_muted"], size=15, stroke_width=2.0))

        for ico_lbl, name in self._slider_icons:
            ico_lbl.setPixmap(render_svg_pixmap(name, color=pal["accent_soft"], size=14, stroke_width=2.0))

        is_en = (self.lang == "en")
        prev_ico = "chevron-left" if is_en else "chevron-right"
        next_ico = "chevron-right" if is_en else "chevron-left"
        self.btn_font_prev.setIcon(get_icon(prev_ico, color=pal["icon_primary"], size=14, stroke_width=2.2))
        self.btn_font_next.setIcon(get_icon(next_ico, color=pal["icon_primary"], size=14, stroke_width=2.2))
        self.btn_nudge_left.setIcon(get_icon("arrow-left", color=pal["icon_primary"], size=13, stroke_width=2.2))
        self.btn_nudge_up.setIcon(get_icon("arrow-up", color=pal["icon_primary"], size=13, stroke_width=2.2))
        self.btn_nudge_down.setIcon(get_icon("arrow-down", color=pal["icon_primary"], size=13, stroke_width=2.2))
        self.btn_nudge_right.setIcon(get_icon("arrow-right", color=pal["icon_primary"], size=13, stroke_width=2.2))
        self._refresh_toggle_icons()

    def _update_header_icon(self):
        pal = get_palette(self.theme)
        if self.stage == "input":
            ico_name = "sparkles"
        elif self.stage == "stamp":
            ico_name = "pen-tool"
        else:
            ico_name = "sliders"
        self.hdr_icon.setPixmap(render_svg_pixmap(ico_name, color=pal["accent_soft"], size=16, stroke_width=2.0))

    def _fit_to_content(self):
        """Sizes the bar cleanly to its active stage so all sliders and buttons fit comfortably."""
        if self.stage == "input":
            target_w = 480
            min_h = 148
        elif self.stage == "stamp":
            target_w = 560
            min_h = 200
        else:
            target_w = 600
            min_h = 232
        self.setFixedWidth(target_w)
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.layout().activate()
        hint_h = self.sizeHint().height()
        self.setFixedHeight(max(min_h, hint_h))

    def set_stage(self, stage: str):
        self.stage = stage
        is_input = (stage == "input")
        is_stamp = (stage == "stamp")
        is_en = (self.lang == "en")

        self.input_stage_widget.setVisible(is_input)
        self.edit_stage_widget.setVisible(not is_input)
        self.btn_erase.setVisible(is_input)
        self.lbl_drag_hint.setVisible(not is_input)

        # In stamp mode, show only relevant controls (Size, Angle, Tone, Blur + D-Pad)
        self.format_bar.setVisible(not is_stamp)
        self.cell_stroke.setVisible(not is_stamp)
        self.cell_stretch.setVisible(not is_stamp)

        self._update_header_icon()
        if is_input:
            self.lbl_edit_header.setText("Replace Text" if is_en else "החלפת טקסט")
        elif is_stamp:
            self.lbl_edit_header.setText("Place Signature / Stamp" if is_en else "מיקום חתימה / חותמת")
        else:
            self.lbl_edit_header.setText("Edit New Text" if is_en else "עריכת הטקסט החדש")

        self._fit_to_content()
        self.stage_changed.emit()

    def set_language(self, lang: str):
        self.lang = lang
        is_en = (lang == "en")
        pal = get_palette(self.theme)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft)
        self.txt_prompt.set_default_language(lang)

        if is_en:
            self.txt_prompt.setPlaceholderText("Enter replacement text...")
            self.btn_quick_date.setText(" Date")
            self.btn_quick_date.setToolTip("Insert today's date (DD/MM/YYYY)")
            self.btn_confirm.setText(" Confirm")
            self.btn_cancel.setText(" Cancel")
            self.btn_erase.setText(" Clear Area")
            self.lbl_key_hint.setText("Enter · Esc")
            self.lbl_drag_hint.setText("Drag text or use arrow keys")
            self.lbl_nudge.setText("Position")
            self.btn_bold.setToolTip("Bold")
            self.btn_underline.setToolTip("Underline")
            self.btn_nudge_left.setToolTip("Move left (click 3px, Shift 10px, or hold)")
            self.btn_nudge_up.setToolTip("Move up (click 3px, Shift 10px, or hold)")
            self.btn_nudge_down.setToolTip("Move down (click 3px, Shift 10px, or hold)")
            self.btn_nudge_right.setToolTip("Move right (click 3px, Shift 10px, or hold)")
            self.btn_font_prev.setIcon(get_icon("chevron-left", color=pal["icon_primary"], size=14, stroke_width=2.2))
            self.btn_font_next.setIcon(get_icon("chevron-right", color=pal["icon_primary"], size=14, stroke_width=2.2))
            self.btn_font_prev.setToolTip("Previous font")
            self.btn_font_next.setToolTip("Next font")
            self.lbl_size.setText("Size")
            self.lbl_dark.setText("Tone")
            self.lbl_rot.setText("Angle")
            self.lbl_stroke.setText("Weight")
            self.lbl_blur.setText("Blur")
            self.lbl_stretch.setText("Width")
        else:
            self.txt_prompt.setPlaceholderText("הקלד טקסט חלופי...")
            self.btn_quick_date.setText(" תאריך")
            self.btn_quick_date.setToolTip("הזן את תאריך היום אוטומטית")
            self.btn_confirm.setText(" אשר")
            self.btn_cancel.setText(" ביטול")
            self.btn_erase.setText(" נקה אזור")
            self.lbl_key_hint.setText("אישור (Enter)  ·  ביטול (Esc)")
            self.lbl_drag_hint.setText("ניתן גם לגרור או להזיז בחצים")
            self.lbl_nudge.setText("מיקום")
            self.btn_bold.setToolTip("הדגשה (Bold)")
            self.btn_underline.setToolTip("קו תחתון (Underline)")
            self.btn_nudge_left.setToolTip("הזז שמאלה (לחיצה 3px, עם Shift 10px, או החזקה)")
            self.btn_nudge_up.setToolTip("הזז למעלה (לחיצה 3px, עם Shift 10px, או החזקה)")
            self.btn_nudge_down.setToolTip("הזז למטה (לחיצה 3px, עם Shift 10px, או החזקה)")
            self.btn_nudge_right.setToolTip("הזז ימינה (לחיצה 3px, עם Shift 10px, או החזקה)")
            self.btn_font_prev.setIcon(get_icon("chevron-right", color=pal["icon_primary"], size=14, stroke_width=2.2))
            self.btn_font_next.setIcon(get_icon("chevron-left", color=pal["icon_primary"], size=14, stroke_width=2.2))
            self.btn_font_prev.setToolTip("החלף לגופן הקודם")
            self.btn_font_next.setToolTip("החלף לגופן הבא")
            self.lbl_size.setText("גודל")
            self.lbl_dark.setText("כהות")
            self.lbl_rot.setText("זווית")
            self.lbl_stroke.setText("עובי")
            self.lbl_blur.setText("טשטוש")
            self.lbl_stretch.setText("רוחב")

        self.set_stage(self.stage)
        self._update_slider_labels()

    def _make_ltr_slider(self, min_v: int, max_v: int, val: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setMinimumHeight(24)
        s.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        s.setInvertedAppearance(False)
        s.setInvertedControls(False)
        s.setRange(min_v, max_v)
        s.setValue(val)
        s.setCursor(Qt.CursorShape.PointingHandCursor)
        s.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        s.valueChanged.connect(self._emit_sliders)
        return s

    def _cycle_font(self, step: int):
        self.current_font_idx = (self.current_font_idx + step) % len(CANDIDATE_FONTS)
        self._emit_sliders()

    def load_style_into_sliders(self, style: dict):
        self._updating = True
        px = int(style.get("pixel_size", 20))
        dark = int(round(float(style.get("darkness", 0.0))))
        rot10 = int(round(float(style.get("skew_angle", 0.0)) * 10.0))
        strk100 = int(round(float(style.get("stroke_delta", 0.0)) * 100.0))
        blur100 = int(round(float(style.get("blur_sigma", 0.8)) * 100.0))
        stretch = int(style.get("stretch", 100))
        is_bold = bool(style.get("bold", False))
        is_ul = bool(style.get("underline", False))
        align = str(style.get("align", "center"))
        f_name = style.get("font_family", "Arial")

        self.sld_size.setValue(px)
        self.sld_dark.setValue(dark)
        self.sld_rot.setValue(rot10)
        self.sld_stroke.setValue(strk100)
        self.sld_blur.setValue(blur100)
        self.sld_stretch.setValue(stretch)
        self.btn_bold.setChecked(is_bold)
        self.btn_underline.setChecked(is_ul)

        self.current_align = align if align in ("left", "center", "right") else "center"
        self._refresh_toggle_icons()

        if f_name in CANDIDATE_FONTS:
            self.current_font_idx = CANDIDATE_FONTS.index(f_name)
        else:
            self.current_font_idx = int(style.get("font_index", 0)) % len(CANDIDATE_FONTS)

        self._update_slider_labels()
        self._updating = False

    def _update_slider_labels(self):
        self.lbl_font_num.setText(CANDIDATE_FONTS[self.current_font_idx])

    def _emit_sliders(self):
        self._update_slider_labels()
        if self._updating:
            return
        self.style_slider_changed.emit({
            "pixel_size": self.sld_size.value(),
            "darkness": float(self.sld_dark.value()),
            "skew_angle": self.sld_rot.value() / 10.0,
            "stroke_delta": self.sld_stroke.value() / 100.0,
            "blur_sigma": self.sld_blur.value() / 100.0,
            "stretch": self.sld_stretch.value(),
            "bold": self.btn_bold.isChecked(),
            "underline": self.btn_underline.isChecked(),
            "align": self.current_align,
            "font_index": self.current_font_idx,
            "font_family": CANDIDATE_FONTS[self.current_font_idx],
        })

    def _on_submit(self):
        txt = self.txt_prompt.text().strip()
        if not txt:
            self.txt_prompt.setFocus()
            return
        self.generate_ai_clicked.emit(txt)

    def set_busy(self, busy: bool, status_msg: str = ""):
        self.btn_confirm.setEnabled(not busy)
        self.btn_erase.setEnabled(not busy)
        self.txt_prompt.setEnabled(not busy)
        self.progress_bar.set_active(busy)
        is_en = (self.lang == "en")
        if busy:
            self.btn_confirm.setText(" Processing..." if is_en else " מעבד...")
        else:
            self.btn_confirm.setText(" Confirm" if is_en else " אשר")


class DragDemoWidget(QWidget):
    """
    הדגמה ויזואלית מונפשת בלופ (60 FPS) הממחישה לחיצה + גרירה סביב טקסט במסמך.
    """
    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setFixedSize(330, 146)
        self._t = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def _tick(self):
        self._t = (self._t + 0.0085) % 1.0
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = self.width(), self.height()
        pal = get_palette(self.theme)

        # Background frame
        p.setPen(QPen(QColor(pal["border_strong"]), 1.0))
        p.setBrush(QColor(pal["canvas_bg"]))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 10, 10)

        # Mini paper document inside
        doc_rect = QRectF(28, 14, w - 56, h - 28)
        p.setPen(QPen(QColor("#CBD5E1" if self.theme == "light" else "#2D2D3B"), 1.0))
        p.setBrush(QColor("#FFFFFF" if self.theme == "light" else "#1B1B24"))
        p.drawRoundedRect(doc_rect, 6, 6)

        # Skeleton document lines
        line_col = QColor("#E2E8F0" if self.theme == "light" else "#2A2A36")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(line_col)
        p.drawRoundedRect(QRectF(doc_rect.left() + 18, doc_rect.top() + 18, 120, 7), 3, 3)
        p.drawRoundedRect(QRectF(doc_rect.left() + 18, doc_rect.top() + 34, 85, 7), 3, 3)
        p.drawRoundedRect(QRectF(doc_rect.left() + 18, doc_rect.bottom() - 24, 155, 7), 3, 3)

        # Target amount to select
        target_box = QRectF(doc_rect.center().x() - 56, doc_rect.center().y() - 12, 112, 30)
        p.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        p.setPen(QColor("#0F172A" if self.theme == "light" else "#F4F4F5"))
        p.drawText(target_box, Qt.AlignmentFlag.AlignCenter, "₪ 1,250.00")

        # Animation timeline:
        # 0.00 - 0.16: cursor moves to top-left corner
        # 0.16 - 0.28: press-down pulse
        # 0.28 - 0.72: smooth OutCubic drag to bottom-right corner
        # 0.72 - 0.92: hold completed selection + check badge
        # 0.92 - 1.00: reset fade
        sx, sy = target_box.left() - 6, target_box.top() - 4
        ex, ey = target_box.right() + 6, target_box.bottom() + 4
        t = self._t

        pressing = False
        show_box = False
        done_badge = False

        if t < 0.16:
            k = t / 0.16
            cx = (sx - 26) + 26 * k
            cy = (sy - 14) + 14 * k
        elif t < 0.28:
            cx, cy = sx, sy
            pressing = True
        elif t < 0.72:
            raw_k = (t - 0.28) / 0.44
            k = 1.0 - (1.0 - raw_k) ** 3  # OutCubic
            cx = sx + (ex - sx) * k
            cy = sy + (ey - sy) * k
            pressing = True
            show_box = True
        elif t < 0.92:
            cx, cy = ex, ey
            show_box = True
            done_badge = True
        else:
            cx, cy = ex + 8, ey + 6
            show_box = True

        # Draw selection rectangle while dragging / done
        if show_box:
            sel_rect = QRectF(QPointF(sx, sy), QPointF(cx, cy)).normalized()
            p.setPen(QPen(QColor("#E11D48"), 1.8, Qt.PenStyle.DashLine if not done_badge else Qt.PenStyle.SolidLine))
            p.setBrush(QColor(225, 29, 72, 34))
            p.drawRoundedRect(sel_rect, 3, 3)

        # Click ripple ring when pressing down
        if pressing:
            ring_r = 9.0 if t < 0.28 else 6.0
            p.setPen(QPen(QColor(225, 29, 72, 180), 2.0))
            p.setBrush(QColor(225, 29, 72, 55))
            p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        # Success checkmark pill when selection finishes
        if done_badge:
            badge_c = QPointF(ex + 2, sy - 2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#10B981"))
            p.drawEllipse(badge_c, 9.5, 9.5)
            p.setPen(QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(badge_c.x() - 4, badge_c.y()), QPointF(badge_c.x() - 1, badge_c.y() + 3))
            p.drawLine(QPointF(badge_c.x() - 1, badge_c.y() + 3), QPointF(badge_c.x() + 4.5, badge_c.y() - 3))

        # Draw crisp vector mouse pointer at (cx, cy)
        cursor_path = QPainterPath()
        cursor_path.moveTo(cx, cy)
        cursor_path.lineTo(cx, cy + 17)
        cursor_path.lineTo(cx + 4.5, cy + 13)
        cursor_path.lineTo(cx + 8, cy + 19.5)
        cursor_path.lineTo(cx + 10.5, cy + 18.2)
        cursor_path.lineTo(cx + 7.2, cy + 11.8)
        cursor_path.lineTo(cx + 12.5, cy + 11.8)
        cursor_path.closeSubpath()

        p.setPen(QPen(QColor("#FFFFFF"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor("#0F172A"))
        p.drawPath(cursor_path)


class DragSelectionHintDialog(QDialog):
    """חלון הסבר קומפקטי המוצג כאשר המשתמש לוחץ בלי לגרור בזמן סימון אזור."""
    def __init__(self, lang: str = "he", theme: str = "dark", parent=None):
        super().__init__(parent)
        self.lang = lang
        self.theme = theme
        is_en = (lang == "en")
        pal = get_palette(theme)

        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft)
        self.setWindowTitle("How to Select an Area" if is_en else "איך מסמנים אזור?")
        self.setModal(True)
        self.setFixedWidth(382)

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {pal['surface']};
                border: 1px solid {pal['border_strong']};
            }}
            QLabel#hintTitle {{
                color: {pal['text']};
                font-size: 15px;
                font-weight: 700;
                background: transparent;
                border: none;
            }}
            QLabel#hintDesc {{
                color: {pal['text_sec']};
                font-size: 12.5px;
                font-weight: 400;
                background: transparent;
                border: none;
            }}
            QCheckBox {{
                color: {pal['text_muted']};
                font-size: 12px;
                spacing: 6px;
            }}
            QPushButton#okBtn {{
                background-color: {pal['accent']};
                color: #FFFFFF;
                border: 1px solid {pal['accent']};
                border-radius: 8px;
                padding: 8px 22px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#okBtn:hover {{
                background-color: {pal['accent_hover']};
                border: 1px solid {pal['accent_hover']};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)

        title = QLabel("Click and Drag to Select" if is_en else "יש ללחוץ ולגרור כדי לסמן")
        title.setObjectName("hintTitle")
        layout.addWidget(title)

        desc = QLabel(
            "Hold down the left mouse button and drag a box around the number or text you want to edit."
            if is_en else
            "לחץ והחזק את הכפתור השמאלי בעכבר וגרור מסביב למספר או לטקסט שברצונך לשנות."
        )
        desc.setObjectName("hintDesc")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        self.demo = DragDemoWidget(theme=theme, parent=self)
        layout.addWidget(self.demo, 0, Qt.AlignmentFlag.AlignCenter)

        footer = QHBoxLayout()
        self.chk_dont_show = QCheckBox("Don't show again" if is_en else "אל תציג שוב")
        footer.addWidget(self.chk_dont_show)
        footer.addStretch()

        btn_ok = QPushButton("Got it" if is_en else "הבנתי")
        btn_ok.setObjectName("okBtn")
        btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        footer.addWidget(btn_ok)
        layout.addLayout(footer)
        install_dialog_open_animation(self)

    def closeEvent(self, event):
        self.demo.stop()
        super().closeEvent(event)

    def accept(self):
        self.demo.stop()
        super().accept()

    def reject(self):
        self.demo.stop()
        super().reject()


class CanvasGraphicsView(QGraphicsView):
    zoom_changed = pyqtSignal(float)
    region_selected = pyqtSignal(QRectF)
    text_offset_dragged = pyqtSignal(float, float)
    open_document_requested = pyqtSignal()
    file_dropped = pyqtSignal(str)
    click_without_drag_detected = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lang = "he"
        self.theme = "dark"
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setBackgroundBrush(QBrush(QColor(get_palette("dark")["canvas_bg"])))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setAcceptDrops(True)

        self.base_pixmap_item = QGraphicsPixmapItem()
        self.scene.addItem(self.base_pixmap_item)

        self.active_rect_item = QGraphicsRectItem()
        pen = QPen(QColor("#E11D48"), 1.6, Qt.PenStyle.SolidLine)
        pen.setCosmetic(True)
        self.active_rect_item.setPen(pen)
        self.active_rect_item.setBrush(QBrush(QColor(225, 29, 72, 24)))
        self.active_rect_item.setVisible(False)
        self.scene.addItem(self.active_rect_item)

        self.active_poly_item = QGraphicsPolygonItem()
        self.active_poly_item.setPen(pen)
        self.active_poly_item.setBrush(QBrush(QColor(225, 29, 72, 24)))
        self.active_poly_item.setVisible(False)
        self.scene.addItem(self.active_poly_item)

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.current_qimage = None
        self.zoom_factor = 1.0
        self._target_zoom = 1.0
        self._last_vp_geo = QRect()
        self._current_cursor_shape = Qt.CursorShape.ArrowCursor

        # Smooth hardware-friendly zoom animation (~160ms OutCubic)
        self._zoom_anim = QPropertyAnimation(self, b"animated_zoom")
        self._zoom_anim.setDuration(160)
        self._zoom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_anchor_view = QPointF()
        self._zoom_anchor_scene = QPointF()
        self._has_zoom_anchor = False

        self.is_panning = False
        self.space_pressed = False
        self.pan_start_pos = QPointF()
        self.is_drawing = False
        self.is_dragging_offset = False
        self.drag_offset_start = QPointF()
        self.current_offset = QPointF(0.0, 0.0)

        self.selection_mode = "rect"
        self.lasso_points: list[QPointF] = []
        self.poly_points: list[QPointF] = []
        self.temp_polygon_item: QGraphicsPolygonItem | None = None
        self.active_selection_polygon: QPolygonF | None = None

        self.drag_start_scene = QPointF()
        self.active_selection_rect = QRectF()
        self.temp_shape_item: QGraphicsRectItem | None = None

        # Fixed opaque overlays parented to `self` so QGraphicsView scrolling never drifts them
        self.empty_overlay = EmptyStateOverlay(self)
        self.empty_overlay.open_clicked.connect(self.open_document_requested.emit)
        self.empty_overlay.show()

        self.zoom_dock = CanvasZoomDock(self)
        self.zoom_dock.zoom_in_clicked.connect(self.zoom_in)
        self.zoom_dock.zoom_out_clicked.connect(self.zoom_out)
        self.zoom_dock.fit_clicked.connect(self.fit_to_screen)
        self.zoom_dock.fit_width_clicked.connect(self.fit_to_width)
        self.zoom_dock.zoom_100_clicked.connect(self.zoom_to_100)
        self.zoom_changed.connect(self.zoom_dock.set_zoom_percent)

        self.floating_bar = FloatingGenFillBar(self)
        self.floating_bar.stage_changed.connect(self.reposition_floating_bar)
        self.floating_bar.nudge_requested.connect(self._on_nudge_requested)

        self.horizontalScrollBar().valueChanged.connect(self.reposition_floating_bar)
        self.verticalScrollBar().valueChanged.connect(self.reposition_floating_bar)
        self.horizontalScrollBar().rangeChanged.connect(self._on_scrollbar_range_changed)
        self.verticalScrollBar().rangeChanged.connect(self._on_scrollbar_range_changed)

        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._set_cursor_if_needed(Qt.CursorShape.ArrowCursor)

    def _set_cursor_if_needed(self, shape: Qt.CursorShape):
        if self._current_cursor_shape != shape:
            self._current_cursor_shape = shape
            self.setCursor(shape)

    def _on_nudge_requested(self, dx: float, dy: float):
        if self.active_selection_rect.isEmpty():
            return
        self.current_offset += QPointF(dx, dy)
        self.text_offset_dragged.emit(dx, dy)

    def _on_scrollbar_range_changed(self, _min: int, _max: int):
        # Reposition overlays ONLY if the viewport rectangle actually changed (e.g., a scrollbar appeared/disappeared)
        vp_geo = self.viewport().geometry()
        if vp_geo != self._last_vp_geo:
            self._reposition_overlays(force=False)

    def _get_animated_zoom(self) -> float:
        return self.zoom_factor

    def _set_animated_zoom(self, value: float):
        value = max(0.08, min(32.0, float(value)))
        if self.zoom_factor <= 0:
            self.zoom_factor = 1.0
        ratio = value / self.zoom_factor
        if abs(ratio - 1.0) < 1e-6:
            return

        if self._has_zoom_anchor:
            old_anchor = self.transformationAnchor()
            self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
            self.scale(ratio, ratio)
            self.zoom_factor = value
            new_view_pt = QPointF(self.mapFromScene(self._zoom_anchor_scene))
            delta = new_view_pt - self._zoom_anchor_view
            self.horizontalScrollBar().setValue(int(round(self.horizontalScrollBar().value() + delta.x())))
            self.verticalScrollBar().setValue(int(round(self.verticalScrollBar().value() + delta.y())))
            self.setTransformationAnchor(old_anchor)
        else:
            self.scale(ratio, ratio)
            self.zoom_factor = value

        self.reposition_floating_bar()
        self.zoom_changed.emit(self.zoom_factor)

    animated_zoom = pyqtProperty(float, fget=_get_animated_zoom, fset=_set_animated_zoom)

    def _animate_zoom_to(self, target_zoom: float, anchor_view_pt: QPointF | None = None):
        target_zoom = max(0.08, min(32.0, float(target_zoom)))
        self._target_zoom = target_zoom

        if anchor_view_pt is None:
            vp = self.viewport()
            anchor_view_pt = QPointF(vp.width() / 2.0, vp.height() / 2.0)

        self._zoom_anchor_view = anchor_view_pt
        self._zoom_anchor_scene = self.mapToScene(anchor_view_pt.toPoint())
        self._has_zoom_anchor = True

        self._zoom_anim.stop()
        self._zoom_anim.setStartValue(self.zoom_factor)
        self._zoom_anim.setEndValue(target_zoom)
        self._zoom_anim.start()

    def set_theme(self, theme: str):
        self.theme = theme
        pal = get_palette(theme)
        self.setBackgroundBrush(QBrush(QColor(pal["canvas_bg"])))
        self.empty_overlay.set_theme(theme)
        self.zoom_dock.set_theme(theme)
        self.floating_bar.set_theme(theme)
        self.viewport().update()

    def set_language(self, lang: str):
        self.lang = lang
        self.empty_overlay.set_language(lang)
        self.zoom_dock.set_language(lang)
        self.floating_bar.set_language(lang)
        self._reposition_overlays(force=True)
        self.reposition_floating_bar()
        self.viewport().update()

    def _zoom_dock_target_pos(self, vp_geo: QRect) -> QPoint:
        zw = self.zoom_dock.width()
        zh = self.zoom_dock.height()
        margin = 18
        if self.lang == "en":
            zx = vp_geo.right() - zw - margin
        else:
            zx = vp_geo.left() + margin
        zy = vp_geo.bottom() - zh - margin
        return QPoint(max(vp_geo.left() + 8, zx), max(vp_geo.top() + 8, zy))

    def _reposition_overlays(self, force: bool = False):
        vp_geo = self.viewport().geometry()
        if not force and vp_geo == self._last_vp_geo:
            return
        self._last_vp_geo = QRect(vp_geo)

        if self.empty_overlay.isVisible():
            ew = self.empty_overlay.width()
            eh = self.empty_overlay.height()
            ex = vp_geo.left() + max(12, (vp_geo.width() - ew) // 2)
            ey = vp_geo.top() + max(12, (vp_geo.height() - eh) // 2)
            target_e = QPoint(ex, ey)
            if self.empty_overlay.pos() != target_e:
                self.empty_overlay.move(target_e)

        if self.zoom_dock.isVisible():
            target_z = self._zoom_dock_target_pos(vp_geo)
            if self.zoom_dock.pos() != target_z:
                self.zoom_dock.move(target_z)

    def set_image(self, qimage: QImage, preserve_viewport: bool = False):
        self._zoom_anim.stop()
        self.current_qimage = qimage
        pix = QPixmap.fromImage(qimage)
        self.base_pixmap_item.setPixmap(pix)
        self.clear_selection_box()
        self.scene.setSceneRect(QRectF(pix.rect()))

        has_doc = (qimage is not None and not qimage.isNull())
        self.empty_overlay.setVisible(not has_doc)
        self.zoom_dock.setVisible(has_doc)
        if has_doc:
            self.zoom_dock.raise_()
        else:
            self.empty_overlay.raise_()

        self._set_cursor_if_needed(Qt.CursorShape.CrossCursor if has_doc else Qt.CursorShape.ArrowCursor)

        if has_doc and not preserve_viewport:
            self.fit_to_screen(animate=False)

        self._reposition_overlays(force=True)
        self.viewport().update()

    def update_preview_image(self, qimage: QImage):
        self.current_qimage = qimage
        self.base_pixmap_item.setPixmap(QPixmap.fromImage(qimage))

    def get_current_image(self) -> QImage:
        return self.current_qimage

    def set_selection_mode(self, mode: str):
        self.selection_mode = mode
        self._cancel_polygon()

    def _cancel_polygon(self):
        if self.temp_polygon_item is not None:
            self.scene.removeItem(self.temp_polygon_item)
            self.temp_polygon_item = None
        self.poly_points = []
        self.lasso_points = []

    def _compute_floating_bar_pos(self) -> QPoint:
        vp_geo = self.viewport().geometry()
        poly = self.mapFromScene(self.active_selection_rect)
        brect = poly.boundingRect()
        bw = self.floating_bar.width()
        bh = self.floating_bar.height()

        x = vp_geo.left() + brect.center().x() - (bw // 2)
        y = vp_geo.top() + brect.bottom() + 14

        min_x = vp_geo.left() + 12
        max_x = max(min_x, vp_geo.right() - bw - 12)
        x = max(min_x, min(max_x, x))

        if y + bh + 12 > vp_geo.bottom():
            y = max(vp_geo.top() + 12, vp_geo.top() + brect.top() - bh - 14)

        return QPoint(int(x), int(y))

    def set_selection_box(
        self,
        rect: QRectF,
        show_dashed_frame: bool = True,
        polygon: QPolygonF | None = None
    ):
        self.active_selection_rect = rect.normalized()
        self.active_selection_polygon = polygon
        self.current_offset = QPointF(0.0, 0.0)
        self.active_rect_item.setRect(self.active_selection_rect)

        if polygon is not None and not polygon.isEmpty():
            self.active_poly_item.setPolygon(polygon)
            self.active_poly_item.setVisible(show_dashed_frame)
            self.active_rect_item.setVisible(False)
        else:
            self.active_poly_item.setVisible(False)
            self.active_rect_item.setVisible(show_dashed_frame and not self.active_selection_rect.isEmpty())

        if not self.active_selection_rect.isEmpty():
            self.floating_bar.user_dragged = False
            self.floating_bar.set_stage("input")
            self.floating_bar.animate_show_at(self._compute_floating_bar_pos())
        else:
            self.floating_bar.hide()

    def set_stamp_box(self, rect: QRectF):
        """Activates interactive Stamp/Signature placement mode on the canvas."""
        self.active_selection_rect = rect.normalized()
        self.active_selection_polygon = None
        self.current_offset = QPointF(0.0, 0.0)
        self.active_rect_item.setVisible(False)
        self.active_poly_item.setVisible(False)
        self.floating_bar.user_dragged = False
        self.floating_bar.set_stage("stamp")
        self.floating_bar.animate_show_at(self._compute_floating_bar_pos())

    def _extract_supported_drop_path(self, mime_data) -> str | None:
        return extract_supported_drop_path(mime_data)

    def dragEnterEvent(self, event):
        if self._extract_supported_drop_path(event.mimeData()):
            event.acceptProposedAction()
            if self.empty_overlay.isVisible():
                self.empty_overlay.set_drag_active(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._extract_supported_drop_path(event.mimeData()):
            event.acceptProposedAction()
            if self.empty_overlay.isVisible():
                self.empty_overlay.set_drag_active(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.empty_overlay.set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.empty_overlay.set_drag_active(False)
        path = self._extract_supported_drop_path(event.mimeData())
        if path:
            event.acceptProposedAction()
            self.file_dropped.emit(path)
        else:
            event.ignore()

    def _effective_drag_rect(self) -> QRectF:
        if self.active_selection_rect.isEmpty():
            return QRectF()
        return self.active_selection_rect.translated(
            self.current_offset.x(), self.current_offset.y()
        ).adjusted(-20, -20, 20, 20)

    def hide_dashed_frame_only(self):
        self.active_rect_item.setVisible(False)
        self.active_poly_item.setVisible(False)

    def clear_selection_box(self):
        self.active_selection_rect = QRectF()
        self.active_selection_polygon = None
        self.current_offset = QPointF(0.0, 0.0)
        self.active_rect_item.setVisible(False)
        self.active_poly_item.setVisible(False)
        self.floating_bar.user_dragged = False
        self.floating_bar.hide()
        self._cancel_polygon()
        self._set_cursor_if_needed(Qt.CursorShape.CrossCursor if self.current_qimage is not None else Qt.CursorShape.ArrowCursor)

    def reposition_floating_bar(self):
        if self.active_selection_rect.isEmpty() or not self.floating_bar.isVisible():
            return
        if self.floating_bar.user_dragged:
            vp = self.viewport().geometry()
            cur = self.floating_bar.pos()
            min_x = vp.left() + 8
            max_x = max(min_x, vp.right() - self.floating_bar.width() - 8)
            min_y = vp.top() + 8
            max_y = max(min_y, vp.bottom() - self.floating_bar.height() - 8)
            clamped = QPoint(
                max(min_x, min(max_x, cur.x())),
                max(min_y, min(max_y, cur.y())),
            )
            if cur != clamped:
                self.floating_bar.move(clamped)
            return
        target = self._compute_floating_bar_pos()
        if self.floating_bar.pos() != target:
            self.floating_bar.move(target)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_overlays(force=True)
        self.reposition_floating_bar()

    def showEvent(self, event):
        super().showEvent(event)
        self._reposition_overlays(force=True)

    def zoom_in(self):
        if self.current_qimage is None:
            return
        base = self._target_zoom if self._zoom_anim.state() == QPropertyAnimation.State.Running else self.zoom_factor
        self._animate_zoom_to(min(base * 1.25, 32.0))

    def zoom_out(self):
        if self.current_qimage is None:
            return
        base = self._target_zoom if self._zoom_anim.state() == QPropertyAnimation.State.Running else self.zoom_factor
        self._animate_zoom_to(max(base * 0.80, 0.08))

    def wheelEvent(self, event: QWheelEvent):
        if self.current_qimage is None:
            return
        factor = 1.18 if event.angleDelta().y() > 0 else 0.85
        base = self._target_zoom if self._zoom_anim.state() == QPropertyAnimation.State.Running else self.zoom_factor
        target = max(0.08, min(32.0, base * factor))
        self._animate_zoom_to(target, anchor_view_pt=event.position())
        event.accept()

    def fit_to_screen(self, animate: bool = True):
        if not self.current_qimage:
            return
        self._zoom_anim.stop()
        if not animate:
            self.fitInView(self.base_pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            self.zoom_factor = self.transform().m11()
            self._target_zoom = self.zoom_factor
            self.reposition_floating_bar()
            self.zoom_changed.emit(self.zoom_factor)
            return

        vp = self.viewport()
        img_w = max(1, self.current_qimage.width())
        img_h = max(1, self.current_qimage.height())
        target = min((vp.width() - 24) / img_w, (vp.height() - 24) / img_h)
        target = max(0.08, min(32.0, target))
        self.centerOn(self.base_pixmap_item)
        self._animate_zoom_to(target)

    def fit_to_width(self, animate: bool = True):
        if not self.current_qimage:
            return
        self._zoom_anim.stop()
        vp = self.viewport()
        img_w = max(1, self.current_qimage.width())
        target = max(0.08, min(32.0, (vp.width() - 32) / img_w))
        if not animate:
            self._has_zoom_anchor = False
            self._set_animated_zoom(target)
            return
        self._animate_zoom_to(target)

    def zoom_to_100(self, animate: bool = True):
        if not self.current_qimage:
            return
        self._zoom_anim.stop()
        if not animate:
            self._has_zoom_anchor = False
            self._set_animated_zoom(1.0)
            return
        self._animate_zoom_to(1.0)

    def _finalize_polygon_selection(self):
        if not self.current_qimage or len(self.poly_points) < 3:
            self._cancel_polygon()
            return
        poly = QPolygonF(self.poly_points)
        bounding_box = poly.boundingRect()
        self._cancel_polygon()

        img_rect = QRectF(0, 0, self.current_qimage.width(), self.current_qimage.height())
        bounding_box = bounding_box.intersected(img_rect)
        if bounding_box.width() >= 4 and bounding_box.height() >= 4:
            self.set_selection_box(bounding_box, show_dashed_frame=True, polygon=poly)
            self.region_selected.emit(bounding_box)

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat() and self.current_qimage is not None:
            self.space_pressed = True
            self._set_cursor_if_needed(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return

        if self.poly_points:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self.poly_points) >= 3:
                self._finalize_polygon_selection()
                event.accept()
                return
            if event.key() == Qt.Key.Key_Escape:
                self._cancel_polygon()
                event.accept()
                return

        if not self.active_selection_rect.isEmpty():
            if event.key() == Qt.Key.Key_Escape:
                self.floating_bar.cancel_clicked.emit()
                event.accept()
                return

            if self.floating_bar.stage in ("edit", "stamp") and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.floating_bar.accept_clicked.emit()
                event.accept()
                return

            step = _nudge_step_for_modifiers(event.modifiers())
            if event.key() == Qt.Key.Key_Left:
                self.current_offset += QPointF(-step, 0.0)
                self.text_offset_dragged.emit(-step, 0.0)
                event.accept()
                return
            elif event.key() == Qt.Key.Key_Right:
                self.current_offset += QPointF(step, 0.0)
                self.text_offset_dragged.emit(step, 0.0)
                event.accept()
                return
            elif event.key() == Qt.Key.Key_Up:
                self.current_offset += QPointF(0.0, -step)
                self.text_offset_dragged.emit(0.0, -step)
                event.accept()
                return
            elif event.key() == Qt.Key.Key_Down:
                self.current_offset += QPointF(0.0, step)
                self.text_offset_dragged.emit(0.0, step)
                event.accept()
                return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.space_pressed = False
            self._set_cursor_if_needed(Qt.CursorShape.CrossCursor if self.current_qimage is not None else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent):
        if self.current_qimage is None:
            super().mousePressEvent(event)
            return

        if event.button() == Qt.MouseButton.MiddleButton or self.space_pressed:
            self.is_panning = True
            self.pan_start_pos = event.position()
            self._set_cursor_if_needed(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() == Qt.MouseButton.RightButton and self.selection_mode == "polygon" and self.poly_points:
            if len(self.poly_points) >= 3:
                self._finalize_polygon_selection()
            else:
                self._cancel_polygon()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.pos())

            if not self.poly_points and self.floating_bar.stage in ("edit", "stamp") and self._effective_drag_rect().contains(pos):
                self.is_dragging_offset = True
                self.drag_offset_start = pos
                self._set_cursor_if_needed(Qt.CursorShape.SizeAllCursor)
                event.accept()
                return

            if self.selection_mode == "polygon":
                if len(self.poly_points) >= 3:
                    first_view_pt = self.mapFromScene(self.poly_points[0])
                    cur_view_pt = event.pos()
                    if (first_view_pt - cur_view_pt).manhattanLength() <= 14:
                        self._finalize_polygon_selection()
                        event.accept()
                        return

                self.poly_points.append(pos)
                if self.temp_polygon_item is None:
                    self.temp_polygon_item = QGraphicsPolygonItem()
                    pen = QPen(QColor("#E11D48"), 1.6, Qt.PenStyle.SolidLine)
                    pen.setCosmetic(True)
                    self.temp_polygon_item.setPen(pen)
                    self.temp_polygon_item.setBrush(QBrush(QColor(225, 29, 72, 28)))
                    self.scene.addItem(self.temp_polygon_item)

                self.temp_polygon_item.setPolygon(QPolygonF(self.poly_points))
                event.accept()
                return

            if self.selection_mode == "lasso":
                self.is_drawing = True
                self.lasso_points = [pos]
                if self.temp_polygon_item is not None:
                    self.scene.removeItem(self.temp_polygon_item)
                self.temp_polygon_item = QGraphicsPolygonItem()
                pen = QPen(QColor("#E11D48"), 1.6, Qt.PenStyle.SolidLine)
                pen.setCosmetic(True)
                self.temp_polygon_item.setPen(pen)
                self.temp_polygon_item.setBrush(QBrush(QColor(225, 29, 72, 28)))
                self.temp_polygon_item.setPolygon(QPolygonF(self.lasso_points))
                self.scene.addItem(self.temp_polygon_item)
                event.accept()
                return

            self.drag_start_scene = pos
            self.is_drawing = True

            if self.temp_shape_item is not None:
                self.scene.removeItem(self.temp_shape_item)
            self.temp_shape_item = QGraphicsRectItem()
            pen = QPen(QColor("#E11D48"), 1.5, Qt.PenStyle.SolidLine)
            pen.setCosmetic(True)
            self.temp_shape_item.setPen(pen)
            self.temp_shape_item.setBrush(QBrush(QColor(225, 29, 72, 24)))
            self.temp_shape_item.setRect(QRectF(pos, pos))
            self.scene.addItem(self.temp_shape_item)

        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self.selection_mode == "polygon" and len(self.poly_points) >= 3:
            self._finalize_polygon_selection()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self.is_panning:
            delta = event.position() - self.pan_start_pos
            self.pan_start_pos = event.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - delta.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - delta.y()))
            event.accept()
            return

        if self.is_dragging_offset:
            pos = self.mapToScene(event.pos())
            delta = pos - self.drag_offset_start
            self.drag_offset_start = pos
            self.current_offset += delta
            self.text_offset_dragged.emit(delta.x(), delta.y())
            event.accept()
            return

        if self.selection_mode == "polygon" and self.poly_points and self.temp_polygon_item is not None:
            pos = self.mapToScene(event.pos())
            preview_pts = list(self.poly_points) + [pos]
            self.temp_polygon_item.setPolygon(QPolygonF(preview_pts))
            event.accept()
            return

        if self.is_drawing:
            pos = self.mapToScene(event.pos())
            if self.selection_mode == "lasso" and self.temp_polygon_item is not None:
                self.lasso_points.append(pos)
                self.temp_polygon_item.setPolygon(QPolygonF(self.lasso_points))
            elif self.temp_shape_item is not None:
                self.temp_shape_item.setRect(QRectF(self.drag_start_scene, pos).normalized())
        elif not self.space_pressed and self.current_qimage is not None:
            pos = self.mapToScene(event.pos())
            if self.floating_bar.stage in ("edit", "stamp") and self._effective_drag_rect().contains(pos):
                self._set_cursor_if_needed(Qt.CursorShape.SizeAllCursor)
            else:
                self._set_cursor_if_needed(Qt.CursorShape.CrossCursor)

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self.is_panning:
            self.is_panning = False
            self._set_cursor_if_needed(Qt.CursorShape.OpenHandCursor if self.space_pressed else Qt.CursorShape.CrossCursor)
            event.accept()
            return

        if self.is_dragging_offset:
            self.is_dragging_offset = False
            pos = self.mapToScene(event.pos())
            if self.floating_bar.stage in ("edit", "stamp") and self._effective_drag_rect().contains(pos):
                self._set_cursor_if_needed(Qt.CursorShape.SizeAllCursor)
            else:
                self._set_cursor_if_needed(Qt.CursorShape.CrossCursor)
            event.accept()
            return

        if self.is_drawing and self.current_qimage:
            self.is_drawing = False
            pos = self.mapToScene(event.pos())

            if self.selection_mode == "lasso":
                if len(self.lasso_points) >= 3 and self.temp_polygon_item is not None:
                    poly = QPolygonF(self.lasso_points)
                    rect = poly.boundingRect()
                    self._cancel_polygon()

                    img_rect = QRectF(0, 0, self.current_qimage.width(), self.current_qimage.height())
                    rect = rect.intersected(img_rect)
                    if rect.width() >= 6 and rect.height() >= 6:
                        self.set_selection_box(rect, show_dashed_frame=True, polygon=poly)
                        self.region_selected.emit(rect)
                    else:
                        self.click_without_drag_detected.emit()
                else:
                    self._cancel_polygon()
                    self.click_without_drag_detected.emit()
                event.accept()
                return

            if self.temp_shape_item is not None:
                rect = QRectF(self.drag_start_scene, pos).normalized()
                self.scene.removeItem(self.temp_shape_item)
                self.temp_shape_item = None

                # Click without dragging -> show helpful animated drag-selection hint
                if rect.width() < 6 and rect.height() < 6:
                    self.click_without_drag_detected.emit()
                    event.accept()
                    return

                img_rect = QRectF(0, 0, self.current_qimage.width(), self.current_qimage.height())
                rect = rect.intersected(img_rect)

                if rect.width() >= 4 and rect.height() >= 4:
                    self.set_selection_box(rect, show_dashed_frame=True, polygon=None)
                    self.region_selected.emit(rect)

        super().mouseReleaseEvent(event)
