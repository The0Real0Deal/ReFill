"""
ReFill - PDF & Image Workspace (Production-Grade Minimalist UI)
- עיצוב מוצר עילי מבוסס טיפוגרפיה נקייה, מרווחים נדיבים, ופלטה ניטרלית מאופקת (#0A0A0B / #111113) עם צבע דגש יחיד (#E11D48).
- כפתורי כלי בחירה מבוססי אייקונים וקטוריים נקיים (מלבן, לאסו חופשי, מצולע).
- תפריט הגדרות (Settings) עם תמיכה מלאה בהחלפת שפת ממשק (עברית / English) בזמן אמת.
- פסי גלילה (Scrollbars) מוגדלים ונוחים לאחיזה ולגרירה.
- כולל מנגנון עדכון גרסה אוטומטי ושקט ברקע (Auto-Updater) בכל הפעלה מול שרת ה-R2.
"""

import contextlib
import ctypes
import functools
import json
import os
import sys

from PyQt6.QtCore import (
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplashScreen,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from analytics import PostHogAnalytics
from hwid import warmup_hardware_id_async
from license_dialog import LicenseBackgroundValidateWorker, LicenseDeactivateWorker
from license_manager import LicenseCheckResult, LicenseManager
from proxy_client import (
    FREE_TRIAL_LIMIT,
    QuotaStatus,
    is_backend_configured,
    register_license_provider,
)
from theme import (
    get_palette,
    install_dialog_open_animation,
    main_window_qss,
    resolve_theme,
    settings_dialog_qss,
)
from trial_dialog import TrialEndedDialog
from ui_icons import get_icon
from updater import CURRENT_VERSION, AutoUpdateWorker, apply_update_and_restart

MAX_UNDO_HISTORY = 25
SUPPORT_EMAIL = "levi12619@gmail.com"


def resource_path(rel_path: str) -> str:
    """מחזיר נתיב למשאב בהרצה רגילה ובהרצת EXE."""
    base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    candidate = os.path.join(base_dir, rel_path)
    if os.path.exists(candidate):
        return candidate
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def _settings_file_path() -> str:
    app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(app_data, "ReFill")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "settings.json")


def load_user_settings() -> dict:
    try:
        path = _settings_file_path()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("language", "he")
                    data.setdefault("theme", "system")
                    return data
    except Exception:
        pass
    return {"language": "he", "theme": "system"}


def save_user_settings(settings: dict):
    try:
        path = _settings_file_path()
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        pass


def resolve_ui_font_family() -> str:
    """בוחר גופן סנס-סריף מודרני ונקי מתוך הגופנים המותקנים במערכת."""
    preferred = [
        "Inter",
        "Plus Jakarta Sans",
        "Geist",
        "Segoe UI Variable Display",
        "Segoe UI",
    ]
    available = set(QFontDatabase.families())
    for fam in preferred:
        if fam in available:
            return fam
    return "Segoe UI"


@functools.lru_cache(maxsize=8)
def load_themed_logo_pixmap(theme: str, target_height: int = 36) -> QPixmap:
    """Loads the header logo and adapts white typography to dark slate in Light Mode while keeping the red mark intact."""
    header_logo_path = resource_path(os.path.join("assets", "logo_header_transparent.png"))
    if not os.path.exists(header_logo_path):
        header_logo_path = resource_path(os.path.join("assets", "logo_header.png"))
    if not os.path.exists(header_logo_path):
        return QPixmap()

    dpr = 2
    if theme != "light":
        pix = QPixmap(header_logo_path).scaledToHeight(
            target_height * dpr, Qt.TransformationMode.SmoothTransformation
        )
        pix.setDevicePixelRatio(float(dpr))
        return pix

    try:
        import numpy as np
        from PIL import Image

        with Image.open(header_logo_path) as raw_im:
            im = raw_im.convert("RGBA")
            im_w, im_h = im.width, im.height
            arr = np.array(im, dtype=np.float32)
        r, g, b, a = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
        sat = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
        lum = 0.299 * r + 0.587 * g + 0.114 * b

        # Smooth blend weight for neutral/white text pixels -> crisp dark slate (#0F172A)
        # Keeps colored crimson/rose emblem pixels untouched
        w_sat = np.clip((48.0 - sat) / 24.0, 0.0, 1.0)
        w_lum = np.clip((lum - 85.0) / 80.0, 0.0, 1.0)
        w = (w_sat * w_lum) * (a > 0)

        target_r, target_g, target_b = 15.0, 23.0, 42.0
        arr[:, :, 0] = r * (1.0 - w) + target_r * w
        arr[:, :, 1] = g * (1.0 - w) + target_g * w
        arr[:, :, 2] = b * (1.0 - w) + target_b * w

        out_bytes = np.ascontiguousarray(np.clip(arr, 0, 255).astype(np.uint8)).tobytes()
        qimg = QImage(out_bytes, im_w, im_h, im_w * 4, QImage.Format.Format_RGBA8888).copy()
        pix = QPixmap.fromImage(qimg).scaledToHeight(
            target_height * dpr, Qt.TransformationMode.SmoothTransformation
        )
        pix.setDevicePixelRatio(float(dpr))
        return pix
    except Exception:
        pix = QPixmap(header_logo_path).scaledToHeight(
            target_height * dpr, Qt.TransformationMode.SmoothTransformation
        )
        pix.setDevicePixelRatio(float(dpr))
        return pix


class ReFillSplashScreen(QSplashScreen):
    """מסך פתיחה (Splash Screen) יוקרתי, נקי ומינימליסטי עם יישור טקסט מדויק ללא חפיפות."""
    def __init__(self, lang: str = "he"):
        pix = QPixmap(560, 330)
        pix.fill(QColor("#09090B"))

        super().__init__(pix, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setFixedSize(560, 330)
        self.lang = lang
        self._progress = 12
        self._status_text = "Initializing workspace..." if lang == "en" else "מאתחל סביבת עבודה..."

    def set_progress(self, value: int, text: str):
        self._progress = max(0, min(100, value))
        self._status_text = text
        self.repaint()
        QApplication.processEvents()
        QThread.msleep(55)

    def drawContents(self, painter: QPainter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w = self.width()
        h = self.height()

        # רקע כהה מינימליסטי עם הדרגתיות עדינה ומסגרת דקה
        bg_grad = QLinearGradient(0, 0, 0, h)
        bg_grad.setColorAt(0.0, QColor("#101014"))
        bg_grad.setColorAt(1.0, QColor("#09090B"))
        painter.fillRect(0, 0, w, h, QBrush(bg_grad))

        pen_border = QPen(QColor("#242429"), 1.0)
        painter.setPen(pen_border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(1, 1, w - 2, h - 2, 12, 12)

        # פס אור עליון דקיק
        painter.setPen(Qt.PenStyle.NoPen)
        top_grad = QLinearGradient(w * 0.2, 0, w * 0.8, 0)
        top_grad.setColorAt(0.0, QColor(225, 29, 72, 0))
        top_grad.setColorAt(0.5, QColor(225, 29, 72, 170))
        top_grad.setColorAt(1.0, QColor(225, 29, 72, 0))
        painter.setBrush(QBrush(top_grad))
        painter.drawRect(int(w * 0.2), 1, int(w * 0.6), 2)

        # לוגו עליון במרכז
        logo_path = resource_path(os.path.join("assets", "logo_header_transparent.png"))
        if not os.path.exists(logo_path):
            logo_path = resource_path(os.path.join("assets", "logo_header.png"))

        top_y = 40
        if os.path.exists(logo_path):
            logo_pix = QPixmap(logo_path).scaledToHeight(44, Qt.TransformationMode.SmoothTransformation)
            lx = (w - logo_pix.width()) // 2
            painter.drawPixmap(lx, top_y, logo_pix)
            top_y += 54
        else:
            painter.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
            painter.setPen(QColor("#FAFAFA"))
            painter.drawText(QRectF(0, top_y, w, 34), Qt.AlignmentFlag.AlignCenter, "ReFill")
            top_y += 42

        # כותרת משנה נקייה בשורה נפרדת לגמרי (ללא ערבוב עברית/אנגלית באותה שורה)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        painter.setPen(QColor("#71717A"))
        painter.drawText(
            QRectF(0, top_y, w, 20),
            Qt.AlignmentFlag.AlignCenter,
            f"v{CURRENT_VERSION}  ·  PDF & Image Workspace"
        )

        # שלד טעינה מינימליסטי (Skeleton Loader) במרכז
        skel_w = 320
        skel_x = (w - skel_w) // 2
        skel_y = top_y + 30
        skel_h = 74

        painter.setPen(QPen(QColor("#1E1E24"), 1.0))
        painter.setBrush(QColor("#121216"))
        painter.drawRoundedRect(skel_x, skel_y, skel_w, skel_h, 8, 8)

        active_alpha = 50 + int((self._progress / 100.0) * 60)
        bar_col = QColor(225, 29, 72, active_alpha)
        neutral_col = QColor("#1E1E24")
        neutral_bright = QColor("#2A2A32")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(neutral_bright if self._progress >= 35 else neutral_col)
        painter.drawRoundedRect(skel_x + 14, skel_y + 13, 44, 48, 5, 5)

        painter.setBrush(neutral_bright if self._progress >= 35 else neutral_col)
        painter.drawRoundedRect(skel_x + 72, skel_y + 15, 160, 8, 4, 4)

        painter.setBrush(bar_col if self._progress >= 60 else neutral_col)
        painter.drawRoundedRect(skel_x + 72, skel_y + 33, 210, 8, 4, 4)

        painter.setBrush(neutral_bright if self._progress >= 85 else neutral_col)
        painter.drawRoundedRect(skel_x + 72, skel_y + 51, 120, 8, 4, 4)

        # פס התקדמות מעודן
        bar_w = 320
        bar_x = (w - bar_w) // 2
        bar_y = h - 76
        bar_h = 4

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1C1C22"))
        painter.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 2, 2)

        fill_w = int(bar_w * (self._progress / 100.0))
        if fill_w > 0:
            prog_grad = QLinearGradient(bar_x, 0, bar_x + fill_w, 0)
            prog_grad.setColorAt(0.0, QColor("#E11D48"))
            prog_grad.setColorAt(1.0, QColor("#FB7185"))
            painter.setBrush(QBrush(prog_grad))
            painter.drawRoundedRect(bar_x, bar_y, fill_w, bar_h, 2, 2)

        # שורה 1 מתחת לפס: טקסט סטטוס ממורכז ברוחב מלא (ללא חפיפה עם אחוזים)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Normal))
        painter.setPen(QColor("#A1A1AA"))
        painter.drawText(
            QRectF(20, bar_y + 12, w - 40, 20),
            Qt.AlignmentFlag.AlignCenter,
            self._status_text
        )

        # שורה 2 מתחת לפס: אחוז התקדמות ממורכז ונקי
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        painter.setPen(QColor("#E11D48"))
        painter.drawText(
            QRectF(20, bar_y + 32, w - 40, 18),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._progress}%"
        )


class DocumentSaveWorker(QThread):
    """מריץ את שמירת המסמך/תמונה ברקע כדי שמסך הטעינה יישאר חלק וללא קפיאת ממשק."""
    progress = pyqtSignal(int, str)
    finished_save = pyqtSignal(bool)

    def __init__(self, pdf_manager, output_path: str, current_page_idx: int = 0, lang: str = "he", parent=None):
        super().__init__(parent)
        self._pdf_manager = pdf_manager
        self._output_path = output_path
        self._current_page_idx = current_page_idx
        self._lang = lang

    def run(self):
        ok = self._pdf_manager.save_document(
            self._output_path,
            current_page_idx=self._current_page_idx,
            progress_callback=lambda pct, msg: self.progress.emit(pct, msg),
            lang=self._lang,
        )
        self.finished_save.emit(bool(ok))


class SaveSpinnerWidget(QWidget):
    """אנימציית טעינה מעגלית חלקה ההופכת לסימן וי ירוק בסיום השמירה."""

    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self._angle = 0
        self._completed = False
        self.setFixedSize(44, 44)
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        self._angle = (self._angle + 10) % 360
        self.update()

    def set_completed(self):
        self._completed = True
        self._timer.stop()
        self.update()

    def stop(self):
        self._timer.stop()

    def paintEvent(self, event):
        pal = get_palette(self.theme)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(5, 5, self.width() - 10, self.height() - 10)

        if self._completed:
            p.setPen(QPen(QColor("#10B981"), 3.0))
            p.setBrush(QColor(16, 185, 129, 28))
            p.drawEllipse(rect)

            check_pen = QPen(QColor("#10B981"), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(check_pen)
            path = QPainterPath()
            path.moveTo(14.0, 22.5)
            path.lineTo(19.5, 28.0)
            path.lineTo(30.5, 16.5)
            p.drawPath(path)
            return

        track_pen = QPen(QColor(pal["border_strong"]), 3.2)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        arc_pen = QPen(QColor(pal["accent"]), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.drawArc(rect, int(-self._angle * 16), int(-105 * 16))


class SaveProgressDialog(QDialog):
    """מסך טעינה יוקרתי המוצג בעת שמירת קובץ PDF או תמונה עם התקדמות בזמן אמת."""

    def __init__(
        self,
        pdf_manager,
        output_path: str,
        current_page_idx: int = 0,
        lang: str = "he",
        theme: str = "dark",
        parent=None,
    ):
        super().__init__(parent)
        self.lang = lang
        self.theme = theme
        self.save_succeeded = False
        self._allow_close = False
        is_en = (lang == "en")
        pal = get_palette(theme)

        self.setModal(True)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        self.setFixedSize(410, 226)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = QFrame()
        card.setObjectName("saveCard")
        card.setStyleSheet(f"""
            QFrame#saveCard {{
                background-color: {pal['surface']};
                border: 1px solid {pal['border_strong']};
                border-radius: 14px;
            }}
            QLabel#saveTitle {{
                color: {pal['text']};
                font-size: 16px;
                font-weight: 800;
                background: transparent;
                border: none;
            }}
            QLabel#saveFile {{
                color: {pal['text_muted']};
                background-color: {pal['surface_elev']};
                border: 1px solid {pal['border']};
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 600;
            }}
            QLabel#saveStatus {{
                color: {pal['text_sec']};
                font-size: 12px;
                font-weight: 500;
                background: transparent;
                border: none;
            }}
            QLabel#savePct {{
                color: {pal['accent']};
                font-size: 12px;
                font-weight: 800;
                background: transparent;
                border: none;
            }}
            QProgressBar#saveBar {{
                background-color: {pal['surface_elev']};
                border: 1px solid {pal['border']};
                border-radius: 4px;
                min-height: 8px;
                max-height: 8px;
            }}
            QProgressBar#saveBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #E11D48, stop:1 #FB7185);
                border-radius: 3px;
            }}
        """)
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(10)

        # Spinner + Title centered
        self.spinner = SaveSpinnerWidget(theme=theme, parent=card)
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignCenter)

        self.lbl_title = QLabel("Saving Document..." if is_en else "שומר קובץ...")
        self.lbl_title.setObjectName("saveTitle")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_title)

        file_name = os.path.basename(output_path)
        if len(file_name) > 42:
            file_name = file_name[:22] + "…" + file_name[-16:]
        self.lbl_file = QLabel(file_name)
        self.lbl_file.setObjectName("saveFile")
        self.lbl_file.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_file, 0, Qt.AlignmentFlag.AlignCenter)

        layout.addSpacing(4)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("saveBar")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(5)
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.lbl_status = QLabel(
            "Preparing document..." if is_en else "מכין את המסמך לשמירה..."
        )
        self.lbl_status.setObjectName("saveStatus")
        self.lbl_pct = QLabel("5%")
        self.lbl_pct.setObjectName("savePct")
        meta_row.addWidget(self.lbl_status, 1)
        meta_row.addWidget(self.lbl_pct)
        layout.addLayout(meta_row)

        self._worker = DocumentSaveWorker(
            pdf_manager=pdf_manager,
            output_path=output_path,
            current_page_idx=current_page_idx,
            lang=lang,
            parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_save.connect(self._on_finished)
        install_dialog_open_animation(self)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._worker.isRunning() and not self._allow_close:
            self._worker.start()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and not self._allow_close:
            event.ignore()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if not self._allow_close:
            event.ignore()
            return
        self.spinner.stop()
        super().closeEvent(event)

    @pyqtSlot(int, str)
    def _on_progress(self, pct: int, message: str):
        val = max(0, min(100, int(pct)))
        self.progress_bar.setValue(val)
        self.lbl_pct.setText(f"{val}%")
        if message:
            self.lbl_status.setText(message)

    @pyqtSlot(bool)
    def _on_finished(self, ok: bool):
        self.save_succeeded = bool(ok)
        if ok:
            is_en = (self.lang == "en")
            self.progress_bar.setValue(100)
            self.lbl_pct.setText("100%")
            self.lbl_status.setText(
                "Saved successfully!" if is_en else "הקובץ נשמר בהצלחה!"
            )
            self.spinner.set_completed()
            QTimer.singleShot(280, self._finish_and_close)
        else:
            self._finish_and_close()

    def _finish_and_close(self):
        if self._worker.isRunning():
            self._worker.wait()
        self._allow_close = True
        self.spinner.stop()
        self.accept()


class UpdateReadyDialog(QDialog):
    """חלון ידידותי המציע למשתמש לעדכן כעת או להמשיך לעבוד ולהתקין בסגירה."""

    def __init__(self, version: str, lang: str = "he", theme: str = "dark", parent=None):
        super().__init__(parent)
        is_en = (lang == "en")
        pal = get_palette(theme)
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        self.setWindowTitle(f"ReFill Update (v{version})" if is_en else f"עדכון חדש ל-ReFill (v{version})")
        self.setModal(True)
        self.setFixedWidth(430)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {pal['surface']};
                color: {pal['text']};
                font-family: 'Segoe UI', sans-serif;
            }}
            QLabel {{
                color: {pal['text_sec']};
                background: transparent;
                border: none;
            }}
            QPushButton#updateNowBtn {{
                background-color: {pal['accent']};
                color: #ffffff;
                border: 1px solid {pal['accent']};
                border-radius: 8px;
                padding: 9px 18px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#updateNowBtn:hover {{
                background-color: {pal['accent_hover']};
                border: 1px solid {pal['accent_hover']};
            }}
            QPushButton#laterBtn {{
                background-color: {pal['surface_elev']};
                color: {pal['text_sec']};
                border: 1px solid {pal['border_strong']};
                border-radius: 8px;
                padding: 9px 16px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton#laterBtn:hover {{
                background-color: {pal['surface_hover']};
                color: {pal['text']};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        title = QLabel(
            f"Update v{version} is Ready" if is_en else f"גרסה חדשה v{version} מוכנה להתקנה"
        )
        title.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {pal['text']};")
        layout.addWidget(title)

        desc = QLabel(
            (
                "A new version of ReFill was downloaded in the background.\n"
                "You can update and restart now, or keep working and it will install automatically when you close the app."
            )
            if is_en
            else (
                "גרסה חדשה של ReFill הורדה בהצלחה ברקע.\n"
                "אפשר לעדכן ולהפעיל מחדש כעת, או להמשיך לעבוד והעדכון יותקן אוטומטית כשתסגור את התוכנה."
            )
        )
        desc.setWordWrap(True)
        desc.setStyleSheet(f"font-size: 13px; color: {pal['text_muted']}; line-height: 1.45;")
        layout.addWidget(desc)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        later_btn = QPushButton("Later (Install on Exit)" if is_en else "אחר כך (יותקן בסגירה)")
        later_btn.setObjectName("laterBtn")
        later_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        later_btn.clicked.connect(self.reject)

        now_btn = QPushButton("Update & Restart Now" if is_en else "עדכן והפעל מחדש כעת")
        now_btn.setObjectName("updateNowBtn")
        now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        now_btn.setDefault(True)
        now_btn.clicked.connect(self.accept)

        btn_row.addWidget(later_btn)
        btn_row.addWidget(now_btn)
        layout.addLayout(btn_row)
        install_dialog_open_animation(self)


class WelcomeGuideDialog(QDialog):
    """מדריך קצר וידידותי למשתמשים חדשים (4 שלבים מהירים + טיפים)."""

    def __init__(self, lang: str = "he", theme: str = "dark", parent=None):
        super().__init__(parent)
        is_en = (lang == "en")
        pal = get_palette(theme)
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        self.setWindowTitle("Quick Start Guide — ReFill" if is_en else "מדריך מהיר — ReFill")
        self.setModal(True)
        self.setFixedWidth(520)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {pal['surface']};
                color: {pal['text']};
                font-family: 'Segoe UI', sans-serif;
            }}
            QLabel {{
                color: {pal['text_sec']};
                background: transparent;
                border: none;
            }}
            QFrame#stepCard {{
                background-color: {pal['surface_elev']};
                border: 1px solid {pal['border']};
                border-radius: 10px;
            }}
            QLabel#stepBadge {{
                background-color: {pal['accent']};
                color: #ffffff;
                border-radius: 12px;
                font-size: 12px;
                font-weight: 800;
            }}
            QFrame#tipsBox {{
                background-color: {pal['surface_elev']};
                border: 1px dashed {pal['border_strong']};
                border-radius: 8px;
            }}
            QPushButton#startBtn {{
                background-color: {pal['accent']};
                color: #ffffff;
                border: 1px solid {pal['accent']};
                border-radius: 8px;
                padding: 10px 24px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#startBtn:hover {{
                background-color: {pal['accent_hover']};
                border: 1px solid {pal['accent_hover']};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Welcome to ReFill" if is_en else "ברוכים הבאים ל-ReFill")
        title.setStyleSheet(f"font-size: 18px; font-weight: 800; color: {pal['text']};")
        layout.addWidget(title)

        subtitle = QLabel(
            "Edit numbers, amounts, and text in PDFs and images in 4 quick steps:"
            if is_en
            else "החלפת סכומים, מספרים וטקסט במסמכי PDF ותמונות ב-4 שלבים פשוטים:"
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet(f"font-size: 13px; color: {pal['text_muted']}; margin-bottom: 4px;")
        layout.addWidget(subtitle)

        steps = (
            [
                ("1", "Open a Document", "Click 'Open Document' to load a PDF file or an image (PNG/JPG)."),
                ("2", "Select the Area", "Choose Rectangle, Lasso, or Polygon from the top bar and mark the text or number to change."),
                ("3", "Replace or Erase", "Type the new text in the floating bar and generate — or click Erase to clear the area."),
                ("4", "Fine-Tune & Save", "Adjust size/position if needed, click Accept, and save via 'Save As...'."),
            ]
            if is_en
            else [
                ("1", "פתיחת מסמך", "לחץ על 'פתח מסמך' כדי לטעון קובץ PDF או תמונה (PNG/JPG)."),
                ("2", "סימון האזור לשינוי", "בחר כלי סימון בסרגל העליון (מלבן, לאסו או מצולע) וסמן את המספר או הטקסט."),
                ("3", "החלפה או מחיקה", "הקלד את הטקסט החדש בסרגל הצף ולחץ יצירה — או לחץ מחיקה כדי לנקות את האזור."),
                ("4", "דיוק ושמירה", "ניתן לגרור את הטקסט ולכוון גודל, ללחוץ אישור, ולשמור דרך 'שמור בשם...'."),
            ]
        )

        for num, heading, body in steps:
            card = QFrame()
            card.setObjectName("stepCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)
            row.setSpacing(12)

            badge = QLabel(num)
            badge.setObjectName("stepBadge")
            badge.setFixedSize(24, 24)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            lbl_h = QLabel(heading)
            lbl_h.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {pal['text']};")
            lbl_b = QLabel(body)
            lbl_b.setWordWrap(True)
            lbl_b.setStyleSheet(f"font-size: 12px; color: {pal['text_muted']};")
            text_col.addWidget(lbl_h)
            text_col.addWidget(lbl_b)
            row.addLayout(text_col, 1)

            layout.addWidget(card)

        tips_box = QFrame()
        tips_box.setObjectName("tipsBox")
        tips_layout = QVBoxLayout(tips_box)
        tips_layout.setContentsMargins(14, 9, 14, 9)
        tips_lbl = QLabel(
            "Shortcuts: Ctrl+Z to Undo  ·  Esc to cancel selection  ·  Mouse wheel to Zoom"
            if is_en
            else "קיצורים שימושיים: Ctrl+Z לביטול פעולה  ·  Esc לביטול סימון  ·  גלגלת עכבר לזום"
        )
        tips_lbl.setWordWrap(True)
        tips_lbl.setStyleSheet(f"font-size: 12px; color: {pal['text_sec']};")
        tips_layout.addWidget(tips_lbl)
        layout.addWidget(tips_box)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        start_btn = QPushButton("Got it, let's start!" if is_en else "הבנתי, בואו נתחיל!")
        start_btn.setObjectName("startBtn")
        start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        start_btn.setDefault(True)
        start_btn.clicked.connect(self.accept)
        btn_row.addWidget(start_btn)
        layout.addLayout(btn_row)
        install_dialog_open_animation(self)


class SettingsDialog(QDialog):
    """חלון הגדרות (Settings) נקי ומינימליסטי עם החלפת שפת ממשק, ערכת נושא (מערכת/בהיר/כהה) וניהול רישיון."""
    def __init__(
        self,
        parent,
        current_lang: str,
        on_lang_change,
        current_theme_pref: str = "system",
        on_theme_change=None,
        license_manager: LicenseManager | None = None,
        quota_status: QuotaStatus | None = None,
        on_open_license_dialog=None,
        on_license_deactivated=None,
    ):
        super().__init__(parent)
        self.current_lang = current_lang
        self.on_lang_change = on_lang_change
        self.current_theme_pref = current_theme_pref
        self.on_theme_change = on_theme_change
        self.license_manager = license_manager
        self.quota_status = quota_status or QuotaStatus()
        self.on_open_license_dialog = on_open_license_dialog
        self.on_license_deactivated = on_license_deactivated
        self._deact_worker: LicenseDeactivateWorker | None = None
        self.setFixedWidth(440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(13)

        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("titleLbl")
        layout.addWidget(self.lbl_title)

        # --- Appearance / Theme Switcher ---
        self.lbl_theme = QLabel()
        self.lbl_theme.setObjectName("secLbl")
        layout.addWidget(self.lbl_theme)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)

        self.btn_theme_system = QPushButton()
        self.btn_theme_system.setObjectName("themeBtn")
        self.btn_theme_system.setCheckable(True)
        self.btn_theme_system.setIconSize(QSize(15, 15))
        self.btn_theme_system.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_system.clicked.connect(lambda: self._select_theme("system"))

        self.btn_theme_light = QPushButton()
        self.btn_theme_light.setObjectName("themeBtn")
        self.btn_theme_light.setCheckable(True)
        self.btn_theme_light.setIconSize(QSize(15, 15))
        self.btn_theme_light.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_light.clicked.connect(lambda: self._select_theme("light"))

        self.btn_theme_dark = QPushButton()
        self.btn_theme_dark.setObjectName("themeBtn")
        self.btn_theme_dark.setCheckable(True)
        self.btn_theme_dark.setIconSize(QSize(15, 15))
        self.btn_theme_dark.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_dark.clicked.connect(lambda: self._select_theme("dark"))

        theme_row.addWidget(self.btn_theme_system)
        theme_row.addWidget(self.btn_theme_light)
        theme_row.addWidget(self.btn_theme_dark)
        layout.addLayout(theme_row)

        # --- Interface Language ---
        self.lbl_lang = QLabel()
        self.lbl_lang.setObjectName("secLbl")
        layout.addWidget(self.lbl_lang)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(10)

        self.btn_he = QPushButton("עברית (Hebrew)")
        self.btn_he.setObjectName("langBtn")
        self.btn_he.setCheckable(True)
        self.btn_he.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_he.clicked.connect(lambda: self._select_lang("he"))

        self.btn_en = QPushButton("English")
        self.btn_en.setObjectName("langBtn")
        self.btn_en.setCheckable(True)
        self.btn_en.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_en.clicked.connect(lambda: self._select_lang("en"))

        lang_row.addWidget(self.btn_he)
        lang_row.addWidget(self.btn_en)
        layout.addLayout(lang_row)

        # --- License & Free Quota Section ---
        self.lbl_license_sec = QLabel()
        self.lbl_license_sec.setObjectName("secLbl")
        layout.addWidget(self.lbl_license_sec)

        self.license_card = QFrame()
        self.license_card.setObjectName("licenseCard")
        lic_row = QHBoxLayout(self.license_card)
        lic_row.setContentsMargins(14, 12, 14, 12)
        lic_row.setSpacing(10)

        lic_text_col = QVBoxLayout()
        lic_text_col.setSpacing(3)
        self.lbl_lic_status = QLabel()
        self.lbl_lic_status.setObjectName("licenseStatusLbl")
        self.lbl_lic_sub = QLabel()
        self.lbl_lic_sub.setObjectName("licenseSubLbl")
        self.lbl_lic_sub.setWordWrap(True)
        lic_text_col.addWidget(self.lbl_lic_status)
        lic_text_col.addWidget(self.lbl_lic_sub)
        lic_row.addLayout(lic_text_col, 1)

        self.btn_open_license = QPushButton()
        self.btn_open_license.setObjectName("openLicenseBtn")
        self.btn_open_license.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_license.clicked.connect(self._on_open_license_clicked)
        lic_row.addWidget(self.btn_open_license)

        self.btn_deactivate = QPushButton()
        self.btn_deactivate.setObjectName("deactivateBtn")
        self.btn_deactivate.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_deactivate.clicked.connect(self._on_deactivate_clicked)
        lic_row.addWidget(self.btn_deactivate)

        layout.addWidget(self.license_card)

        layout.addSpacing(4)

        bottom_row = QHBoxLayout()
        self.lbl_ver = QLabel(f"ReFill v{CURRENT_VERSION}")
        bottom_row.addWidget(self.lbl_ver)
        bottom_row.addStretch()

        self.btn_close = QPushButton()
        self.btn_close.setObjectName("closeSettingsBtn")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        bottom_row.addWidget(self.btn_close)

        layout.addLayout(bottom_row)
        self._apply_dialog_theme()
        self._refresh_labels()
        self.adjustSize()
        install_dialog_open_animation(self)

    def _on_open_license_clicked(self):
        if self.on_open_license_dialog:
            self.on_open_license_dialog()
            parent = self.parent()
            if parent is not None and hasattr(parent, "quota_status"):
                self.quota_status = parent.quota_status
            self._refresh_labels()
            self.adjustSize()

    def _on_deactivate_clicked(self):
        if not self.license_manager:
            return
        is_en = (self.current_lang == "en")
        reply = QMessageBox.question(
            self,
            "Deactivate This Computer?" if is_en else "לנתק את המחשב מהרישיון?",
            (
                "This will remove your ReFill Pro license from this computer so you can activate it on another PC.\n\n"
                "Do you want to continue?"
                if is_en
                else "פעולה זו תסיר את רישיון ReFill Pro ממחשב זה כדי שתוכל להפעיל אותו במחשב אחר.\n\n"
                "האם להמשיך?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.btn_deactivate.setEnabled(False)
        self.btn_deactivate.setText("Deactivating..." if is_en else "מנתק...")
        self._deact_worker = LicenseDeactivateWorker(self.license_manager, parent=self)
        self._deact_worker.finished_result.connect(self._on_deactivate_finished)
        self._deact_worker.start()

    def _on_deactivate_finished(self, result: LicenseCheckResult):
        self.btn_deactivate.setEnabled(True)
        if result.ok:
            if self.on_license_deactivated:
                self.on_license_deactivated()
            parent = self.parent()
            if parent is not None and hasattr(parent, "quota_status"):
                self.quota_status = parent.quota_status
            self._refresh_labels()
            self.adjustSize()
        else:
            self._refresh_labels()
            QMessageBox.warning(
                self,
                "Deactivation Error" if self.current_lang == "en" else "שגיאה בניתוק רישיון",
                result.message(self.current_lang),
            )

    def reject(self):
        if self._deact_worker is not None and self._deact_worker.isRunning():
            return
        super().reject()

    def closeEvent(self, event):
        if self._deact_worker is not None and self._deact_worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)

    def _apply_dialog_theme(self):
        active = resolve_theme(self.current_theme_pref)
        pal = get_palette(active)
        self.setStyleSheet(settings_dialog_qss(active))
        self.btn_theme_system.setIcon(get_icon("monitor", color=pal["icon_primary"], size=15, stroke_width=2.0))
        self.btn_theme_light.setIcon(get_icon("sun", color=pal["icon_primary"], size=15, stroke_width=2.0))
        self.btn_theme_dark.setIcon(get_icon("moon", color=pal["icon_primary"], size=15, stroke_width=2.0))
        self.lbl_ver.setStyleSheet(f"color: {pal['text_muted']}; font-size: 11px;")

    def _select_theme(self, theme_pref: str):
        self.current_theme_pref = theme_pref
        self._refresh_labels()
        self._apply_dialog_theme()
        if self.on_theme_change:
            self.on_theme_change(theme_pref)

    def _select_lang(self, lang: str):
        self.current_lang = lang
        self._refresh_labels()
        self.on_lang_change(lang)

    def _refresh_labels(self):
        is_en = (self.current_lang == "en")
        is_pro = bool(
            (self.license_manager and self.license_manager.has_valid_session())
            or self.quota_status.licensed
        )
        rem = self.quota_status.remaining
        lim = self.quota_status.limit

        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft)
        self.btn_he.setChecked(not is_en)
        self.btn_en.setChecked(is_en)
        self.btn_theme_system.setChecked(self.current_theme_pref == "system")
        self.btn_theme_light.setChecked(self.current_theme_pref == "light")
        self.btn_theme_dark.setChecked(self.current_theme_pref == "dark")

        self.btn_open_license.setVisible(not is_pro)
        self.btn_deactivate.setVisible(is_pro and self.license_manager is not None)

        if is_en:
            self.setWindowTitle("Settings")
            self.lbl_title.setText("Settings")
            self.lbl_theme.setText("Appearance (Theme):")
            self.btn_theme_system.setText(" System")
            self.btn_theme_light.setText(" Light")
            self.btn_theme_dark.setText(" Dark")
            self.lbl_lang.setText("Interface Language:")
            self.lbl_license_sec.setText("License & Plan:")
            if is_pro:
                masked = self.license_manager.masked_key() if self.license_manager else ""
                self.lbl_lic_status.setText("ReFill Pro — Active")
                self.lbl_lic_sub.setText(masked or "Unlimited AI edits unlocked")
                self.btn_deactivate.setText("Deactivate")
            elif not is_backend_configured():
                self.lbl_lic_status.setText("Local Mode (Open-Source Build)")
                self.lbl_lic_sub.setText("No cloud backend configured · Local editing active")
                self.btn_open_license.setText("Activate License")
            else:
                if rem is None:
                    self.lbl_lic_status.setText("Free Trial")
                elif rem <= 0:
                    self.lbl_lic_status.setText(f"All {lim} free edits used")
                elif rem == 1:
                    self.lbl_lic_status.setText("1 free edit remaining")
                else:
                    self.lbl_lic_status.setText(f"{rem} of {lim} free edits remaining")
                self.lbl_lic_sub.setText("Server-tracked trial · Activate a key for unlimited edits")
                self.btn_open_license.setText(
                    "Upgrade / Activate License" if (rem is not None and rem <= 0) else "Activate License"
                )
            self.btn_close.setText("Done")
        else:
            self.setWindowTitle("הגדרות")
            self.lbl_title.setText("הגדרות תוכנה")
            self.lbl_theme.setText("ערכת נושא (Appearance):")
            self.btn_theme_system.setText(" מערכת")
            self.btn_theme_light.setText(" בהיר")
            self.btn_theme_dark.setText(" כהה")
            self.lbl_lang.setText("שפת ממשק (Interface Language):")
            self.lbl_license_sec.setText("רישיון ותוכנית:")
            if is_pro:
                masked = self.license_manager.masked_key() if self.license_manager else ""
                self.lbl_lic_status.setText("רישיון ReFill Pro פעיל")
                self.lbl_lic_sub.setText(masked or "עריכות AI ללא הגבלה פתוחות")
                self.btn_deactivate.setText("נתק מכשיר")
            elif not is_backend_configured():
                self.lbl_lic_status.setText("מצב מקומי (גרסת קוד פתוח)")
                self.lbl_lic_sub.setText("לא הוגדר שרת ענן · עריכה מקומית פעילה")
                self.btn_open_license.setText("הפעל רישיון")
            else:
                if rem is None:
                    self.lbl_lic_status.setText("ניסיון חינם")
                elif rem <= 0:
                    self.lbl_lic_status.setText(f"ניצלת את כל {lim} העריכות החינמיות")
                elif rem == 1:
                    self.lbl_lic_status.setText("נשארה עריכה 1 חינם")
                else:
                    self.lbl_lic_status.setText(f"נשארו {rem} מתוך {lim} עריכות חינם")
                self.lbl_lic_sub.setText("מעקב בצד השרת · הפעל מפתח לשימוש ללא הגבלה")
                self.btn_open_license.setText(
                    "שדרג / הפעל רישיון" if (rem is not None and rem <= 0) else "הפעל רישיון"
                )
            self.btn_close.setText("סגור")


class ThumbnailCard(QFrame):
    def __init__(self, page_num: int, pixmap: QPixmap, is_edited: bool, on_click, lang: str = "he", theme: str = "dark"):
        super().__init__()
        self.page_num = page_num
        self.on_click = on_click
        self.is_edited = is_edited
        self.is_selected = False
        self.lang = lang
        self.theme = theme

        self.setFixedSize(134, 176)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_pixmap(pixmap)
        layout.addWidget(self.img_label, 1)

        footer = QHBoxLayout()
        self.num_label = QLabel()
        footer.addWidget(self.num_label)
        footer.addStretch()

        self.badge = QLabel()
        self.badge.setStyleSheet("font-size: 10px; font-weight: 600; color: #E11D48; border: none;")
        footer.addWidget(self.badge)
        layout.addLayout(footer)
        self.set_language(lang)
        self.update_style()

    def set_theme(self, theme: str):
        self.theme = theme
        self.update_style()

    def set_language(self, lang: str):
        self.lang = lang
        is_en = (lang == "en")
        self.num_label.setText(f"Page {self.page_num}" if is_en else f"עמוד {self.page_num}")
        self.badge.setText(("Edited" if is_en else "שונה") if self.is_edited else "")

    def set_pixmap(self, pixmap: QPixmap):
        scaled = pixmap.scaled(
            114, 134,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.img_label.setPixmap(scaled)

    def set_edited(self, edited: bool):
        self.is_edited = edited
        is_en = (self.lang == "en")
        self.badge.setText(("Edited" if is_en else "שונה") if edited else "")
        self.update_style()

    def set_selected(self, selected: bool):
        self.is_selected = selected
        self.update_style()

    def update_style(self):
        pal = get_palette(self.theme)
        self.num_label.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {pal['text'] if self.is_selected else pal['text_sec']}; background: transparent; border: none;"
        )
        self.img_label.setStyleSheet("background: transparent; border: none;")
        if self.is_selected:
            self.setStyleSheet(
                f"QFrame {{ background-color: {pal['card_selected_bg']}; border: 2px solid {pal['accent']}; border-radius: 9px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame {{ background-color: {pal['card_bg']}; border: 2px solid {pal['border']}; border-radius: 9px; }} "
                f"QFrame:hover {{ background-color: {pal['surface_hover']}; border: 2px solid {pal['border_strong']}; }}"
            )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_click(self.page_num)


def _saved_signature_path() -> str:
    app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(app_data, "ReFill")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "saved_signature.png")


class SignaturePadWidget(QWidget):
    """לוח ציור חלק לחתימה חופשית או תצוגה מקדימה של חותמת/חתימה שקופה שהועלתה."""
    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setFixedSize(420, 176)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._strokes: list[tuple[QColor, list[QPointF]]] = []
        self._active_pts: list[QPointF] = []
        self._pen_color = QColor("#0F172A")
        self._uploaded_stamp: QImage | None = None

    def set_pen_color(self, color_hex: str):
        self._pen_color = QColor(color_hex)

    def set_uploaded_stamp(self, stamp_rgba: QImage | None):
        self._uploaded_stamp = stamp_rgba
        self._strokes.clear()
        self._active_pts.clear()
        self.update()

    def clear_pad(self):
        self._uploaded_stamp = None
        self._strokes.clear()
        self._active_pts.clear()
        self.update()

    def has_content(self) -> bool:
        return (self._uploaded_stamp is not None and not self._uploaded_stamp.isNull()) or len(self._strokes) > 0

    def export_transparent_qimage(self) -> QImage:
        if self._uploaded_stamp is not None and not self._uploaded_stamp.isNull():
            return self._uploaded_stamp.copy()
        if not self._strokes:
            return QImage()
        # Render at 2x resolution for crisp vector-like strokes on 300-DPI documents
        scale = 2
        img = QImage(self.width() * scale, self.height() * scale, QImage.Format.Format_RGBA8888)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(scale, scale)
        for col, pts in self._strokes:
            if not pts:
                continue
            pen = QPen(col, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            if len(pts) == 1:
                p.drawPoint(pts[0])
            else:
                path = QPainterPath()
                path.moveTo(pts[0])
                for i in range(1, len(pts)):
                    mid = (pts[i - 1] + pts[i]) * 0.5
                    path.quadTo(pts[i - 1], mid)
                path.lineTo(pts[-1])
                p.drawPath(path)
        p.end()
        return img

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._uploaded_stamp = None
            self._active_pts = [event.position()]
            self._strokes.append((QColor(self._pen_color), self._active_pts))
            self.update()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and self._active_pts:
            self._active_pts.append(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._active_pts = []
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()

        # Subtle bright paper surface so dark/blue/red ink is always crystal clear
        p.setPen(QPen(QColor("#CBD5E1" if self.theme == "light" else "#38384A"), 1.0))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 10, 10)

        # Signature baseline guide
        p.setPen(QPen(QColor("#E2E8F0"), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(24, int(h * 0.76), w - 24, int(h * 0.76))

        if self._uploaded_stamp is not None and not self._uploaded_stamp.isNull():
            pix = QPixmap.fromImage(self._uploaded_stamp).scaled(
                w - 32, h - 24,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap((w - pix.width()) // 2, (h - pix.height()) // 2, pix)
            return

        if not self._strokes:
            p.setPen(QColor("#94A3B8"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(0, 0, w, h - 18), Qt.AlignmentFlag.AlignCenter, "חתום כאן עם העכבר או העלה תמונה")
            return

        for col, pts in self._strokes:
            if not pts:
                continue
            pen = QPen(col, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            if len(pts) == 1:
                p.drawPoint(pts[0])
            else:
                path = QPainterPath()
                path.moveTo(pts[0])
                for i in range(1, len(pts)):
                    mid = (pts[i - 1] + pts[i]) * 0.5
                    path.quadTo(pts[i - 1], mid)
                path.lineTo(pts[-1])
                p.drawPath(path)


class SignatureStampDialog(QDialog):
    """חלון הוספת חתימה או חותמת שקופה (ציור חופשי, העלאת תמונה עם הסרת רקע אוטומטית, או חתימה שמורה)."""
    def __init__(self, mask_processor_cls, lang: str = "he", theme: str = "dark", parent=None):
        super().__init__(parent)
        self.MaskProcessor = mask_processor_cls
        self.lang = lang
        self.theme = theme
        self.result_stamp: QImage | None = None
        is_en = (lang == "en")
        pal = get_palette(theme)

        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft)
        self.setWindowTitle("Add Signature / Stamp" if is_en else "הוספת חתימה / חותמת שקופה")
        self.setModal(True)
        self.setFixedWidth(472)

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {pal['surface']};
                border: 1px solid {pal['border_strong']};
            }}
            QLabel#sigTitle {{
                color: {pal['text']};
                font-size: 16px;
                font-weight: 700;
                background: transparent;
                border: none;
            }}
            QLabel#sigSub {{
                color: {pal['text_muted']};
                font-size: 12px;
                background: transparent;
                border: none;
            }}
            QPushButton#sigToolBtn {{
                background-color: {pal['surface_elev']};
                color: {pal['text_sec']};
                border: 1px solid {pal['border_strong']};
                border-radius: 8px;
                padding: 7px 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#sigToolBtn:hover {{
                background-color: {pal['surface_hover']};
                border: 1px solid {pal['accent']};
                color: {pal['text']};
            }}
            QPushButton#sigPrimaryBtn {{
                background-color: {pal['accent']};
                color: #FFFFFF;
                border: 1px solid {pal['accent']};
                border-radius: 8px;
                padding: 9px 20px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#sigPrimaryBtn:hover {{
                background-color: {pal['accent_hover']};
                border: 1px solid {pal['accent_hover']};
            }}
            QPushButton#inkDot {{
                border-radius: 11px;
                border: 2px solid {pal['border_strong']};
            }}
            QPushButton#inkDot:checked {{
                border: 2px solid {pal['accent']};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)

        title = QLabel("Add Signature or Stamp" if is_en else "הוספת חתימה או חותמת")
        title.setObjectName("sigTitle")
        layout.addWidget(title)

        sub = QLabel(
            "Draw your signature below, or upload an image (white background is removed automatically)."
            if is_en else
            "צייר חתימה למטה עם העכבר, או העלה תמונת חתימה/חותמת (הרקע הלבן מוסר אוטומטית)."
        )
        sub.setObjectName("sigSub")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        # Toolbar above pad: Upload image | Paste | Color dots | Clear
        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)

        btn_upload = QPushButton(" Upload Image" if is_en else " העלה תמונה")
        btn_upload.setObjectName("sigToolBtn")
        btn_upload.setIcon(get_icon("upload", color=pal["icon_primary"], size=14, stroke_width=2.0))
        btn_upload.setIconSize(QSize(14, 14))
        btn_upload.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_upload.clicked.connect(self._upload_stamp_image)
        tools_row.addWidget(btn_upload)

        btn_paste = QPushButton(" Paste" if is_en else " הדבק")
        btn_paste.setObjectName("sigToolBtn")
        btn_paste.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_paste.clicked.connect(self._paste_stamp_from_clipboard)
        tools_row.addWidget(btn_paste)

        tools_row.addStretch()

        self._ink_btns: list[tuple[QPushButton, str]] = []
        for idx, (col_hex, tip_he, tip_en) in enumerate([
            ("#0F172A", "דיו שחור", "Black ink"),
            ("#1D4ED8", "דיו עט כחול", "Blue pen ink"),
            ("#B91C1C", "דיו אדום", "Red stamp ink"),
        ]):
            dot = QPushButton()
            dot.setObjectName("inkDot")
            dot.setFixedSize(22, 22)
            dot.setCheckable(True)
            dot.setChecked(idx == 0)
            dot.setToolTip(tip_en if is_en else tip_he)
            dot.setCursor(Qt.CursorShape.PointingHandCursor)
            dot.setStyleSheet(
                f"QPushButton#inkDot {{ background-color: {col_hex}; border-radius: 11px; border: 2px solid {pal['border_strong']}; }} "
                f"QPushButton#inkDot:checked {{ background-color: {col_hex}; border-radius: 11px; border: 2px solid {pal['accent']}; }}"
            )
            dot.clicked.connect(lambda _c=False, c=col_hex, b=dot: self._select_ink_color(c, b))
            tools_row.addWidget(dot)
            self._ink_btns.append((dot, col_hex))

        btn_clear = QPushButton()
        btn_clear.setObjectName("sigToolBtn")
        btn_clear.setIcon(get_icon("trash", color=pal["icon_sec"], size=14, stroke_width=2.0))
        btn_clear.setIconSize(QSize(14, 14))
        btn_clear.setToolTip("Clear" if is_en else "נקה")
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(self._clear_pad)
        tools_row.addWidget(btn_clear)

        layout.addLayout(tools_row)

        self.pad = SignaturePadWidget(theme=theme, parent=self)
        layout.addWidget(self.pad, 0, Qt.AlignmentFlag.AlignCenter)

        # Load previously saved signature automatically if available
        saved_p = _saved_signature_path()
        if os.path.exists(saved_p):
            saved_img = QImage(saved_p)
            if not saved_img.isNull():
                self.pad.set_uploaded_stamp(saved_img.convertToFormat(QImage.Format.Format_RGBA8888))

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        btn_cancel = QPushButton("Cancel" if is_en else "ביטול")
        btn_cancel.setObjectName("sigToolBtn")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        btn_use = QPushButton(" Place on Page" if is_en else " מקם על הדף")
        btn_use.setObjectName("sigPrimaryBtn")
        btn_use.setIcon(get_icon("check", color="#FFFFFF", size=15, stroke_width=2.3))
        btn_use.setIconSize(QSize(15, 15))
        btn_use.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_use.setDefault(True)
        btn_use.clicked.connect(self._on_confirm)
        btn_row.addWidget(btn_use)
        layout.addLayout(btn_row)
        install_dialog_open_animation(self)

    def _select_ink_color(self, col_hex: str, clicked_btn: QPushButton):
        for b, _ in self._ink_btns:
            b.setChecked(b is clicked_btn)
        self.pad.set_pen_color(col_hex)

    def _clear_pad(self):
        self.pad.clear_pad()

    def _upload_stamp_image(self):
        is_en = (self.lang == "en")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Signature or Stamp Image" if is_en else "בחר תמונת חתימה או חותמת",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            return
        clean = self.MaskProcessor.extract_transparent_stamp(img)
        if not clean.isNull():
            self.pad.set_uploaded_stamp(clean)

    def _paste_stamp_from_clipboard(self):
        cb = QApplication.clipboard()
        img = cb.image()
        if img.isNull():
            pix = cb.pixmap()
            if not pix.isNull():
                img = pix.toImage()
        if not img.isNull():
            clean = self.MaskProcessor.extract_transparent_stamp(img)
            if not clean.isNull():
                self.pad.set_uploaded_stamp(clean)

    def _on_confirm(self):
        if not self.pad.has_content():
            return
        raw = self.pad.export_transparent_qimage()
        if raw.isNull():
            return
        trimmed = self.MaskProcessor.extract_transparent_stamp(raw)
        if trimmed.isNull():
            return
        self.result_stamp = trimmed
        with contextlib.suppress(Exception):
            trimmed.save(_saved_signature_path(), "PNG")
        self.accept()


class GenFillMainWindow(QMainWindow):
    def __init__(
        self,
        splash: ReFillSplashScreen | None = None,
        initial_lang: str = "he",
    ):
        super().__init__()
        self.settings = load_user_settings()
        self.lang = self.settings.get("language", initial_lang)
        self.theme_pref = self.settings.get("theme", "system")
        self.active_theme = resolve_theme(self.theme_pref)
        is_en = (self.lang == "en")

        if splash:
            splash.set_progress(35, "Loading image engine..." if is_en else "טוען מנוע עיבוד תמונה...")
        from mask_processor import MaskProcessor
        self.MaskProcessor = MaskProcessor

        if splash:
            splash.set_progress(65, "Loading PDF document engine..." if is_en else "טוען מנוע מסמכי PDF...")
        from pdf_engine import PDFDocumentManager
        self.pdf_manager = PDFDocumentManager()

        if splash:
            splash.set_progress(90, "Preparing workspace..." if is_en else "טוען סביבת עבודה...")
        from canvas_view import (
            CanvasGraphicsView,
            DragSelectionHintDialog,
            extract_supported_drop_path,
        )
        from huggingface_worker import (
            HuggingFaceInpaintWorker,
            QuotaEraseWorker,
            QuotaSyncWorker,
        )
        self._CanvasGraphicsView = CanvasGraphicsView
        self._DragSelectionHintDialog = DragSelectionHintDialog
        self._extract_supported_drop_path = extract_supported_drop_path
        self._HuggingFaceInpaintWorker = HuggingFaceInpaintWorker
        self._QuotaEraseWorker = QuotaEraseWorker
        self._QuotaSyncWorker = QuotaSyncWorker

        self.setWindowTitle(f"ReFill v{CURRENT_VERSION} — PDF & Image Workspace")
        self.resize(1380, 890)
        self.setAcceptDrops(True)

        icon_path = resource_path(os.path.join("assets", "app_icon.ico"))
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.current_page_idx = 0
        self.current_doc_path = None
        self.undo_stack = []
        self.redo_stack = []
        self.thumbnail_cards: list[ThumbnailCard] = []

        self.active_rect: QRectF | None = None
        self.active_base_image: QImage | None = None
        self.active_erased_image: QImage | None = None
        self.active_stamp_image: QImage | None = None
        self.active_style: dict | None = None
        self.has_generated_in_session: bool = False
        self.active_worker = None
        self.quota_sync_worker = None
        self.quota_erase_worker = None
        self.license_bg_worker = None
        self.auto_updater_worker: AutoUpdateWorker | None = None
        self._pending_update_path: str | None = None
        self._pending_update_version: str = ""

        # Zero-friction licensing & freemium quota initialization (never blocks launch)
        self.license_manager = LicenseManager()
        register_license_provider(self.license_manager.get_active_credentials)
        self.quota_status = self._init_local_license_and_quota()

        self.analytics = PostHogAnalytics(app_version=CURRENT_VERSION)

        self._init_ui()
        self.apply_theme(self.theme_pref, save=False)
        self.apply_language(self.lang, track_event=False)

        # Dynamically sync with OS Light/Dark theme changes when set to 'system'
        app_inst = QApplication.instance()
        if app_inst is not None:
            with contextlib.suppress(Exception):
                app_inst.styleHints().colorSchemeChanged.connect(self._on_system_color_scheme_changed)

        screen = QApplication.primaryScreen()
        sw = screen.size().width() if screen else 0
        sh = screen.size().height() if screen else 0
        self.analytics.track_app_started(self.lang, screen_width=sw, screen_height=sh)

        if splash:
            splash.set_progress(100, "Ready" if is_en else "מוכן")

        # Warm up deterministic HWID + sync true server-side quota & license silently in background
        warmup_hardware_id_async()
        QTimer.singleShot(250, self._sync_quota_and_license_async)

        # הפעלת מנגנון עדכון הגרסה האוטומטי ברקע מיד עם עליית התוכנה
        self._start_auto_updater()

        # הצגת מדריך מהיר למשתמשים חדשים בהפעלה הראשונה
        QTimer.singleShot(350, self._maybe_show_welcome_guide)

    def closeEvent(self, event):
        with contextlib.suppress(Exception):
            self.analytics.flush_and_close()
        for worker in (
            self.active_worker,
            self.quota_sync_worker,
            self.quota_erase_worker,
            self.license_bg_worker,
            self.auto_updater_worker,
        ):
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
                if not worker.wait(400):
                    # Detach parent so QMainWindow teardown doesn't abort on a still-finishing network socket
                    worker.setParent(None)
        self.pdf_manager.cleanup()
        if self._pending_update_path:
            with contextlib.suppress(Exception):
                apply_update_and_restart(self._pending_update_path, restart=False, exit_app=False)
        super().closeEvent(event)

    def _start_auto_updater(self):
        """מריץ ברקע בדיקת גרסה מול שרת ה-R2; אם קיימת גרסה חדשה — מוריד ומציג חלון עדכון ידידותי."""
        self.auto_updater_worker = AutoUpdateWorker(lang=self.lang)
        self.auto_updater_worker.update_progress.connect(self.status_label.setText)
        self.auto_updater_worker.ready_to_apply_update.connect(self._on_update_ready)
        self.auto_updater_worker.start()

    @pyqtSlot(str, str)
    def _on_update_ready(self, temp_new_exe_path: str, remote_version: str):
        is_en = (self.lang == "en")
        dlg = UpdateReadyDialog(remote_version, lang=self.lang, theme=self.active_theme, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.hide()
            upd_splash = ReFillSplashScreen(lang=self.lang)
            upd_splash.show()
            upd_splash.set_progress(
                65,
                f"Installing update v{remote_version}..." if is_en else f"מתקין עדכון v{remote_version}..."
            )
            upd_splash.set_progress(
                95,
                "Restarting ReFill..." if is_en else "מפעיל מחדש את ReFill..."
            )
            with contextlib.suppress(Exception):
                self.analytics.flush_and_close()
            apply_update_and_restart(temp_new_exe_path, restart=True, exit_app=True)
        else:
            self._pending_update_path = temp_new_exe_path
            self._pending_update_version = remote_version
            self.status_label.setText(
                f"Update v{remote_version} ready · Will install on exit"
                if is_en
                else f"עדכון v{remote_version} מוכן · יותקן אוטומטית בסגירה"
            )

    def _init_ui(self):
        self.canvas_view = self._CanvasGraphicsView()
        self.setCentralWidget(self.canvas_view)

        fbar = self.canvas_view.floating_bar
        fbar.generate_ai_clicked.connect(self.run_ai_generative_fill)
        fbar.erase_clicked.connect(self.clear_selected_area)
        fbar.cancel_clicked.connect(self.cancel_selection)
        fbar.accept_clicked.connect(self.accept_current_generation)
        fbar.style_slider_changed.connect(self._on_style_sliders_changed)
        fbar.txt_prompt.undo_document_requested.connect(self.undo)

        self.canvas_view.region_selected.connect(self._on_region_selected)
        self.canvas_view.text_offset_dragged.connect(self._on_text_offset_dragged)
        self.canvas_view.open_document_requested.connect(self.open_file_dialog)
        self.canvas_view.file_dropped.connect(self._on_file_dropped)
        self.canvas_view.click_without_drag_detected.connect(self._on_click_without_drag)
        self.canvas_view.zoom_changed.connect(lambda z: self.zoom_indicator.setText(f"{int(round(z * 100))}%"))

        tb = QToolBar("Main Toolbar", self)
        tb.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        self.logo_lbl = QLabel()
        init_logo = load_themed_logo_pixmap(self.active_theme, 36)
        if not init_logo.isNull():
            self.logo_lbl.setPixmap(init_logo)
            self.logo_lbl.setStyleSheet("padding-left: 12px; padding-right: 4px; background: transparent; border: none;")
            tb.addWidget(self.logo_lbl)

        self.btn_save = QPushButton()
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setIcon(get_icon("save", color="#FFFFFF", size=16, stroke_width=2.1))
        self.btn_save.setIconSize(QSize(16, 16))
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_save.setShortcut(QKeySequence.StandardKey.Save)
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self.save_document_as)
        self.act_save_tb = tb.addWidget(self.btn_save)

        self.btn_open = QPushButton()
        self.btn_open.setObjectName("openBtn")
        self.btn_open.setIcon(get_icon("file-open", color="#FAFAFA", size=16, stroke_width=2.0))
        self.btn_open.setIconSize(QSize(16, 16))
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_open.setShortcut(QKeySequence.StandardKey.Open)
        self.btn_open.clicked.connect(self.open_file_dialog)
        self.act_open_tb = tb.addWidget(self.btn_open)

        self.btn_undo = QPushButton()
        self.btn_undo.setIcon(get_icon("undo", color="#E4E4E7", size=16, stroke_width=2.0))
        self.btn_undo.setIconSize(QSize(16, 16))
        self.btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_undo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undo)
        self.act_undo_tb = tb.addWidget(self.btn_undo)

        self.btn_redo = QPushButton()
        self.btn_redo.setIcon(get_icon("redo", color="#E4E4E7", size=16, stroke_width=2.0))
        self.btn_redo.setIconSize(QSize(16, 16))
        self.btn_redo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_redo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self.redo)
        self.act_redo_tb = tb.addWidget(self.btn_redo)

        # קיצורי מקלדת גלובליים
        self.open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        self.open_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.open_shortcut.activated.connect(self.open_file_dialog)

        self.paste_shortcut = QShortcut(QKeySequence("Ctrl+V"), self)
        self.paste_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self.paste_shortcut.activated.connect(self.paste_from_clipboard)

        self.undo_shortcut = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.undo_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.undo_shortcut.activated.connect(self.undo)

        self.redo_shortcut = QShortcut(QKeySequence("Ctrl+Y"), self)
        self.redo_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.redo_shortcut.activated.connect(self.redo)

        self.redo_shortcut_alt = QShortcut(QKeySequence("Ctrl+Shift+Z"), self)
        self.redo_shortcut_alt.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.redo_shortcut_alt.activated.connect(self.redo)

        self.zoom_in_shortcut = QShortcut(QKeySequence("Ctrl+="), self)
        self.zoom_in_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.zoom_in_shortcut.activated.connect(self.canvas_view.zoom_in)

        self.zoom_in_plus_shortcut = QShortcut(QKeySequence("Ctrl++"), self)
        self.zoom_in_plus_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.zoom_in_plus_shortcut.activated.connect(self.canvas_view.zoom_in)

        self.zoom_out_shortcut = QShortcut(QKeySequence("Ctrl+-"), self)
        self.zoom_out_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.zoom_out_shortcut.activated.connect(self.canvas_view.zoom_out)

        self.zoom_fit_shortcut = QShortcut(QKeySequence("Ctrl+0"), self)
        self.zoom_fit_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.zoom_fit_shortcut.activated.connect(self.canvas_view.fit_to_screen)

        # קבוצת כלי מצבי בחירה עם כותרת ברורה ("מצבי בחירה") ואייקונים וקטוריים נקיים
        self.act_mode_sep = tb.addSeparator()

        mode_container = QFrame()
        mode_container.setObjectName("selectionModesGroup")
        mode_layout = QHBoxLayout(mode_container)
        mode_layout.setContentsMargins(10, 4, 8, 4)
        mode_layout.setSpacing(6)

        self.lbl_selection_modes = QLabel()
        self.lbl_selection_modes.setObjectName("selectionModesLabel")
        mode_layout.addWidget(self.lbl_selection_modes)

        self.btn_mode_rect = QPushButton()
        self.btn_mode_rect.setObjectName("toolModeBtn")
        self.btn_mode_rect.setFixedSize(38, 34)
        self.btn_mode_rect.setIcon(get_icon("select-rect", color="#E11D48", size=19, stroke_width=2.1))
        self.btn_mode_rect.setIconSize(QSize(19, 19))
        self.btn_mode_rect.setCheckable(True)
        self.btn_mode_rect.setChecked(True)
        self.btn_mode_rect.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_rect.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.btn_mode_lasso = QPushButton()
        self.btn_mode_lasso.setObjectName("toolModeBtn")
        self.btn_mode_lasso.setFixedSize(38, 34)
        self.btn_mode_lasso.setIcon(get_icon("select-lasso", color="#D4D4D8", size=19, stroke_width=2.0))
        self.btn_mode_lasso.setIconSize(QSize(19, 19))
        self.btn_mode_lasso.setCheckable(True)
        self.btn_mode_lasso.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_lasso.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.btn_mode_poly = QPushButton()
        self.btn_mode_poly.setObjectName("toolModeBtn")
        self.btn_mode_poly.setFixedSize(38, 34)
        self.btn_mode_poly.setIcon(get_icon("select-polygon", color="#D4D4D8", size=19, stroke_width=2.0))
        self.btn_mode_poly.setIconSize(QSize(19, 19))
        self.btn_mode_poly.setCheckable(True)
        self.btn_mode_poly.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_poly.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.btn_mode_rect.clicked.connect(lambda: self._set_selection_mode("rect"))
        self.btn_mode_lasso.clicked.connect(lambda: self._set_selection_mode("lasso"))
        self.btn_mode_poly.clicked.connect(lambda: self._set_selection_mode("polygon"))

        mode_layout.addWidget(self.btn_mode_rect)
        mode_layout.addWidget(self.btn_mode_lasso)
        mode_layout.addWidget(self.btn_mode_poly)
        self.act_mode_container = tb.addWidget(mode_container)

        # כפתור הוספת חתימה / חותמת שקופה
        self.btn_stamp = QPushButton()
        self.btn_stamp.setObjectName("iconTopBtn")
        self.btn_stamp.setIcon(get_icon("pen-tool", color="#FAFAFA", size=15, stroke_width=2.0))
        self.btn_stamp.setIconSize(QSize(15, 15))
        self.btn_stamp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stamp.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_stamp.clicked.connect(self.open_stamp_dialog)
        self.act_stamp_tb = tb.addWidget(self.btn_stamp)

        spacer = QWidget()
        spacer.setSizePolicy(
            spacer.sizePolicy().Policy.Expanding,
            spacer.sizePolicy().Policy.Preferred
        )
        tb.addWidget(spacer)

        # Unobtrusive freemium quota / Pro license pill in the corner of the top toolbar
        self.btn_quota_pill = QPushButton()
        self.btn_quota_pill.setObjectName("quotaPillBtn")
        self.btn_quota_pill.setIconSize(QSize(13, 13))
        self.btn_quota_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quota_pill.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_quota_pill.clicked.connect(self._on_quota_pill_clicked)
        tb.addWidget(self.btn_quota_pill)

        # כפתורי עזר נקיים מבוססי אייקון בלבד (מדריך מהיר, הגדרות, תמיכה) עם Tooltip ברור
        self.btn_guide = QPushButton()
        self.btn_guide.setObjectName("iconOnlyTopBtn")
        self.btn_guide.setFixedSize(36, 36)
        self.btn_guide.setIcon(get_icon("guide", color="#D4D4D8", size=17, stroke_width=2.0))
        self.btn_guide.setIconSize(QSize(17, 17))
        self.btn_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_guide.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_guide.clicked.connect(self.open_welcome_guide)
        tb.addWidget(self.btn_guide)

        self.btn_settings = QPushButton()
        self.btn_settings.setObjectName("iconOnlyTopBtn")
        self.btn_settings.setFixedSize(36, 36)
        self.btn_settings.setIcon(get_icon("settings", color="#D4D4D8", size=17, stroke_width=2.0))
        self.btn_settings.setIconSize(QSize(17, 17))
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_settings.clicked.connect(self.open_settings_dialog)
        tb.addWidget(self.btn_settings)

        self.btn_trouble = QPushButton()
        self.btn_trouble.setObjectName("iconOnlyTopBtn")
        self.btn_trouble.setFixedSize(36, 36)
        self.btn_trouble.setIcon(get_icon("help", color="#9494A3", size=17, stroke_width=2.0))
        self.btn_trouble.setIconSize(QSize(17, 17))
        self.btn_trouble.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_trouble.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_trouble.clicked.connect(self.show_troubleshoot_dialog)
        tb.addWidget(self.btn_trouble)

        self._create_thumbnail_dock()

        esc_act = QAction(self)
        esc_act.setShortcut(QKeySequence(Qt.Key.Key_Escape))
        esc_act.triggered.connect(self.cancel_selection)
        self.addAction(esc_act)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_label = QLabel()
        self.zoom_indicator = QLabel("100%")
        self.zoom_indicator.setStyleSheet("color: #A1A1AA; font-weight: 500;")
        self.status_bar.addWidget(self.status_label, 1)
        self.status_bar.addPermanentWidget(self.zoom_indicator)

        # Progressive Disclosure: hide all document editing tools in Empty State
        self._set_document_loaded_ui(False)

    def _set_document_loaded_ui(self, loaded: bool):
        """Progressive disclosure: reveals editing tools and status bar only once a document is loaded."""
        self.act_open_tb.setVisible(loaded)
        self.act_save_tb.setVisible(loaded)
        self.act_undo_tb.setVisible(loaded)
        self.act_redo_tb.setVisible(loaded)
        self.act_mode_sep.setVisible(loaded)
        self.act_mode_container.setVisible(loaded)
        self.act_stamp_tb.setVisible(loaded)
        self.zoom_indicator.setVisible(loaded)
        self.status_bar.setVisible(loaded)
        if not loaded:
            self.thumb_dock.hide()

    def apply_language(self, lang: str, track_event: bool = True):
        if track_event and lang != self.lang:
            self.analytics.track_language_changed(lang)
        self.lang = lang
        self.settings["language"] = lang
        save_user_settings(self.settings)

        is_en = (lang == "en")
        QApplication.instance().setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )

        self.canvas_view.set_language(lang)
        for card in self.thumbnail_cards:
            card.set_language(lang)

        if is_en:
            self.btn_save.setText(" Save As...")
            self.btn_save.setToolTip("Save edited document (Ctrl+S)")
            self.btn_open.setText(" Open Document")
            self.btn_open.setToolTip("Open a PDF or image (Ctrl+O)")
            self.btn_undo.setText(" Undo")
            self.btn_undo.setToolTip("Undo last action (Ctrl+Z)")
            self.btn_redo.setText(" Redo")
            self.btn_redo.setToolTip("Redo undone action (Ctrl+Y)")
            self.lbl_selection_modes.setText("Selection")
            self.btn_mode_rect.setToolTip("Rectangular Selection — click and drag a box around text or numbers")
            self.btn_mode_lasso.setToolTip("Freehand Lasso — draw freely around any shape or area")
            self.btn_mode_poly.setToolTip("Polygon Selection — click points around an area, double-click to finish")
            self.btn_stamp.setText(" Signature / Stamp")
            self.btn_stamp.setToolTip("Add transparent signature or stamp to page")
            self.btn_guide.setText("")
            self.btn_guide.setToolTip("Quick Start Guide")
            self.btn_settings.setText("")
            self.btn_settings.setToolTip("Settings (Language & Theme)")
            self.btn_trouble.setText("")
            self.btn_trouble.setToolTip("Need Help? Support & Issue Reporting")
            self.thumb_dock.setWindowTitle("Pages")
            if self.current_doc_path:
                self.status_label.setText(f"{os.path.basename(self.current_doc_path)}  ·  Select an area to edit")
            else:
                self.status_label.setText("Ready  ·  Click 'Open Document' to get started")
        else:
            self.btn_save.setText(" שמור בשם...")
            self.btn_save.setToolTip("שמירת המסמך הערוך (Ctrl+S)")
            self.btn_open.setText(" פתח מסמך")
            self.btn_open.setToolTip("פתיחת קובץ PDF או תמונה (Ctrl+O)")
            self.btn_undo.setText(" בטל פעולה")
            self.btn_undo.setToolTip("בטל פעולה אחרונה (Ctrl+Z)")
            self.btn_redo.setText(" בצע שוב")
            self.btn_redo.setToolTip("בצע שוב פעולה שבוטלה (Ctrl+Y)")
            self.lbl_selection_modes.setText("מצבי בחירה")
            self.btn_mode_rect.setToolTip("בחירה מלבנית — לחץ וגרור מלבן סביב טקסט או מספר להחלפה")
            self.btn_mode_lasso.setToolTip("בחירת לאסו חופשית — צייר בחופשיות מסביב לאזור שברצונך לערוך")
            self.btn_mode_poly.setToolTip("בחירת מצולע — סמן נקודות בקליקים ברצף, ולחיצה כפולה לסגירת האזור")
            self.btn_stamp.setText(" חתימה / חותמת")
            self.btn_stamp.setToolTip("הוסף חתימה או חותמת שקופה על המסמך")
            self.btn_guide.setText("")
            self.btn_guide.setToolTip("מדריך שימוש מהיר")
            self.btn_settings.setText("")
            self.btn_settings.setToolTip("הגדרות (שפה וערכת נושא)")
            self.btn_trouble.setText("")
            self.btn_trouble.setToolTip("נתקלת בתקלה? תמיכה ויצירת קשר")
            self.thumb_dock.setWindowTitle("עמודים")
            if self.current_doc_path:
                self.status_label.setText(f"{os.path.basename(self.current_doc_path)}  ·  סמן אזור במסמך לעריכה")
            else:
                self.status_label.setText("מוכן  ·  לחץ על 'פתח מסמך' כדי להתחיל")

        self._refresh_quota_badge()

    def _maybe_show_welcome_guide(self):
        if not self.settings.get("onboarding_seen", False):
            self.open_welcome_guide()
            self.settings["onboarding_seen"] = True
            save_user_settings(self.settings)

    def open_welcome_guide(self):
        self.analytics.capture("welcome_guide_opened")
        dlg = WelcomeGuideDialog(lang=self.lang, theme=self.active_theme, parent=self)
        dlg.exec()

    def _on_system_color_scheme_changed(self, _scheme):
        if self.theme_pref == "system":
            self.apply_theme("system", save=False)

    def apply_theme(self, theme_pref: str, save: bool = True):
        self.theme_pref = theme_pref if theme_pref in ("system", "light", "dark") else "system"
        if save:
            self.settings["theme"] = self.theme_pref
            save_user_settings(self.settings)

        active = resolve_theme(self.theme_pref)
        self.active_theme = active
        pal = get_palette(active)

        self.setStyleSheet(main_window_qss(active))
        self.canvas_view.set_theme(active)

        # Update header logo so white text adapts to dark slate in Light Mode
        themed_logo = load_themed_logo_pixmap(active, 36)
        if not themed_logo.isNull():
            self.logo_lbl.setPixmap(themed_logo)

        # Refresh all toolbar icons for proper contrast in Light & Dark themes
        self.btn_save.setIcon(get_icon("save", color="#FFFFFF", size=16, stroke_width=2.1))
        self.btn_open.setIcon(get_icon("file-open", color=pal["icon_primary"], size=16, stroke_width=2.0))
        self.btn_undo.setIcon(get_icon("undo", color=pal["icon_sec"], size=16, stroke_width=2.0))
        self.btn_redo.setIcon(get_icon("redo", color=pal["icon_sec"], size=16, stroke_width=2.0))
        self._refresh_selection_mode_icons()
        self.btn_stamp.setIcon(get_icon("pen-tool", color=pal["icon_primary"], size=15, stroke_width=2.0))
        self.btn_guide.setIcon(get_icon("guide", color=pal["icon_sec"], size=17, stroke_width=2.0))
        self.btn_settings.setIcon(get_icon("settings", color=pal["icon_sec"], size=17, stroke_width=2.0))
        self.btn_trouble.setIcon(get_icon("help", color=pal["icon_muted"], size=17, stroke_width=2.0))
        self.zoom_indicator.setStyleSheet(f"color: {pal['text_muted']}; font-weight: 600;")

        # Sync left PDF Pages sidebar explicitly so Light/Dark switch updates immediately
        self.thumb_dock.setStyleSheet(
            f"QDockWidget#thumbDock {{ background-color: {pal['sidebar_bg']}; color: {pal['text_sec']}; font-size: 12px; font-weight: 700; border: none; }} "
            f"QDockWidget#thumbDock::title {{ background-color: {pal['sidebar_bg']}; color: {pal['text_sec']}; padding: 11px 14px; border-bottom: 1px solid {pal['border']}; }}"
        )
        self.thumb_scroll.setStyleSheet(
            f"QScrollArea#thumbScroll {{ background-color: {pal['sidebar_bg']}; border: none; border-right: 1px solid {pal['border']}; border-left: 1px solid {pal['border']}; }}"
        )
        self.thumb_scroll.viewport().setStyleSheet(f"background-color: {pal['sidebar_bg']};")
        self.thumb_container.setStyleSheet(f"background-color: {pal['sidebar_bg']};")

        for card in self.thumbnail_cards:
            card.set_theme(active)

        self._refresh_quota_badge()

    # ── Server-Tracked Free Trial & Polar.sh License Flow ──

    def _init_local_license_and_quota(self) -> QuotaStatus:
        """
        Loads DPAPI-encrypted Polar.sh license (if any) without blocking startup.
        Never reads or trusts a local trial counter; remaining trial edits are always
        fetched directly from the backend (`X-Trial-Remaining`).
        """
        backend_ok = is_backend_configured()
        if self.license_manager.restore_cached_session() is not None:
            return QuotaStatus(
                used=0,
                limit=FREE_TRIAL_LIMIT,
                remaining=FREE_TRIAL_LIMIT,
                licensed=True,
                synced=True,
                backend_configured=backend_ok,
            )
        return QuotaStatus(
            used=0,
            limit=FREE_TRIAL_LIMIT,
            remaining=None,
            licensed=False,
            synced=False,
            backend_configured=backend_ok,
        )

    def _start_quota_sync_worker(self):
        """Starts a single background QuotaSyncWorker without overlapping an existing running worker."""
        if not is_backend_configured():
            return
        if self.quota_sync_worker is not None and self.quota_sync_worker.isRunning():
            return
        self.quota_sync_worker = self._QuotaSyncWorker(app_version=CURRENT_VERSION, parent=self)
        self.quota_sync_worker.quota_synced.connect(self._on_quota_synced)
        self.quota_sync_worker.license_invalid.connect(self._on_license_invalid)
        self.quota_sync_worker.start()

    def _sync_quota_and_license_async(self):
        """Silently re-validates any saved Polar.sh license, or fetches authoritative `X-Trial-Remaining`."""
        rec = self.license_manager.load_record()
        if rec is not None:
            if self.license_bg_worker is not None and self.license_bg_worker.isRunning():
                return
            self.license_bg_worker = LicenseBackgroundValidateWorker(
                self.license_manager, rec, parent=self
            )
            self.license_bg_worker.finished_result.connect(self._on_bg_license_validated)
            self.license_bg_worker.start()
            return

        self._start_quota_sync_worker()

    @pyqtSlot(object)
    def _on_bg_license_validated(self, result: LicenseCheckResult):
        if result.ok:
            self.quota_status = QuotaStatus(
                used=0,
                limit=FREE_TRIAL_LIMIT,
                remaining=FREE_TRIAL_LIMIT,
                licensed=True,
                synced=True,
                backend_configured=is_backend_configured(),
            )
            self._refresh_quota_badge()
        elif result.status_code != "network_error":
            # Explicit Polar.sh revocation/expiry -> switch cleanly back to server-tracked trial
            self.license_manager.clear_record()
            self.quota_status = QuotaStatus(
                used=0,
                limit=FREE_TRIAL_LIMIT,
                remaining=None,
                licensed=False,
                synced=False,
                backend_configured=is_backend_configured(),
            )
            self._refresh_quota_badge()
            self._start_quota_sync_worker()

    @pyqtSlot(object)
    def _on_quota_synced(self, status: QuotaStatus | None):
        if status is None:
            return
        if self.license_manager.has_valid_session():
            if not status.licensed:
                # Ignore stale unauthenticated trial response that finished after a fresh activation
                return
            status = QuotaStatus(
                used=0,
                limit=status.limit,
                remaining=status.limit,
                licensed=True,
                synced=True,
                backend_configured=status.backend_configured,
            )
        self.quota_status = status
        self._refresh_quota_badge()

    @pyqtSlot(str, str)
    def _on_license_invalid(self, status_code: str, detail: str):
        """Handles HTTP 401 from the backend when a supplied license key is invalid or expired."""
        self.license_manager.clear_record()
        self.quota_status = QuotaStatus(
            used=FREE_TRIAL_LIMIT,
            limit=FREE_TRIAL_LIMIT,
            remaining=None,
            licensed=False,
            synced=False,
            backend_configured=is_backend_configured(),
        )
        self._refresh_quota_badge()
        self.canvas_view.floating_bar.set_busy(False)
        is_en = (self.lang == "en")
        if status_code == "expired":
            notice = (
                "Your license key has expired. Please renew or enter an active key."
                if is_en
                else "תוקף מפתח הרישיון פג. אנא חדש את המנוי או הזן מפתח פעיל."
            )
        else:
            notice = (
                "Your license key is invalid or no longer active. Please enter a valid key."
                if is_en
                else "מפתח הרישיון אינו תקין או שבוטל. אנא הזן מפתח רישיון פעיל."
            )
        self.analytics.capture("license_rejected_401", {"status_code": status_code})
        self.open_trial_dialog(force_exhausted=True, initial_notice=notice)
        if is_backend_configured() and not self.license_manager.has_valid_session():
            self._start_quota_sync_worker()

    def _refresh_quota_badge(self):
        if not hasattr(self, "btn_quota_pill"):
            return
        is_en = (self.lang == "en")
        pal = get_palette(self.active_theme)
        is_pro = bool(self.quota_status.licensed or self.license_manager.has_valid_session())

        if is_pro:
            state = "pro"
            text = " ReFill Pro" if is_en else " רישיון Pro"
            tip = (
                "ReFill Pro license active · Click to manage in Settings"
                if is_en
                else "רישיון ReFill Pro פעיל · לחץ לניהול בהגדרות"
            )
            self.btn_quota_pill.setIcon(
                get_icon("shield-check", color=pal["accent"], size=13, stroke_width=2.1)
            )
        elif not is_backend_configured():
            state = "normal"
            text = "Local Mode" if is_en else "מצב מקומי"
            tip = (
                "Running in local open-source mode (no cloud proxy configured) · Click to activate a license"
                if is_en
                else "פועל במצב מקומי (ללא שרת ענן) · לחץ להפעלת רישיון"
            )
            self.btn_quota_pill.setIcon(QIcon())
        else:
            rem = self.quota_status.remaining
            if rem is None:
                state = "normal"
                text = "Free Trial" if is_en else "ניסיון חינם"
            else:
                rem = max(0, int(rem))
                if rem <= 0:
                    state = "empty"
                elif rem <= 2:
                    state = "low"
                else:
                    state = "normal"

                if is_en:
                    text = "1 free edit remaining" if rem == 1 else f"{rem} free edits remaining"
                else:
                    text = "נשארה עריכה 1 חינם" if rem == 1 else f"נשארו {rem} עריכות חינם"
            tip = (
                "Click to purchase ReFill Pro or activate a license key"
                if is_en
                else "לחץ לרכישת ReFill Pro או להזנת מפתח רישיון"
            )
            self.btn_quota_pill.setIcon(QIcon())

        self.btn_quota_pill.setText(text)
        self.btn_quota_pill.setToolTip(tip)
        if self.btn_quota_pill.property("quotaState") != state:
            self.btn_quota_pill.setProperty("quotaState", state)
            self.btn_quota_pill.style().unpolish(self.btn_quota_pill)
            self.btn_quota_pill.style().polish(self.btn_quota_pill)

    def _on_quota_pill_clicked(self):
        if self.quota_status.licensed or self.license_manager.has_valid_session():
            self.open_settings_dialog()
            return
        self.open_trial_dialog(force_exhausted=self.quota_status.is_exhausted)

    def open_trial_dialog(self, force_exhausted: bool = False, initial_notice: str = "") -> bool:
        """Opens TrialEndedDialog for purchasing or inline license activation. Returns True if activated."""
        limit = self.quota_status.limit or FREE_TRIAL_LIMIT
        if force_exhausted:
            used = limit
        elif self.quota_status.remaining is not None:
            used = max(0, limit - self.quota_status.remaining)
        else:
            used = 0
        self.analytics.capture(
            "paywall_dialog_opened",
            {"used": used, "limit": limit, "exhausted": bool(used >= limit)},
        )
        dlg = TrialEndedDialog(
            license_manager=self.license_manager,
            lang=self.lang,
            theme=self.active_theme,
            used=used,
            limit=limit,
            initial_notice=initial_notice,
            parent=self,
        )
        dlg.license_activated.connect(self._on_license_activated)
        return dlg.exec() == QDialog.DialogCode.Accepted

    @pyqtSlot(object)
    def _on_license_activated(self, _result: LicenseCheckResult):
        self.quota_status = QuotaStatus(
            used=0,
            limit=FREE_TRIAL_LIMIT,
            remaining=FREE_TRIAL_LIMIT,
            licensed=True,
            synced=True,
            backend_configured=is_backend_configured(),
        )
        self._refresh_quota_badge()
        self.analytics.capture("license_activated")
        is_en = (self.lang == "en")
        self.status_label.setText(
            "ReFill Pro activated · Unlimited AI edits unlocked"
            if is_en
            else "רישיון ReFill Pro הופעל · עריכות AI ללא הגבלה פתוחות"
        )

    def _on_license_deactivated(self):
        self.quota_status = QuotaStatus(
            used=0,
            limit=FREE_TRIAL_LIMIT,
            remaining=None,
            licensed=False,
            synced=False,
            backend_configured=is_backend_configured(),
        )
        self._refresh_quota_badge()
        self._start_quota_sync_worker()

    @pyqtSlot(int, int, str)
    def _on_quota_exceeded(self, used: int, limit: int, reason: str = ""):
        lim = max(1, limit)
        self.quota_status = QuotaStatus(
            used=max(used, lim),
            limit=lim,
            remaining=0,
            licensed=False,
            synced=True,
            ip_limited=(reason == "TRIAL_IP_LIMIT_EXCEEDED"),
            backend_configured=True,
        )
        self._refresh_quota_badge()
        self.canvas_view.floating_bar.set_busy(False)
        self.analytics.capture("free_quota_exceeded", {"used": used, "limit": lim, "reason": reason})
        notice = ""
        if reason == "TRIAL_IP_LIMIT_EXCEEDED":
            notice = (
                "The maximum number of free trial devices on this network has been reached. Please activate a license key to continue."
                if self.lang == "en"
                else "הגעת למגבלת המכשירים לניסיון חינם ברשת זו. אנא הפעל מפתח רישיון כדי להמשיך."
            )
        self.open_trial_dialog(force_exhausted=True, initial_notice=notice)

    def open_settings_dialog(self):
        self.analytics.capture("settings_opened")
        dlg = SettingsDialog(
            self,
            self.lang,
            self.apply_language,
            current_theme_pref=self.theme_pref,
            on_theme_change=self.apply_theme,
            license_manager=self.license_manager,
            quota_status=self.quota_status,
            on_open_license_dialog=lambda: self.open_trial_dialog(
                force_exhausted=self.quota_status.is_exhausted
            ),
            on_license_deactivated=self._on_license_deactivated,
        )
        dlg.exec()

    def _refresh_selection_mode_icons(self):
        pal = get_palette(self.active_theme)
        for btn, name in (
            (self.btn_mode_rect, "select-rect"),
            (self.btn_mode_lasso, "select-lasso"),
            (self.btn_mode_poly, "select-polygon"),
        ):
            col = pal["accent"] if btn.isChecked() else pal["icon_sec"]
            sw = 2.2 if btn.isChecked() else 2.0
            btn.setIcon(get_icon(name, color=col, size=19, stroke_width=sw))

    def _set_selection_mode(self, mode: str):
        self.btn_mode_rect.setChecked(mode == "rect")
        self.btn_mode_lasso.setChecked(mode == "lasso")
        self.btn_mode_poly.setChecked(mode == "polygon")
        self._refresh_selection_mode_icons()
        self.canvas_view.set_selection_mode(mode)
        self.analytics.track_selection_mode_changed(mode)
        if self.lang == "en":
            mode_names = {
                "rect": "Rectangle",
                "lasso": "Freehand Lasso",
                "polygon": "Polygon (Click points, double-click to finish)"
            }
            self.status_label.setText(f"Selection Mode: {mode_names.get(mode, mode)}  ·  Select an area on the document")
        else:
            mode_names = {
                "rect": "מלבן",
                "lasso": "לאסו חופשי",
                "polygon": "מצולע (קליקים ברצף, לחיצה כפולה לסיום)"
            }
            self.status_label.setText(f"מצב בחירה: {mode_names.get(mode, mode)}  ·  סמן אזור במסמך")

    def show_troubleshoot_dialog(self):
        """מציג תיבת דיאלוג נקייה עם כתובת המייל לתמיכה בלחיצה בלבד ומספר הגרסה הנוכחית."""
        self.analytics.capture("support_dialog_opened")
        is_en = (self.lang == "en")
        msg = QMessageBox(self)
        msg.setWindowTitle("Support & Issue Reporting" if is_en else "תמיכה ודיווח על תקלות")
        msg.setIcon(QMessageBox.Icon.NoIcon)
        pal = get_palette(self.active_theme)
        if is_en:
            msg.setText(
                "<div style='line-height: 1.6;'>"
                f"<span style='font-size: 15px; font-weight: 600; color: {pal['text']};'>Need help or found an issue?</span><br>"
                f"<span style='color: {pal['text_muted']};'>Contact us directly via email:</span><br><br>"
                f"<span style='font-size: 15px; font-weight: 600; color: #E11D48;'>{SUPPORT_EMAIL}</span><br><br>"
                f"<span style='font-size: 12px; color: {pal['text_muted']};'>Current Version: v{CURRENT_VERSION}</span>"
                "</div>"
            )
            btn_copy = msg.addButton("Copy Email", QMessageBox.ButtonRole.ActionRole)
            msg.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        else:
            msg.setText(
                "<div style='line-height: 1.6;'>"
                f"<span style='font-size: 15px; font-weight: 600; color: {pal['text']};'>נתקלת בתקלה או זקוק לסיוע?</span><br>"
                f"<span style='color: {pal['text_muted']};'>ניתן לפנות ישירות לכתובת הדוא\"ל:</span><br><br>"
                f"<span style='font-size: 15px; font-weight: 600; color: #E11D48;'>{SUPPORT_EMAIL}</span><br><br>"
                f"<span style='font-size: 12px; color: {pal['text_muted']};'>גרסה נוכחית: v{CURRENT_VERSION}</span>"
                "</div>"
            )
            btn_copy = msg.addButton("העתק כתובת", QMessageBox.ButtonRole.ActionRole)
            msg.addButton("סגור", QMessageBox.ButtonRole.RejectRole)

        msg.exec()

        if msg.clickedButton() == btn_copy:
            self.analytics.capture("support_email_copied")
            clipboard = QApplication.clipboard()
            clipboard.setText(SUPPORT_EMAIL)
            self.status_label.setText(
                f"Copied {SUPPORT_EMAIL} to clipboard"
                if is_en else f"כתובת המייל {SUPPORT_EMAIL} הועתקה ללוח"
            )

    def _create_thumbnail_dock(self):
        self.thumb_dock = QDockWidget("עמודים", self)
        self.thumb_dock.setObjectName("thumbDock")
        self.thumb_dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)

        self.thumb_container = QWidget()
        self.thumb_container.setObjectName("thumbContainer")
        self.thumb_layout = QVBoxLayout(self.thumb_container)
        self.thumb_layout.setContentsMargins(10, 10, 10, 10)
        self.thumb_layout.setSpacing(10)
        self.thumb_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.thumb_scroll = QScrollArea()
        self.thumb_scroll.setObjectName("thumbScroll")
        self.thumb_scroll.viewport().setObjectName("thumbViewport")
        self.thumb_scroll.setWidgetResizable(True)
        self.thumb_scroll.setWidget(self.thumb_container)

        self.thumb_dock.setWidget(self.thumb_scroll)
        self.thumb_dock.setFixedWidth(166)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.thumb_dock)
        self.thumb_dock.hide()

    def _on_file_dropped(self, path: str):
        self.load_file(path)

    def _extract_drop_path(self, mime_data) -> str | None:
        return self._extract_supported_drop_path(mime_data)

    def dragEnterEvent(self, event):
        if self._extract_drop_path(event.mimeData()):
            event.acceptProposedAction()
            if self.canvas_view.empty_overlay.isVisible():
                self.canvas_view.empty_overlay.set_drag_active(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._extract_drop_path(event.mimeData()):
            event.acceptProposedAction()
            if self.canvas_view.empty_overlay.isVisible():
                self.canvas_view.empty_overlay.set_drag_active(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.canvas_view.empty_overlay.set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.canvas_view.empty_overlay.set_drag_active(False)
        path = self._extract_drop_path(event.mimeData())
        if path:
            event.acceptProposedAction()
            self._on_file_dropped(path)
        else:
            event.ignore()

    def paste_from_clipboard(self):
        """הדבקה ישירה של צילום מסך או קובץ מהלוח (Ctrl+V) כאשר הפוקוס אינו בתיבת הקלדה."""
        focus_w = QApplication.focusWidget()
        if focus_w is not None and focus_w.inherits("QLineEdit"):
            focus_w.paste()
            return


        cb = QApplication.clipboard()
        mime = cb.mimeData()
        if mime is not None:
            drop_path = self._extract_drop_path(mime)
            if drop_path:
                self.load_file(drop_path)
                return

        img = cb.image()
        if img.isNull():
            pix = cb.pixmap()
            if not pix.isNull():
                img = pix.toImage()
        if not img.isNull():
            self.load_clipboard_image(img)

    def load_clipboard_image(self, qimg: QImage):
        is_en = (self.lang == "en")
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self.cancel_selection()
            virtual_name = "clipboard_image.png"
            if not self.pdf_manager.load_qimage(qimg, virtual_name=virtual_name):
                return

            self.current_doc_path = os.path.join(os.path.expanduser("~"), "Desktop", virtual_name)
            self.setWindowTitle(
                f"ReFill v{CURRENT_VERSION} — {'Pasted Screenshot' if is_en else 'צילום מסך מהלוח'}"
            )
            self.current_page_idx = 0
            self.undo_stack.clear()
            self.redo_stack.clear()
            self._update_undo_redo_ui()

            self.btn_save.setEnabled(True)
            self._set_document_loaded_ui(True)

            self._rebuild_thumbnails()
            self.display_page(0)
            self.status_label.setText(
                "Screenshot pasted from clipboard  ·  Select an area to edit"
                if is_en else "צילום המסך הודבק מהלוח  ·  סמן אזור במסמך לעריכה"
            )
        finally:
            QApplication.restoreOverrideCursor()

    def _on_click_without_drag(self):
        if self.settings.get("hide_drag_hint", False):
            return
        dlg = self._DragSelectionHintDialog(lang=self.lang, theme=self.active_theme, parent=self)
        dlg.exec()
        if dlg.chk_dont_show.isChecked():
            self.settings["hide_drag_hint"] = True
            save_user_settings(self.settings)

    def open_stamp_dialog(self):
        if self.current_doc_path is None or self.pdf_manager.page_count == 0:
            return

        dlg = SignatureStampDialog(
            self.MaskProcessor,
            lang=self.lang,
            theme=self.active_theme,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.result_stamp is None:
            return

        if self.has_generated_in_session:
            self._commit_current_preview_to_page()
        else:
            self.cancel_selection()

        base_img = self.pdf_manager.get_page_image(self.current_page_idx).copy()
        if base_img.isNull():
            return

        # Place stamp at the center of the currently visible viewport area
        vp_center_scene = self.canvas_view.mapToScene(self.canvas_view.viewport().rect().center())
        w, h = base_img.width(), base_img.height()
        cx = max(80.0, min(float(w) - 80.0, float(vp_center_scene.x())))
        cy = max(60.0, min(float(h) - 60.0, float(vp_center_scene.y())))

        stamp = dlg.result_stamp
        base_h = max(48.0, min(float(h) * 0.12, 160.0))
        aspect = stamp.width() / max(1.0, float(stamp.height()))
        base_w = max(48.0, min(float(w) * 0.40, base_h * aspect))
        stamp_rect = QRectF(cx - base_w / 2.0, cy - base_h / 2.0, base_w, base_h)

        self.active_rect = stamp_rect
        self.active_base_image = base_img
        self.active_erased_image = base_img.copy()
        self.active_stamp_image = stamp.copy()
        self.active_style = {
            "select_rect": stamp_rect,
            "ink_rect": stamp_rect,
            "base_stamp_height": base_h,
            "pixel_size": 40,
            "darkness": 0.0,
            "skew_angle": 0.0,
            "stroke_delta": 0.0,
            "blur_sigma": 0.35,
            "stretch": 100,
            "bold": False,
            "underline": False,
            "align": "center",
            "font_family": "Arial",
            "font_index": 0,
            "offset_x": 0.0,
            "offset_y": 0.0,
        }
        self.has_generated_in_session = True
        self._update_undo_redo_ui()

        self.canvas_view.floating_bar.load_style_into_sliders(self.active_style)
        self.canvas_view.set_stamp_box(stamp_rect)
        self._rerender_current_tweak()
        self.canvas_view.setFocus()

        is_en = (self.lang == "en")
        self.status_label.setText(
            "Drag signature to position, adjust size/angle, then click Confirm"
            if is_en else "גרור את החתימה למיקום הרצוי, כוונן גודל/זווית ולחץ 'אשר'"
        )

    def open_file_dialog(self):
        is_en = (self.lang == "en")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select PDF or Image" if is_en else "בחר תמונה או קובץ PDF",
            "",
            (
                "All Supported (*.pdf *.png *.jpg *.jpeg *.webp *.bmp);;PDF Documents (*.pdf);;Images (*.png *.jpg *.jpeg *.webp *.bmp)"
                if is_en else
                "כל הקבצים (*.pdf *.png *.jpg *.jpeg *.webp *.bmp);;מסמכי PDF (*.pdf);;תמונות (*.png *.jpg *.jpeg *.webp *.bmp)"
            )
        )
        if path:
            self.load_file(path)

    def load_file(self, path: str):
        is_en = (self.lang == "en")
        loaded_ok = False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.cancel_selection()
            loaded_ok = bool(self.pdf_manager.load_file(path))
            if loaded_ok:
                self.current_doc_path = path
                self.setWindowTitle(f"ReFill v{CURRENT_VERSION} — {os.path.basename(path)}")
                self.current_page_idx = 0
                self.undo_stack.clear()
                self.redo_stack.clear()
                self._update_undo_redo_ui()

                self.btn_save.setEnabled(True)
                self._set_document_loaded_ui(True)

                self._rebuild_thumbnails()
                self.display_page(0)
                self.analytics.track_document_opened(
                    path,
                    is_pdf=bool(self.pdf_manager.is_pdf),
                    page_count=int(self.pdf_manager.page_count),
                )
                self.status_label.setText(
                    f"{os.path.basename(path)}  ·  Select an area to edit"
                    if is_en else f"{os.path.basename(path)}  ·  סמן אזור במסמך לעריכה"
                )
        except Exception:
            loaded_ok = False
        finally:
            QApplication.restoreOverrideCursor()

        if not loaded_ok:
            self.analytics.track_error("load_file", f"Failed to load {os.path.splitext(path)[1]}")
            QMessageBox.critical(
                self,
                "Error Opening File" if is_en else "שגיאה בפתיחת קובץ",
                (
                    "Could not read the selected file. Please make sure it is a valid, non-password-protected PDF or image."
                    if is_en
                    else "לא ניתן לקרוא את הקובץ שנבחר. ודא שהקובץ תקין ואינו מוגן בסיסמה."
                ),
            )

    def _rebuild_thumbnails(self):
        while self.thumb_layout.count():
            item = self.thumb_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self.thumbnail_cards = []
        if self.pdf_manager.page_count > 1:
            for i in range(self.pdf_manager.page_count):
                card = ThumbnailCard(
                    i + 1,
                    self.pdf_manager.get_thumbnail(i),
                    self.pdf_manager.is_page_edited(i),
                    lambda p: self.display_page(p - 1),
                    lang=self.lang,
                    theme=self.active_theme,
                )
                self.thumb_layout.addWidget(card)
                self.thumbnail_cards.append(card)

        self.thumb_dock.setVisible(self.pdf_manager.page_count > 1)

    def display_page(self, page_idx: int):
        if self.has_generated_in_session:
            self.accept_current_generation()
        else:
            self.cancel_selection()

        self.current_page_idx = page_idx
        for i, card in enumerate(self.thumbnail_cards):
            card.set_selected(i == page_idx)

        img = self.pdf_manager.get_page_image(page_idx)
        self.canvas_view.set_image(img)

    def _on_region_selected(self, rect: QRectF):
        if self.has_generated_in_session:
            self._commit_current_preview_to_page()

        self.active_rect = rect
        self.active_stamp_image = None
        self.active_base_image = self.pdf_manager.get_page_image(self.current_page_idx).copy()
        active_poly = self.canvas_view.active_selection_polygon
        self.active_erased_image = self.MaskProcessor.erase_region_smart(
            self.active_base_image, rect, polygon=active_poly
        )
        pdf_hint = self.pdf_manager.get_span_at_rect(self.current_page_idx, rect)
        self.active_style = self.MaskProcessor.analyze_region(self.active_base_image, rect, pdf_hint=pdf_hint)
        self.has_generated_in_session = False

        self.analytics.track_region_selected(
            self.canvas_view.selection_mode,
            rect.width(),
            rect.height(),
            style=self.active_style,
        )

        is_en = (self.lang == "en")
        fbar = self.canvas_view.floating_bar
        fbar.set_stage("input")
        fbar.load_style_into_sliders(self.active_style)
        fbar.set_busy(
            False,
            "Enter alternative text and click Confirm, or choose Clear area"
            if is_en else "הקלד טקסט חלופי ולחץ 'אשר', או בחר 'נקה אזור'"
        )
        fbar.txt_prompt.clear()
        fbar.txt_prompt.setFocus()

    @pyqtSlot(str)
    def _on_network_required(self, reason: str = "NETWORK_REQUIRED"):
        """Blocks unauthenticated offline edits so free-trial limits cannot be bypassed by blocking the network."""
        self.canvas_view.floating_bar.set_busy(False)
        self.analytics.capture("trial_network_required", {"reason": reason})
        is_en = (self.lang == "en")
        if is_en:
            QMessageBox.information(
                self,
                "Internet Connection Required",
                "Internet Connection Required for Free Trial\n\n"
                "An active internet connection is required to verify your 12 free edits. "
                "Please check your connection and try again, or activate a ReFill Pro license "
                "(supports up to 3 days offline).",
            )
        else:
            QMessageBox.information(
                self,
                "נדרש חיבור לאינטרנט",
                "נדרש חיבור לאינטרנט לניסיון החינם\n\n"
                "כדי להשתמש ב-12 העריכות החינמיות נדרש חיבור פעיל לאינטרנט לאימות הניסיון. "
                "בדוק את חיבור הרשת ונסה שוב, או הפעל רישיון ReFill Pro "
                "(התוכנה תומכת בעבודה אופליין עד 3 ימים).",
            )

    def clear_selected_area(self):
        """מנקה את האזור המסומן ושומר את השינוי בעמוד (ניתן לביטול עם Ctrl+Z) עם אכיפת שרת."""
        if self.active_rect is None or self.active_erased_image is None:
            return
        if self.quota_erase_worker is not None and self.quota_erase_worker.isRunning():
            return

        # Only skip remote check when unconfigured AND running under an active Pro license
        if not is_backend_configured() and self.license_manager.has_valid_session():
            self._commit_cleared_area()
            return

        is_en = (self.lang == "en")
        self.canvas_view.floating_bar.set_busy(
            True,
            "Clearing selected area..." if is_en else "מנקה את האזור המסומן...",
        )
        self.quota_erase_worker = self._QuotaEraseWorker(
            app_version=CURRENT_VERSION, parent=self
        )
        self.quota_erase_worker.allowed.connect(self._on_erase_quota_allowed)
        self.quota_erase_worker.quota_exceeded.connect(self._on_quota_exceeded)
        self.quota_erase_worker.license_invalid.connect(self._on_license_invalid)
        self.quota_erase_worker.network_error.connect(self._on_network_required)
        self.quota_erase_worker.start()

    @pyqtSlot(object)
    def _on_erase_quota_allowed(self, status: QuotaStatus | None):
        if self.sender() is not None and self.sender() is not self.quota_erase_worker:
            return
        self.canvas_view.floating_bar.set_busy(False)
        if status is not None:
            self._on_quota_synced(status)
        self._commit_cleared_area()

    def _commit_cleared_area(self):
        if self.active_rect is None or self.active_erased_image is None:
            return
        self.analytics.track_area_cleared(
            self.canvas_view.selection_mode,
            self.active_rect.width(),
            self.active_rect.height(),
        )
        self.canvas_view.update_preview_image(self.active_erased_image)
        self.has_generated_in_session = True
        self.accept_current_generation(track_confirm=False)
        is_en = (self.lang == "en")
        self.status_label.setText(
            "Area cleared  ·  Press Ctrl+Z to undo"
            if is_en else "האזור נוקה  ·  ניתן לבטל בלחיצה על Ctrl+Z"
        )

    def run_ai_generative_fill(self, new_text: str):
        if self.active_rect is None:
            return
        if self.active_worker is not None and self.active_worker.isRunning():
            return

        if (
            self.has_generated_in_session
            and self.active_style is not None
            and new_text == self.active_style.get("last_rendered_text", "")
        ):
            self.accept_current_generation()
            return

        base_img = (
            self.active_base_image
            if self.active_base_image is not None
            else self.pdf_manager.get_page_image(self.current_page_idx).copy()
        )
        pdf_hint = self.pdf_manager.get_span_at_rect(self.current_page_idx, self.active_rect)

        is_en = (self.lang == "en")
        fbar = self.canvas_view.floating_bar
        fbar.set_busy(
            True,
            "Analyzing font, stroke weight, and scan texture..."
            if is_en else "מנתח גופן, עובי וטקסטורת סריקה..."
        )
        self.canvas_view.setFocus()

        self.active_worker = self._HuggingFaceInpaintWorker(
            source_qimage=base_img,
            select_rect=self.active_rect,
            new_text=new_text,
            pdf_hint=pdf_hint,
            select_polygon=self.canvas_view.active_selection_polygon,
            app_version=CURRENT_VERSION,
            lang=self.lang,
            parent=self,
        )
        self.active_worker.progress.connect(self.status_label.setText)
        self.active_worker.finished.connect(self._on_ai_finished)
        self.active_worker.quota_exceeded.connect(self._on_quota_exceeded)
        self.active_worker.license_invalid.connect(self._on_license_invalid)
        self.active_worker.network_error.connect(self._on_network_required)
        self.active_worker.quota_updated.connect(self._on_quota_synced)
        self.active_worker.error.connect(self._on_ai_error)
        self.active_worker.start()

    @pyqtSlot(QImage, QImage, dict)
    def _on_ai_finished(self, result_img: QImage, erased_img: QImage, style: dict):
        if self.sender() is not None and self.sender() is not self.active_worker:
            return
        self.active_erased_image = erased_img
        if self.active_style and "underline" in self.active_style:
            style["underline"] = self.active_style["underline"]
        self.active_style = style
        txt_now = self.canvas_view.floating_bar.txt_prompt.text().strip()
        self.active_style["last_rendered_text"] = txt_now
        self.has_generated_in_session = True
        self._update_undo_redo_ui()

        self.analytics.track_text_generated(
            self.canvas_view.selection_mode,
            txt_now,
            style=self.active_style,
        )

        fbar = self.canvas_view.floating_bar
        fbar.load_style_into_sliders(self.active_style)
        if self.active_style.get("underline"):
            result_img = self.MaskProcessor.render_replacement(self.active_erased_image, txt_now, self.active_style)
        self.canvas_view.update_preview_image(result_img)
        self.canvas_view.hide_dashed_frame_only()

        # מעבר לשלב עריכת הטקסט: מציג את כלי העיצוב ואך ורק את כפתורי 'אשר' ו-'ביטול'
        fbar.set_stage("edit")
        self.canvas_view.setFocus()

        is_en = (self.lang == "en")
        fbar.set_busy(
            False,
            "Adjust text styling or drag with mouse/arrows, then click Confirm"
            if is_en else "כוונן את עיצוב הטקסט או הזז עם העכבר/חיצים, ולחץ 'אשר'"
        )
        self.status_label.setText(
            "Text matched  ·  Drag with mouse or use arrow keys for fine positioning"
            if is_en else "הטקסט הותאם  ·  גרור עם העכבר או השתמש בחיצים להזזה מדויקת"
        )

    @pyqtSlot(str)
    def _on_ai_error(self, err_msg: str):
        if self.sender() is not None and self.sender() is not self.active_worker:
            return
        self.analytics.track_error("ai_worker", err_msg)
        is_en = (self.lang == "en")
        self.canvas_view.floating_bar.set_busy(False)
        if err_msg == "INVALID_IMAGE":
            friendly = (
                "The selected area could not be processed. Please try selecting a slightly larger area."
                if is_en
                else "לא ניתן לעבד את האזור שנבחר. נסה לסמן אזור מעט גדול יותר."
            )
        else:
            friendly = (
                "Something went wrong while processing this edit. Please try again."
                if is_en
                else "אירעה תקלה בעיבוד העריכה. אנא נסה שוב."
            )
        QMessageBox.warning(
            self,
            "Processing Error" if is_en else "שגיאת עיבוד",
            friendly,
        )

    def _on_style_sliders_changed(self, new_vals: dict):
        if self.active_erased_image is None or self.active_style is None:
            return
        self.active_style.update(new_vals)
        self.has_generated_in_session = True
        self._update_undo_redo_ui()
        self.canvas_view.hide_dashed_frame_only()
        self._rerender_current_tweak()

    def _on_text_offset_dragged(self, dx: float, dy: float):
        if self.active_erased_image is None or self.active_style is None:
            return
        self.active_style["offset_x"] = float(self.active_style.get("offset_x", 0.0)) + dx
        self.active_style["offset_y"] = float(self.active_style.get("offset_y", 0.0)) + dy
        self.has_generated_in_session = True
        self._update_undo_redo_ui()
        self.canvas_view.hide_dashed_frame_only()
        self._rerender_current_tweak()

    def _rerender_current_tweak(self):
        if self.active_stamp_image is not None and self.active_base_image is not None:
            updated = self.MaskProcessor.render_stamp_overlay(
                self.active_base_image, self.active_stamp_image, self.active_style
            )
            self.canvas_view.update_preview_image(updated)
            return
        txt = self.canvas_view.floating_bar.txt_prompt.text().strip()
        self.active_style["last_rendered_text"] = txt
        updated = self.MaskProcessor.render_replacement(self.active_erased_image, txt, self.active_style)
        self.canvas_view.update_preview_image(updated)

    def accept_current_generation(self, track_confirm: bool = True):
        if self.has_generated_in_session:
            if track_confirm:
                self.analytics.track_edit_confirmed(
                    "stamp" if self.active_stamp_image is not None else self.canvas_view.selection_mode,
                    style=self.active_style,
                )
            self._commit_current_preview_to_page()
        self.active_rect = None
        self.active_base_image = None
        self.active_erased_image = None
        self.active_stamp_image = None
        self.active_style = None
        self.has_generated_in_session = False
        self.canvas_view.clear_selection_box()
        self._update_undo_redo_ui()
        is_en = (self.lang == "en")
        self.status_label.setText(
            "Saved to page  ·  Select another area or click 'Save As...'"
            if is_en else "השינוי נשמר בעמוד  ·  סמן אזור נוסף או לחץ על 'שמור בשם...'"
        )

    def _commit_current_preview_to_page(self):
        if self.active_base_image is None:
            return
        final_img = self.canvas_view.get_current_image().copy()
        self.undo_stack.append({
            "page_idx": self.current_page_idx,
            "before": self.active_base_image.copy(),
            "after": final_img.copy()
        })
        if len(self.undo_stack) > MAX_UNDO_HISTORY:
            del self.undo_stack[: len(self.undo_stack) - MAX_UNDO_HISTORY]
        self.redo_stack.clear()
        self.has_generated_in_session = False
        self._update_undo_redo_ui()

        self.pdf_manager.set_page_image(self.current_page_idx, final_img)
        if 0 <= self.current_page_idx < len(self.thumbnail_cards):
            self.thumbnail_cards[self.current_page_idx].set_pixmap(QPixmap.fromImage(final_img))
            self.thumbnail_cards[self.current_page_idx].set_edited(True)

    def cancel_selection(self):
        if self.active_rect is not None:
            self.analytics.track_edit_canceled(
                stage=self.canvas_view.floating_bar.stage,
                mode="stamp" if self.active_stamp_image is not None else self.canvas_view.selection_mode,
            )
        if self.active_base_image is not None:
            self.canvas_view.update_preview_image(self.active_base_image)
        self.active_rect = None
        self.active_base_image = None
        self.active_erased_image = None
        self.active_stamp_image = None
        self.active_style = None
        self.has_generated_in_session = False
        self.canvas_view.clear_selection_box()
        self._update_undo_redo_ui()

    def _update_undo_redo_ui(self):
        self.btn_undo.setEnabled(len(self.undo_stack) > 0 or self.has_generated_in_session)
        self.btn_redo.setEnabled(len(self.redo_stack) > 0)

    def undo(self):
        is_en = (self.lang == "en")
        if self.has_generated_in_session:
            self.analytics.track_undo()
            self.cancel_selection()
            self.status_label.setText("Undid last action (Ctrl+Z)" if is_en else "בוטלה הפעולה האחרונה (Ctrl+Z)")
            return
        if self.active_rect is not None:
            self.cancel_selection()
            if not self.undo_stack:
                self.status_label.setText("Selection canceled" if is_en else "בוטלה בחירת האזור")
                return
        if not self.undo_stack:
            return
        self.analytics.track_undo()
        act = self.undo_stack.pop()
        self.redo_stack.append(act)
        p_idx = act["page_idx"]
        self.pdf_manager.set_page_image(p_idx, act["before"])
        if 0 <= p_idx < len(self.thumbnail_cards):
            self.thumbnail_cards[p_idx].set_pixmap(QPixmap.fromImage(act["before"]))
        if p_idx == self.current_page_idx:
            self.canvas_view.set_image(act["before"], preserve_viewport=True)
        self._update_undo_redo_ui()
        self.status_label.setText("Undid last action (Ctrl+Z)" if is_en else "בוטלה הפעולה האחרונה (Ctrl+Z)")

    def redo(self):
        is_en = (self.lang == "en")
        if not self.redo_stack:
            return
        self.analytics.track_redo()
        act = self.redo_stack.pop()
        self.undo_stack.append(act)
        p_idx = act["page_idx"]
        self.pdf_manager.set_page_image(p_idx, act["after"])
        if 0 <= p_idx < len(self.thumbnail_cards):
            self.thumbnail_cards[p_idx].set_pixmap(QPixmap.fromImage(act["after"]))
            self.thumbnail_cards[p_idx].set_edited(True)
        if p_idx == self.current_page_idx:
            self.canvas_view.set_image(act["after"], preserve_viewport=True)
        self._update_undo_redo_ui()
        self.status_label.setText("Redid action" if is_en else "בוצעה הפעולה מחדש")

    def save_document_as(self):
        if not self.current_doc_path:
            return
        if self.has_generated_in_session:
            self.accept_current_generation()
        is_en = (self.lang == "en")
        base, ext = os.path.splitext(self.current_doc_path)
        suffix = "_edited" if is_en else "_ערוך"
        if self.pdf_manager.is_pdf:
            filters = (
                "PDF Document (*.pdf);;PNG Image (*.png);;JPG Image (*.jpg)"
                if is_en else "מסמך PDF (*.pdf);;תמונת PNG (*.png);;תמונת JPG (*.jpg)"
            )
        else:
            filters = (
                "PNG Image (*.png);;JPG Image (*.jpg);;PDF Document (*.pdf)"
                if is_en else "תמונת PNG (*.png);;תמונת JPG (*.jpg);;מסמך PDF (*.pdf)"
            )

        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Save Document As" if is_en else "שמירת מסמך בשם",
            f"{base}{suffix}{ext}",
            filters
        )
        if dest:
            self._save_to(dest)

    def _save_to(self, dest: str):
        is_en = (self.lang == "en")
        self.status_label.setText(
            f"Saving {os.path.basename(dest)}..." if is_en else f"שומר את {os.path.basename(dest)}..."
        )
        progress_dlg = SaveProgressDialog(
            pdf_manager=self.pdf_manager,
            output_path=dest,
            current_page_idx=self.current_page_idx,
            lang=self.lang,
            theme=self.active_theme,
            parent=self,
        )
        progress_dlg.exec()

        if progress_dlg.save_succeeded:
            edited_cnt = sum(1 for i in range(self.pdf_manager.page_count) if self.pdf_manager.is_page_edited(i))
            self.analytics.track_document_saved(
                dest,
                page_count=int(self.pdf_manager.page_count),
                edited_pages=max(1, edited_cnt),
            )
            self.status_label.setText(f"Saved: {dest}" if is_en else f"נשמר: {dest}")
            QMessageBox.information(
                self,
                "Document Saved" if is_en else "המסמך נשמר",
                f"Saved successfully to:\n{dest}" if is_en else f"הקובץ נשמר בהצלחה בנתיב:\n{dest}"
            )
        else:
            self.status_label.setText(
                f"Save failed: {os.path.basename(dest)}" if is_en else f"שגיאה בשמירת {os.path.basename(dest)}"
            )
            self.analytics.track_error("save_document", f"Could not save to {os.path.splitext(dest)[1]}")
            QMessageBox.critical(
                self,
                "Save Error" if is_en else "שגיאת שמירה",
                "Could not save the file to the selected path." if is_en else "לא ניתן לשמור את הקובץ בנתיב המבוקש. ודא שאינו פתוח בתוכנה אחרת."
            )


def exception_hook(_exctype, _value, _tb):
    with contextlib.suppress(Exception):
        QMessageBox.critical(
            None,
            "ReFill",
            "An unexpected error occurred. Please save your work and restart ReFill.",
        )


def main():
    sys.excepthook = exception_hook
    if os.name == "nt":
        with contextlib.suppress(Exception):
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReFill.Workspace.1")

    app = QApplication(sys.argv)
    app.setApplicationName("ReFill")
    app.setApplicationVersion(CURRENT_VERSION)

    user_cfg = load_user_settings()
    init_lang = user_cfg.get("language", "he")

    ui_font = resolve_ui_font_family()
    app.setFont(QFont(ui_font, 9))

    icon_path = resource_path(os.path.join("assets", "app_icon.ico"))
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    try:
        import pyi_splash
        pyi_splash.close()
    except ImportError:
        pass

    splash = ReFillSplashScreen(lang=init_lang)
    splash.show()
    splash.set_progress(15, "Starting ReFill..." if init_lang == "en" else "מפעיל את ReFill...")

    win = GenFillMainWindow(
        splash=splash,
        initial_lang=init_lang,
    )
    win.show()
    splash.finish(win)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
