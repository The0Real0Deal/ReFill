"""
מנוע PyMuPDF לעבודה עם מסמכי PDF ותמונות ב-300 DPI
כולל זיהוי אוטומטי של סכומים, מספרים וטקסטים מתוך שכבת ה-PDF (אם קיימת)
ושמירה נקייה ללא איבוד איכות.
"""

import contextlib
import os

import pymupdf as fitz
from PyQt6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PyQt6.QtGui import QImage, QPixmap


class PDFDocumentManager:
    def __init__(self):
        self.doc = None
        self.file_path = None
        self.is_pdf = False
        self.page_count = 0
        self.dpi = 300
        self.scale = self.dpi / 72.0
        self.zoom_matrix = fitz.Matrix(self.scale, self.scale)
        self.rendered_pages = {}
        self.edited_pages = set()
        self.thumbnail_cache = {}
        self.page_spans_cache = {}

    def load_file(self, path: str) -> bool:
        self.cleanup()
        self.file_path = path
        ext = os.path.splitext(path)[1].lower()

        try:
            if ext == ".pdf":
                doc = fitz.open(path)
                if getattr(doc, "needs_pass", False) or len(doc) <= 0:
                    doc.close()
                    return False
                self.is_pdf = True
                self.doc = doc
                self.page_count = len(doc)
            else:
                self.is_pdf = False
                img = QImage(path)
                if img.isNull():
                    return False
                self.page_count = 1
                self.rendered_pages[0] = img.convertToFormat(QImage.Format.Format_RGB888)
            return True
        except Exception:
            self.cleanup()
            return False

    def load_qimage(self, qimg: QImage, virtual_name: str = "clipboard_image.png") -> bool:
        """טוען תמונת QImage ישירות מהלוח (Clipboard) ללא צורך בשמירת קובץ ביניים."""
        if qimg is None or qimg.isNull():
            return False
        self.cleanup()
        self.file_path = virtual_name
        self.is_pdf = False
        self.page_count = 1
        self.rendered_pages[0] = qimg.convertToFormat(QImage.Format.Format_RGB888).copy()
        return True

    def get_page_image(self, page_idx: int) -> QImage:
        if page_idx in self.rendered_pages:
            return self.rendered_pages[page_idx]

        if not self.is_pdf or not self.doc:
            return QImage()

        page = self.doc.load_page(page_idx)
        pix = page.get_pixmap(matrix=self.zoom_matrix, alpha=False)
        qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        del pix
        self.rendered_pages[page_idx] = qimg
        return qimg

    def get_page_spans(self, page_idx: int) -> list[dict]:
        """מחלץ את כל תיבות הטקסט בעמוד ה-PDF מתורגמות לקואורדינטות הפיקסלים של התמונה (300 DPI)."""
        if page_idx in self.page_spans_cache:
            return self.page_spans_cache[page_idx]

        if not self.is_pdf or not self.doc or page_idx < 0 or page_idx >= self.page_count:
            return []

        spans = []
        try:
            page = self.doc.load_page(page_idx)
            text_dict = page.get_text("dict")
            s = self.scale
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = sp.get("text", "").strip()
                        if not txt:
                            continue
                        bx0, by0, bx1, by1 = sp.get("bbox", (0, 0, 0, 0))
                        rect = QRectF(bx0 * s, by0 * s, max(4.0, (bx1 - bx0) * s), max(4.0, (by1 - by0) * s))
                        font_name = sp.get("font", "Arial")
                        flags = int(sp.get("flags", 0))
                        fn_low = font_name.lower()
                        is_bold = bool((flags & 16) or ("bold" in fn_low) or ("black" in fn_low) or ("heavy" in fn_low) or ("demi" in fn_low))
                        is_italic = bool((flags & 2) or ("italic" in fn_low) or ("oblique" in fn_low))
                        is_serif = bool((flags & 4) or any(k in fn_low for k in ("david", "frank", "times", "georgia", "serif", "narkis", "miriam")))
                        is_mono = bool((flags & 8) or any(k in fn_low for k in ("courier", "consola", "mono", "fixed")))
                        raw_col = sp.get("color", 0)
                        if isinstance(raw_col, int):
                            color_rgb = ((raw_col >> 16) & 255, (raw_col >> 8) & 255, raw_col & 255)
                        else:
                            color_rgb = (24, 24, 28)
                        spans.append({
                            "text": txt,
                            "rect": rect,
                            "font": font_name,
                            "bold": is_bold,
                            "italic": is_italic,
                            "serif": is_serif,
                            "mono": is_mono,
                            "color_rgb": color_rgb,
                            "size_pt": float(sp.get("size", 11.0)),
                        })
        except Exception:
            pass

        self.page_spans_cache[page_idx] = spans
        return spans

    def get_span_at_rect(self, page_idx: int, select_rect: QRectF) -> dict | None:
        """בודק אם קיימת תיבת טקסט ב-PDF החופפת לאזור שהמשתמש סימן."""
        spans = self.get_page_spans(page_idx)
        if not spans:
            return None

        best_span = None
        best_overlap = 0.0
        for sp in spans:
            inter = select_rect.intersected(sp["rect"])
            if not inter.isEmpty():
                area = inter.width() * inter.height()
                if area > best_overlap:
                    best_overlap = area
                    best_span = sp
        return best_span

    def get_thumbnail(self, page_idx: int) -> QPixmap:
        if page_idx in self.thumbnail_cache:
            return self.thumbnail_cache[page_idx]

        if self.is_pdf and self.doc and page_idx not in self.rendered_pages:
            page = self.doc.load_page(page_idx)
            thumb_mat = fitz.Matrix(0.35, 0.35)
            pix = page.get_pixmap(matrix=thumb_mat, alpha=False)
            qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
            del pix
            thumb = QPixmap.fromImage(qimg).scaled(
                160, 215,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            self.thumbnail_cache[page_idx] = thumb
            return thumb

        full_img = self.get_page_image(page_idx)
        thumb = QPixmap.fromImage(full_img).scaled(
            160, 215,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.thumbnail_cache[page_idx] = thumb
        return thumb

    def set_page_image(self, page_idx: int, qimg: QImage):
        self.rendered_pages[page_idx] = qimg.convertToFormat(QImage.Format.Format_RGB888)
        self.edited_pages.add(page_idx)
        self.thumbnail_cache[page_idx] = QPixmap.fromImage(self.rendered_pages[page_idx]).scaled(
            160, 215,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )

    def is_page_edited(self, page_idx: int) -> bool:
        return page_idx in self.edited_pages

    def save_document(
        self,
        output_path: str,
        current_page_idx: int = 0,
        progress_callback=None,
        lang: str = "he",
    ) -> bool:
        """
        שמירת המסמך באיכות מלאה:
        - עבור PDF: מייצא PDF משוטח לחלוטין (Flattened High-DPI PDF) ללא שכבות טקסט ניתנות לבחירה או הפרדה.
        - עבור תמונה (PNG/JPG/WEBP): שומר את העמוד הפעיל ברזולוציה מלאה.
        """
        is_en = (lang == "en")

        def _report(pct: int, msg_he: str, msg_en: str):
            if progress_callback is not None:
                with contextlib.suppress(Exception):
                    progress_callback(int(max(0, min(100, pct))), msg_en if is_en else msg_he)

        try:
            out_ext = os.path.splitext(output_path)[1].lower()

            # Direct image export (from either an image source or a PDF page)
            if out_ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                _report(18, "מכין את התמונה לייצוא...", "Preparing image for export...")
                idx = max(0, min(self.page_count - 1, int(current_page_idx)))
                page_img = self.get_page_image(idx)
                if page_img.isNull():
                    return False
                _report(58, "שומר את הקובץ באיכות מלאה...", "Saving image at full resolution...")
                ok = bool(page_img.save(output_path))
                if ok:
                    _report(100, "הקובץ נשמר בהצלחה!", "File saved successfully!")
                return ok

            # Direct Flattened PDF export (brand-new PDF with baked high-DPI raster pages only)
            _report(8, "מאתחל ייצוא מסמך PDF...", "Initializing PDF export...")
            flat_doc = fitz.open()
            temp_path: str | None = None
            try:
                total_pages = max(1, self.page_count)
                for page_idx in range(self.page_count):
                    pct = 12 + int(((page_idx + 1) / total_pages) * 66)
                    _report(
                        pct,
                        f"מעבד עמוד {page_idx + 1} מתוך {self.page_count}...",
                        f"Processing page {page_idx + 1} of {self.page_count}...",
                    )
                    baked_img = self.get_page_image(page_idx)
                    if baked_img.isNull():
                        continue

                    buf = QBuffer()
                    buf.open(QIODevice.OpenModeFlag.WriteOnly)
                    try:
                        baked_img.save(buf, "PNG")
                        img_bytes = bytes(buf.data())
                    finally:
                        buf.close()

                    if self.is_pdf and self.doc and page_idx < len(self.doc):
                        orig_rect = self.doc[page_idx].rect
                        pw, ph = float(orig_rect.width), float(orig_rect.height)
                    else:
                        pw = float(baked_img.width()) * 72.0 / float(self.dpi)
                        ph = float(baked_img.height()) * 72.0 / float(self.dpi)

                    out_page = flat_doc.new_page(width=pw, height=ph)
                    out_page.insert_image(out_page.rect, stream=img_bytes)

                if len(flat_doc) == 0:
                    return False

                # Strip any residual metadata so exported PDF is completely clean & flattened
                flat_doc.set_metadata({})

                _report(84, "דוחס ומשטח את קובץ ה-PDF...", "Compressing and flattening PDF...")

                same_file = (
                    self.file_path is not None
                    and os.path.abspath(output_path) == os.path.abspath(self.file_path)
                )
                if same_file:
                    temp_path = output_path + ".tmp_save.pdf"
                    flat_doc.save(temp_path, garbage=4, deflate=True, clean=True)
                    flat_doc.close()
                    flat_doc = None
                    _report(95, "מסיים כתיבה לדיסק...", "Finalizing file on disk...")
                    if self.doc:
                        self.doc.close()
                        self.doc = None
                    os.replace(temp_path, output_path)
                    temp_path = None
                    if out_ext == ".pdf":
                        self.doc = fitz.open(output_path)
                        self.is_pdf = True
                        self.page_spans_cache.clear()
                else:
                    flat_doc.save(output_path, garbage=4, deflate=True, clean=True)
                    flat_doc.close()
                    flat_doc = None
                    _report(95, "מסיים כתיבה לדיסק...", "Finalizing file on disk...")

                _report(100, "הקובץ נשמר בהצלחה!", "File saved successfully!")
                return True
            finally:
                if flat_doc is not None:
                    with contextlib.suppress(Exception):
                        flat_doc.close()
                if temp_path and os.path.exists(temp_path):
                    with contextlib.suppress(OSError):
                        os.remove(temp_path)
        except Exception:
            return False

    def cleanup(self):
        if self.doc:
            with contextlib.suppress(Exception):
                self.doc.close()
            self.doc = None
        self.rendered_pages.clear()
        self.edited_pages.clear()
        self.thumbnail_cache.clear()
        self.page_spans_cache.clear()
