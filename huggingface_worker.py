"""
מנוע Generative Fill חכם עבור ReFill
- מנותב דרך שרת Proxy מאובטח ב-Vercel ללא שום מפתח API בקוד הלקוח.
- מצרף `X-Device-ID` (ו-`Authorization: Bearer <LICENSE_KEY>` כשיש רישיון פעיל) ומעדכן את
  מונה הניסיון אך ורק מתגובת השרת (`X-Trial-Remaining`).
- מטפל בחלקות ב-402 (`TRIAL_EXHAUSTED`), ב-401 (`INVALID_LICENSE`), ובמצב מקומי (Open-Source)
  כאשר לא הוגדרה כתובת Backend.
"""

from __future__ import annotations

import base64
import io

from PIL import Image, ImageDraw
from PyQt6.QtCore import QRectF, QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPolygonF

from mask_processor import CANDIDATE_FONTS, MaskProcessor
from proxy_client import (
    LicenseInvalidError,
    ProxyUnavailableError,
    QuotaExceededError,
    QuotaStatus,
    consume_erase_edit,
    fetch_quota_status,
    has_active_license,
    is_backend_configured,
    parse_quota_from_response,
    post_ai_proxy,
    raise_for_proxy_errors,
    safe_response_json,
)


class QuotaSyncWorker(QThread):
    """Fetches authoritative server-side `X-Trial-Remaining` / license status asynchronously."""

    quota_synced = pyqtSignal(object)      # QuotaStatus
    license_invalid = pyqtSignal(str, str) # status_code, message

    def __init__(self, app_version: str = "2.0.0", parent=None):
        super().__init__(parent)
        self._app_version = app_version

    def run(self):
        try:
            status = fetch_quota_status(app_version=self._app_version, timeout=6.0)
            if status is not None:
                self.quota_synced.emit(status)
        except LicenseInvalidError as exc:
            self.license_invalid.emit(exc.status_code, exc.detail)
        except Exception:
            pass


class QuotaEraseWorker(QThread):
    """
    Verifies and records an Object Erasure AI edit against the Vercel proxy (/api/edit)
    before committing the erased region to the document.
    """

    allowed = pyqtSignal(object)               # QuotaStatus | None
    quota_exceeded = pyqtSignal(int, int, str) # used, limit, reason
    license_invalid = pyqtSignal(str, str)     # status_code, message
    network_error = pyqtSignal(str)            # reason

    def __init__(self, app_version: str = "2.0.0", parent=None):
        super().__init__(parent)
        self._app_version = app_version

    def run(self):
        try:
            _ok, status = consume_erase_edit(app_version=self._app_version, timeout=6.0)
            self.allowed.emit(status)
        except QuotaExceededError as exc:
            self.quota_exceeded.emit(exc.used, exc.limit, exc.reason)
        except LicenseInvalidError as exc:
            self.license_invalid.emit(exc.status_code, exc.detail)
        except ProxyUnavailableError as exc:
            self.network_error.emit(str(exc))
        except Exception:
            if has_active_license():
                self.allowed.emit(None)
            else:
                self.network_error.emit("NETWORK_REQUIRED")


class HuggingFaceInpaintWorker(QThread):
    progress = pyqtSignal(str)
    finished = pyqtSignal(QImage, QImage, dict)
    quota_exceeded = pyqtSignal(int, int, str)  # used, limit, reason
    license_invalid = pyqtSignal(str, str)      # status_code, message
    network_error = pyqtSignal(str)             # reason
    quota_updated = pyqtSignal(object)          # QuotaStatus
    error = pyqtSignal(str)

    def __init__(
        self,
        source_qimage: QImage,
        select_rect: QRectF,
        new_text: str,
        pdf_hint: dict = None,
        select_polygon: QPolygonF = None,
        app_version: str = "2.0.0",
        lang: str = "he",
        parent=None,
    ):
        super().__init__(parent)
        self.source_qimage = source_qimage.copy()
        self.select_rect = select_rect.normalized()
        self.new_text = (new_text or "").strip()
        self.pdf_hint = pdf_hint
        self.select_polygon = select_polygon
        self.app_version = app_version
        self.lang = "en" if lang == "en" else "he"

    def run(self):
        try:
            if self.source_qimage is None or self.source_qimage.isNull():
                self.error.emit("INVALID_IMAGE")
                return
            w, h = self.source_qimage.width(), self.source_qimage.height()
            if w < 4 or h < 4:
                self.error.emit("INVALID_IMAGE")
                return
            r = self.select_rect.toRect()
            x0 = max(0, min(w - 4, r.left()))
            y0 = max(0, min(h - 4, r.top()))
            x1 = max(x0 + 4, min(w, r.right() + 1))
            y1 = max(y0 + 4, min(h, r.bottom() + 1))
            target_rect = QRectF(x0, y0, x1 - x0, y1 - y0)

            is_en = (self.lang == "en")
            self.progress.emit(
                "Sampling original text pixels..." if is_en else "דוגם את הפיקסלים של הטקסט המקורי..."
            )
            style = MaskProcessor.analyze_region(self.source_qimage, target_rect, pdf_hint=self.pdf_hint)
            erased = MaskProcessor.erase_region_smart(
                self.source_qimage, target_rect, polygon=self.select_polygon
            )

            if not self.new_text:
                self.error.emit("INVALID_IMAGE")
                return

            orig_text_detected = (self.pdf_hint.get("text", "") if self.pdf_hint else "").strip()

            # ניתוח חכם דרך שרת ה-Proxy עם אכיפת ניסיון חינם ורישיון Polar.sh (ללא עקיפה אופליין למשתמשים חינמיים)
            if not is_backend_configured():
                if not has_active_license():
                    self.network_error.emit("BACKEND_NOT_CONFIGURED")
                    return
            else:
                try:
                    self.progress.emit(
                        "Analyzing original text and font..."
                        if is_en
                        else "מנתח את הטקסט המקורי להתאמה מדויקת..."
                    )
                    vis_info, quota_status = self._analyze_with_proxy_vision(target_rect)
                    if quota_status is not None:
                        self.quota_updated.emit(quota_status)
                    if vis_info:
                        if vis_info.get("orig_text"):
                            orig_text_detected = str(vis_info["orig_text"]).strip()
                        if vis_info.get("font_family") in CANDIDATE_FONTS:
                            style["font_family"] = vis_info["font_family"]
                            style["font_index"] = CANDIDATE_FONTS.index(style["font_family"])
                        if "bold" in vis_info:
                            style["bold"] = bool(vis_info["bold"])
                except QuotaExceededError as qerr:
                    self.quota_exceeded.emit(qerr.used, qerr.limit, qerr.reason)
                    return
                except LicenseInvalidError as lerr:
                    self.license_invalid.emit(lerr.status_code, lerr.detail)
                    return
                except ProxyUnavailableError as nerr:
                    self.network_error.emit(str(nerr))
                    return
                except Exception:
                    if not has_active_license():
                        self.network_error.emit("NETWORK_REQUIRED")
                        return
                    # Active Pro license offline grace: continue with local template matching

            # השוואת תבניות ישירה (Pixel-by-Pixel Template Matching) מול הטקסט המקורי בתמונה
            self.progress.emit(
                "Matching font, weight, width ratio, and scan texture..."
                if is_en
                else "מתאים פונט, יחס רוחב, עובי קו וטשטוש לפיקסלים המקוריים..."
            )
            style = MaskProcessor.match_visual_style_to_original(
                style, orig_text_detected or self.new_text
            )
            if style.get("font_family") in CANDIDATE_FONTS:
                style["font_index"] = CANDIDATE_FONTS.index(style["font_family"])

            final_img = MaskProcessor.render_replacement(erased, self.new_text, style)
            self.finished.emit(final_img, erased, style)

        except Exception:
            self.error.emit("PROCESSING_FAILED")

    def _analyze_with_proxy_vision(self, target_rect: QRectF) -> tuple[dict | None, QuotaStatus | None]:
        w, h = self.source_qimage.width(), self.source_qimage.height()
        tx0, ty0 = int(target_rect.left()), int(target_rect.top())
        tx1, ty1 = int(target_rect.right()), int(target_rect.bottom())
        tw, th = tx1 - tx0, ty1 - ty0

        pad_x = max(90, int(tw * 1.2))
        pad_y = max(60, int(th * 1.6))

        cx0 = max(0, tx0 - pad_x)
        cy0 = max(0, ty0 - pad_y)
        cx1 = min(w, tx1 + pad_x)
        cy1 = min(h, ty1 + pad_y)

        crop_qimg = self.source_qimage.copy(cx0, cy0, cx1 - cx0, cy1 - cy0)
        guide_crop = MaskProcessor.qimage_to_pil(crop_qimg)
        try:
            rel_x0 = max(0, tx0 - cx0 - 3)
            rel_y0 = max(0, ty0 - cy0 - 3)
            rel_x1 = min(guide_crop.width - 1, tx1 - cx0 + 3)
            rel_y1 = min(guide_crop.height - 1, ty1 - cy0 + 3)

            max_dim = max(guide_crop.width, guide_crop.height)
            if max_dim > 1280:
                scale = 1280.0 / float(max_dim)
                new_w = max(8, int(round(guide_crop.width * scale)))
                new_h = max(8, int(round(guide_crop.height * scale)))
                resized = guide_crop.resize((new_w, new_h), Image.Resampling.LANCZOS)
                guide_crop.close()
                guide_crop = resized
                rel_x0 = max(0, int(round(rel_x0 * scale)))
                rel_y0 = max(0, int(round(rel_y0 * scale)))
                rel_x1 = min(guide_crop.width - 1, int(round(rel_x1 * scale)))
                rel_y1 = min(guide_crop.height - 1, int(round(rel_y1 * scale)))

            draw = ImageDraw.Draw(guide_crop)
            draw.rectangle([rel_x0, rel_y0, rel_x1, rel_y1], outline=(255, 0, 0), width=2)

            mime_type = "image/png"
            with io.BytesIO() as buf:
                guide_crop.save(buf, format="PNG")
                b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

            if len(b64) > 1_400_000:
                mime_type = "image/jpeg"
                rgb_crop = guide_crop.convert("RGB")
                try:
                    with io.BytesIO() as buf:
                        rgb_crop.save(buf, format="JPEG", quality=85)
                        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
                    if len(b64) > 1_400_000:
                        max_rgb = max(rgb_crop.width, rgb_crop.height)
                        if max_rgb > 900:
                            s2 = 900.0 / float(max_rgb)
                            smaller = rgb_crop.resize(
                                (max(8, int(round(rgb_crop.width * s2))), max(8, int(round(rgb_crop.height * s2)))),
                                Image.Resampling.LANCZOS,
                            )
                            rgb_crop.close()
                            rgb_crop = smaller
                        with io.BytesIO() as buf:
                            rgb_crop.save(buf, format="JPEG", quality=78)
                            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
                finally:
                    rgb_crop.close()
        finally:
            guide_crop.close()

        resp = post_ai_proxy(
            "/api/edit",
            {"action": "vision", "image_b64": b64, "mime_type": mime_type},
            timeout=22.0,
        )

        if resp is None:
            if has_active_license():
                return None, None
            raise ProxyUnavailableError("NETWORK_REQUIRED")

        try:
            quota_status = parse_quota_from_response(resp)
            raise_for_proxy_errors(resp, quota_status=quota_status)
            if resp.status_code == 200:
                data = safe_response_json(resp)
                result = data.get("result")
                return (result if isinstance(result, dict) else None), quota_status
            if has_active_license():
                return None, quota_status
            raise ProxyUnavailableError(f"SERVER_ERROR_{resp.status_code}")
        finally:
            resp.close()
