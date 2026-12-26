"""
מנוע התאמה וסינתזת סריקה ברזולוציית סורק אמיתית (Low-DPI Box Downsample + JPEG Mosquito Noise + Hybrid Block Upsample)
מואץ (Optimized): מעבד רק את תת-האזור הפעיל (ROI) במקום להמיר את כל העמוד ל-NumPy בכל תזוזת סליידר,
מה שמעניק ביצועי 60+ FPS חלקים לחלוטין ללא שום פגיעה באיכות.
"""

import io
import re
import functools
from PIL import Image, ImageFilter
import numpy as np
from PyQt6.QtGui import (
    QImage, QPainter, QPainterPath, QColor, QFont, QFontMetrics, QPen, QBrush, QPolygonF
)
from PyQt6.QtCore import Qt, QRectF, QPointF

_RE_HEBREW = re.compile(r"[\u0590-\u05FF]")
_RE_STRIP_PUNCT = re.compile(r"[,\._\-\s]")
_RE_NON_ALNUM = re.compile(r"[^a-z0-9]")


CANDIDATE_FONTS = [
    "Arial",
    "Calibri",
    "Segoe UI",
    "Tahoma",
    "Verdana",
    "Trebuchet MS",
    "David",
    "Times New Roman",
    "Courier New",
    "FrankRuehl",
    "Georgia",
    "Consolas",
]


@functools.lru_cache(maxsize=512)
def _cached_calibrate_font_px(
    font_family: str,
    is_bold: bool,
    target_cap_height: int,
    measure_str: str,
    stretch: int
) -> int:
    best_px = max(7, int(round(target_cap_height * 1.36)))
    best_diff = 999999

    low = max(6, int(target_cap_height * 0.75))
    high = max(low + 10, int(target_cap_height * 2.3))

    for px in range(low, high + 1):
        font = QFont(font_family)
        font.setPixelSize(px)
        font.setBold(is_bold)
        if stretch != 100:
            font.setStretch(stretch)
        fm = QFontMetrics(font)
        trect = fm.tightBoundingRect(measure_str)
        diff = abs(trect.height() - target_cap_height)
        if diff < best_diff:
            best_diff = diff
            best_px = px
            if diff == 0:
                break
    return best_px


class MaskProcessor:
    @staticmethod
    def qimage_to_pil(qimg: QImage) -> Image.Image:
        return Image.fromarray(MaskProcessor.qimage_to_numpy(qimg), mode="RGB")

    @staticmethod
    def qimage_to_numpy(qimg: QImage) -> np.ndarray:
        if qimg.format() != QImage.Format.Format_RGB888:
            rgb_img = qimg.convertToFormat(QImage.Format.Format_RGB888)
        else:
            rgb_img = qimg
        w, h = rgb_img.width(), rgb_img.height()
        bpl = rgb_img.bytesPerLine()
        ptr = rgb_img.bits()
        ptr.setsize(h * bpl)
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, bpl))
        return arr[:, :w * 3].reshape((h, w, 3)).copy()

    @staticmethod
    def numpy_to_qimage(arr: np.ndarray) -> QImage:
        arr = np.ascontiguousarray(np.clip(arr, 0, 255).astype(np.uint8))
        h, w, _ = arr.shape
        qimg = QImage(arr.data, w, h, w * 3, QImage.Format.Format_RGB888)
        return qimg.copy()

    @staticmethod
    def calibrate_font_pixel_size(
        font_family: str,
        is_bold: bool,
        target_cap_height: int,
        sample_text: str = "0123456789",
        stretch: int = 100
    ) -> int:
        target_cap_height = max(7, int(round(target_cap_height)))
        check_str = sample_text.strip() if sample_text and sample_text.strip() else "0123456789"
        measure_str = _RE_STRIP_PUNCT.sub("", check_str) or "0123456789"
        return _cached_calibrate_font_px(font_family, bool(is_bold), target_cap_height, measure_str, int(stretch))

    @staticmethod
    def _estimate_line_skew_angle_from_crop(line_crop: np.ndarray) -> float:
        if line_crop.shape[0] < 8 or line_crop.shape[1] < 30:
            return 0.0

        gray = 255.0 - (0.299 * line_crop[:, :, 0] + 0.587 * line_crop[:, :, 1] + 0.114 * line_crop[:, :, 2])
        thresh = np.percentile(gray, 75)
        edges = np.clip(gray - thresh, 0, None)
        if np.max(edges) < 10:
            return 0.0

        pil_edges = Image.fromarray(edges.astype(np.uint8), mode="L")
        best_angle = 0.0
        best_var = -1.0

        for deg_10 in range(-30, 31, 3):
            ang = deg_10 / 10.0
            rot = pil_edges.rotate(-ang, resample=Image.Resampling.BILINEAR)
            row_sums = np.sum(np.asarray(rot, dtype=np.float32), axis=1)
            v = float(np.var(row_sums))
            if v > best_var:
                best_var = v
                best_angle = ang

        return best_angle

    @staticmethod
    def _render_glyph_mask(
        text: str,
        target_w: int,
        target_h: int,
        font_family: str,
        pixel_size: int,
        is_bold: bool,
        stretch: int,
        stroke_delta: float = 0.0
    ) -> np.ndarray:
        qimg = QImage(target_w, target_h, QImage.Format.Format_ARGB32_Premultiplied)
        qimg.fill(Qt.GlobalColor.transparent)

        font = QFont(font_family)
        font.setPixelSize(max(6, pixel_size))
        font.setBold(is_bold)
        font.setStretch(max(50, min(200, int(stretch))))

        has_hebrew = bool(_RE_HEBREW.search(text))
        render_str = text if has_hebrew else ("\u200e" + text + "\u200e")

        fm = QFontMetrics(font)
        trect = fm.tightBoundingRect(text)
        draw_x = (target_w - trect.width()) / 2.0 - trect.left()
        draw_y = (target_h - trect.height()) / 2.0 - trect.top()

        path = QPainterPath()
        path.addText(QPointF(draw_x, draw_y), font, render_str)

        p = QPainter(qimg)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QBrush(QColor(255, 255, 255, 255)))
        if stroke_delta > 0.05:
            pen = QPen(
                QColor(255, 255, 255, 255),
                stroke_delta * 2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin
            )
            p.setPen(pen)
        else:
            p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(path)
        p.end()

        ptr = qimg.bits()
        ptr.setsize(qimg.sizeInBytes())
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape((target_h, qimg.bytesPerLine() // 4, 4))
        alpha = arr[:, :target_w, 3].astype(np.float32) / 255.0
        return alpha

    @staticmethod
    def _map_pdf_font_to_candidate(pdf_font_name: str, is_serif: bool = False, is_mono: bool = False) -> str | None:
        if not pdf_font_name:
            return None
        # Strip PDF subset prefix like "ABCDEF+"
        clean = pdf_font_name.split("+")[-1].lower()
        clean = _RE_NON_ALNUM.sub("", clean)

        mapping = [
            ("david", "David"),
            ("frankruehl", "FrankRuehl"),
            ("frank", "FrankRuehl"),
            ("narkis", "David"),
            ("miriam", "Arial"),
            ("arial", "Arial"),
            ("helvetica", "Arial"),
            ("heebo", "Arial"),
            ("assistant", "Segoe UI"),
            ("calibri", "Calibri"),
            ("segoe", "Segoe UI"),
            ("tahoma", "Tahoma"),
            ("verdana", "Verdana"),
            ("trebuchet", "Trebuchet MS"),
            ("times", "Times New Roman"),
            ("georgia", "Georgia"),
            ("courier", "Courier New"),
            ("consola", "Consolas"),
        ]
        for key, cand in mapping:
            if key in clean and cand in CANDIDATE_FONTS:
                return cand

        if is_mono:
            return "Courier New"
        if is_serif:
            return "Times New Roman"
        return None

    @staticmethod
    def _sample_background_stats(sub_arr: np.ndarray, rx0: int, ry0: int, rx1: int, ry1: int) -> tuple[tuple[int, int, int], float]:
        """Samples the perimeter ring around the selection box (with robust MAD filtering) to detect background color and noise."""
        sh, sw, _ = sub_arr.shape
        pad = 6
        bx0 = max(0, rx0 - pad)
        by0 = max(0, ry0 - pad)
        bx1 = min(sw, rx1 + pad)
        by1 = min(sh, ry1 + pad)

        ext = sub_arr[by0:by1, bx0:bx1].astype(np.float32)
        eh, ew, _ = ext.shape

        # Build perimeter ring mask (pixels outside the inner selection box)
        ring_mask = np.ones((eh, ew), dtype=bool)
        iy0, iy1 = ry0 - by0, ry1 - by0
        ix0, ix1 = rx0 - bx0, rx1 - bx0
        if iy1 > iy0 and ix1 > ix0:
            ring_mask[iy0:iy1, ix0:ix1] = False

        ring_pixels = ext[ring_mask]
        if len(ring_pixels) < 20:
            ring_pixels = ext.reshape(-1, 3)

        if len(ring_pixels) == 0:
            return (244, 244, 242), 2.5

        # Use median + MAD filtering to reject table lines and adjacent text in the ring
        med = np.median(ring_pixels, axis=0)
        dists = np.linalg.norm(ring_pixels - med.reshape(1, 3), axis=1)
        p65 = float(np.percentile(dists, 65))
        inliers = ring_pixels[dists <= max(8.0, p65)]

        if len(inliers) < 10:
            inliers = ring_pixels

        bg_med = np.median(inliers, axis=0)
        bg_rgb = tuple(int(np.clip(round(v), 0, 255)) for v in bg_med)
        bg_std = float(np.clip(np.std(inliers, axis=0).mean(), 0.5, 14.0))
        return bg_rgb, bg_std

    @staticmethod
    def _estimate_blur_sigma(crop: np.ndarray, ink_mask: np.ndarray, max_contrast: float, bg_std: float, has_pdf_hint: bool) -> float:
        """Estimates appropriate scan blur_sigma (0.0 for crisp digital PDFs, up to ~1.5 for soft scans)."""
        if crop.shape[0] < 6 or crop.shape[1] < 6 or max_contrast < 18.0:
            return 0.15 if has_pdf_hint else 0.75

        gray = 0.299 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.114 * crop[:, :, 2]
        gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
        gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
        grad = np.hypot(gx, gy)

        # Dilate ink_mask by 1px to capture glyph edges
        edge_zone = ink_mask.copy()
        edge_zone[1:, :] |= ink_mask[:-1, :]
        edge_zone[:-1, :] |= ink_mask[1:, :]
        edge_zone[:, 1:] |= ink_mask[:, :-1]
        edge_zone[:, :-1] |= ink_mask[:, 1:]

        edge_grads = grad[edge_zone]
        if edge_grads.size < 8:
            return 0.15 if has_pdf_hint else 0.75

        # Ratio of 92nd-percentile gradient to max ink contrast:
        # Sharp digital text: ~0.75 - 1.05; medium scan: ~0.45 - 0.70; blurry scan: ~0.20 - 0.45
        sharpness = float(np.percentile(edge_grads, 92)) / max(25.0, max_contrast)

        if has_pdf_hint and bg_std < 2.2 and sharpness > 0.58:
            # Crisp vector-rendered PDF
            return 0.0

        # Map sharpness + background noise smoothly to blur_sigma
        blur_from_sharpness = float(np.clip((0.88 - sharpness) * 1.95, 0.0, 1.55))
        blur_from_noise = float(np.clip((bg_std - 1.5) * 0.12, 0.0, 0.45))
        blur = blur_from_sharpness * 0.8 + blur_from_noise * 0.2

        if sharpness > 0.78 and bg_std < 2.5:
            blur = min(blur, 0.12)

        return round(float(np.clip(blur, 0.0, 1.65)), 2)

    @staticmethod
    def _detect_underline(sub_mask: np.ndarray) -> tuple[bool, int]:
        """
        Checks if the bottom portion of the detected ink mask contains a continuous horizontal underline.
        Requires a single contiguous horizontal bar (>= 80% of ink width) separated by a clear whitespace gap above it.
        Returns (has_underline, trimmed_height).
        """
        th, tw = sub_mask.shape
        if th < 12 or tw < 14:
            return False, th

        row_cov = np.mean(sub_mask, axis=1)
        search_start = max(6, int(th * 0.76))

        bar_rows = []
        for r in range(search_start, th):
            row = sub_mask[r]
            if float(np.mean(row)) < 0.78:
                continue
            # Check longest contiguous horizontal run in this row
            padded = np.pad(row.astype(np.int8), (1, 1), constant_values=0)
            diffs = np.diff(padded)
            starts = np.where(diffs == 1)[0]
            ends = np.where(diffs == -1)[0]
            max_run = int(np.max(ends - starts)) if len(starts) > 0 else 0
            if max_run >= int(tw * 0.80):
                bar_rows.append(r)

        if not bar_rows:
            return False, th

        first_bar = bar_rows[0]
        bar_height = th - first_bar
        # Underline must be thin and located at the very bottom
        if bar_height > max(4, int(th * 0.22)):
            return False, th

        # Require a clear low-density gap immediately above the underline
        gap_start = max(2, first_bar - 4)
        gap_region = row_cov[gap_start:first_bar]
        if gap_region.size > 0 and float(np.min(gap_region)) <= 0.14:
            gap_idx = gap_start + int(np.argmin(gap_region))
            non_empty_above = np.where(row_cov[:gap_idx] > 0.04)[0]
            trimmed_h = int(non_empty_above[-1]) + 1 if len(non_empty_above) >= 6 else gap_idx
            if trimmed_h >= 7:
                return True, trimmed_h

        return False, th

    @staticmethod
    def match_visual_style_to_original(style: dict, orig_text: str) -> dict:
        orig_ink_map: np.ndarray | None = style.get("orig_ink_strength")
        if orig_ink_map is None or orig_ink_map.size == 0:
            return style

        th, tw = orig_ink_map.shape
        if th < 6 or tw < 6:
            return style

        clean_orig = (orig_text or "").strip()
        if not clean_orig:
            return style

        best_font = style.get("font_family", "Arial")
        best_bold = bool(style.get("bold", False))
        best_stretch = int(style.get("stretch", 100))
        best_px = int(style.get("pixel_size", 20))
        best_stroke = float(style.get("stroke_delta", 0.0))
        best_score = -1e9

        target_density = float(np.mean(orig_ink_map))
        o_norm = orig_ink_map - target_density
        o_norm_len = float(np.linalg.norm(o_norm)) + 1e-6

        has_hebrew = bool(_RE_HEBREW.search(clean_orig))
        if has_hebrew:
            priority = [best_font, "Arial", "David", "FrankRuehl", "Calibri", "Tahoma", "Segoe UI", "Times New Roman", "Courier New"]
        else:
            priority = [best_font] + list(CANDIDATE_FONTS)

        fonts_to_try = []
        for f in priority:
            if f in CANDIDATE_FONTS and f not in fonts_to_try:
                fonts_to_try.append(f)

        blur_hint = float(style.get("blur_sigma", 0.5))

        for f_name in fonts_to_try[:10]:
            for is_b in (False, True):
                px = MaskProcessor.calibrate_font_pixel_size(f_name, is_b, th, clean_orig, 100)
                font_test = QFont(f_name)
                font_test.setPixelSize(px)
                font_test.setBold(is_b)
                w_100 = max(1, QFontMetrics(font_test).tightBoundingRect(clean_orig).width())
                est_stretch = int(np.clip(round((tw / float(w_100)) * 100.0), 72, 135))

                stretch_candidates = (est_stretch, 100) if abs(est_stretch - 100) >= 4 else (100,)
                for st in stretch_candidates:
                    cand_mask = MaskProcessor._render_glyph_mask(clean_orig, tw, th, f_name, px, is_b, st, 0.0)
                    if blur_hint > 0.45:
                        cand_pil = Image.fromarray(np.clip(cand_mask * 255.0, 0, 255).astype(np.uint8), mode="L")
                        cand_pil = cand_pil.filter(ImageFilter.GaussianBlur(radius=min(1.4, blur_hint * 0.65)))
                        cand_mask = np.asarray(cand_pil, dtype=np.float32) / 255.0

                    c_mean = float(np.mean(cand_mask))
                    c_norm = cand_mask - c_mean
                    denom = (float(np.linalg.norm(c_norm)) * o_norm_len) + 1e-6
                    ncc = float(np.sum(c_norm * o_norm) / denom)
                    density_diff = abs(c_mean - target_density)
                    # Slight bonus for PDF-hinted font & natural 100% stretch
                    prior_bonus = 0.03 if (style.get("has_pdf_hint") and f_name == style.get("font_family")) else 0.0
                    stretch_pen = 0.015 if st != 100 else 0.0
                    score = ncc - 0.75 * density_diff + prior_bonus - stretch_pen
                    if score > best_score:
                        best_score = score
                        best_font = f_name
                        best_bold = is_b
                        best_stretch = st
                        best_px = px

        # Fine-tune stroke_delta on the winning font to match visual ink weight closely
        best_stroke_score = -1e9
        for sd in (-0.25, -0.10, 0.0, 0.18, 0.36, 0.55):
            cand_mask = MaskProcessor._render_glyph_mask(clean_orig, tw, th, best_font, best_px, best_bold, best_stretch, max(0.0, sd))
            if sd < -0.05:
                cand_mask = np.power(cand_mask, 1.0 + abs(sd) * 1.3)
            if blur_hint > 0.45:
                cand_pil = Image.fromarray(np.clip(cand_mask * 255.0, 0, 255).astype(np.uint8), mode="L")
                cand_pil = cand_pil.filter(ImageFilter.GaussianBlur(radius=min(1.4, blur_hint * 0.65)))
                cand_mask = np.asarray(cand_pil, dtype=np.float32) / 255.0
            c_mean = float(np.mean(cand_mask))
            c_norm = cand_mask - c_mean
            denom = (float(np.linalg.norm(c_norm)) * o_norm_len) + 1e-6
            ncc = float(np.sum(c_norm * o_norm) / denom)
            density_diff = abs(c_mean - target_density)
            sc = ncc - 1.05 * density_diff - abs(sd) * 0.04
            if sc > best_stroke_score:
                best_stroke_score = sc
                best_stroke = sd

        style["font_family"] = best_font
        if best_font in CANDIDATE_FONTS:
            style["font_index"] = CANDIDATE_FONTS.index(best_font)
        style["bold"] = best_bold
        style["stretch"] = best_stretch
        style["pixel_size"] = best_px
        style["stroke_delta"] = round(float(best_stroke), 2)
        return style

    @staticmethod
    def analyze_region(source_qimg: QImage, rect: QRectF, pdf_hint: dict = None) -> dict:
        w, h = source_qimg.width(), source_qimg.height()
        r = rect.normalized().toRect()
        x0 = max(0, min(w - 2, r.left()))
        y0 = max(0, min(h - 2, r.top()))
        x1 = max(x0 + 2, min(w, r.right() + 1))
        y1 = max(y0 + 2, min(h, r.bottom() + 1))

        # Fast ROI crop instead of converting the whole page
        lx0 = max(0, x0 - 160)
        lx1 = min(w, x1 + 160)
        ly0 = max(0, y0 - 12)
        ly1 = min(h, y1 + 12)

        sub_qimg = source_qimg.copy(lx0, ly0, lx1 - lx0, ly1 - ly0)
        sub_arr = MaskProcessor.qimage_to_numpy(sub_qimg)

        rx0, ry0 = x0 - lx0, y0 - ly0
        rx1, ry1 = x1 - lx0, y1 - ly0
        crop = sub_arr[ry0:ry1, rx0:rx1].astype(np.float32)
        ch, cw, _ = crop.shape

        # 1. Robust perimeter-ring background tone & noise estimation
        bg_rgb, bg_std = MaskProcessor._sample_background_stats(sub_arr, rx0, ry0, rx1, ry1)
        bg_vec = np.array(bg_rgb, dtype=np.float32).reshape((1, 1, 3))
        diff_map = np.linalg.norm(crop - bg_vec, axis=2)

        # Protect outer 1-2px table borders from being mistaken for text ink
        inner_diff = diff_map.copy()
        margin_y = min(2, ch // 6)
        margin_x = min(2, cw // 6)
        if margin_y > 0 and margin_x > 0:
            if np.mean(inner_diff[:margin_y, :] > 35) > 0.65:
                inner_diff[:margin_y + 1, :] = 0
            if np.mean(inner_diff[-margin_y:, :] > 35) > 0.65:
                inner_diff[-(margin_y + 1):, :] = 0
            if np.mean(inner_diff[:, :margin_x] > 35) > 0.65:
                inner_diff[:, :margin_x + 1] = 0
            if np.mean(inner_diff[:, -margin_x:] > 35) > 0.65:
                inner_diff[:, -(margin_x + 1):] = 0

        max_contrast = float(np.max(inner_diff)) if inner_diff.size else 0.0
        noise_floor = max(18.0, bg_std * 4.2)
        contrast_thresh = max(noise_floor, min(58.0, max_contrast * 0.28))
        ink_mask = inner_diff >= contrast_thresh

        # Filter isolated 1-pixel noise specks before measuring ink bounds
        row_counts = np.sum(ink_mask, axis=1)
        col_counts = np.sum(ink_mask, axis=0)
        min_row_px = 2 if cw >= 18 else 1
        min_col_px = 2 if ch >= 14 else 1
        valid_rows = np.where(row_counts >= min_row_px)[0]
        valid_cols = np.where(col_counts >= min_col_px)[0]
        if len(valid_rows) < 3:
            valid_rows = np.where(row_counts >= 1)[0]
        if len(valid_cols) < 2:
            valid_cols = np.where(col_counts >= 1)[0]

        orig_ink_strength = None
        detected_underline = False
        detected_align = "center"
        has_pdf_hint = bool(pdf_hint)

        if len(valid_rows) >= 3 and len(valid_cols) >= 2:
            iy0 = int(valid_rows[0])
            iy1 = int(valid_rows[-1]) + 1
            ix0 = int(valid_cols[0])
            ix1 = int(valid_cols[-1]) + 1

            sub_mask_full = ink_mask[iy0:iy1, ix0:ix1]
            detected_underline, trimmed_h = MaskProcessor._detect_underline(sub_mask_full)
            if detected_underline:
                iy1 = iy0 + trimmed_h

            ink_rect = QRectF(x0 + ix0, y0 + iy0, max(4, ix1 - ix0), max(8, iy1 - iy0))
            char_height = max(8, iy1 - iy0)

            sub_diff = inner_diff[iy0:iy1, ix0:ix1]
            p96_diff = max(25.0, float(np.percentile(sub_diff, 96)))
            orig_ink_strength = np.clip(sub_diff / p96_diff, 0.0, 1.0)

            # Accurate ink color detection (preserves hue & saturation, handles light-on-dark & colored text)
            ink_pixels_all = crop[ink_mask]
            ink_diffs_all = inner_diff[ink_mask]
            p85_diff = float(np.percentile(ink_diffs_all, 85))
            core_ink_px = ink_pixels_all[ink_diffs_all >= p85_diff]
            raw_core_rgb = np.median(core_ink_px, axis=0) if len(core_ink_px) >= 3 else np.median(ink_pixels_all, axis=0)

            # Stroke width & bold estimation using median run-length (robust against serifs/noise)
            sub_mask = ink_mask[iy0:iy1, ix0:ix1]
            fill_density = float(np.mean(sub_mask))
            transitions = np.diff(np.pad(sub_mask.astype(np.int8), ((0, 0), (1, 1)), constant_values=0), axis=1)
            starts = np.where(transitions == 1)[1]
            ends = np.where(transitions == -1)[1]
            if len(starts) > 0 and len(starts) == len(ends):
                run_lengths = ends - starts
                med_stroke = float(np.median(run_lengths))
                avg_stroke = float(np.mean(run_lengths))
                eff_stroke = 0.6 * med_stroke + 0.4 * avg_stroke
            else:
                eff_stroke = 1.8

            stroke_ratio = eff_stroke / max(1.0, float(char_height))
            is_bold = bool(stroke_ratio > 0.155 or fill_density > 0.39)

            # Subtle anti-aliasing core compensation only for very thin strokes
            if eff_stroke < 2.2:
                aa_boost = 0.16
                compensated = raw_core_rgb + (raw_core_rgb - np.array(bg_rgb, dtype=np.float32)) * aa_boost
            else:
                compensated = raw_core_rgb
            ink_rgb = tuple(int(np.clip(round(v), 0, 255)) for v in compensated)

            # Detect horizontal alignment within the selected bounding box
            left_gap = float(ix0)
            right_gap = float(cw - ix1)
            slack = left_gap + right_gap
            if slack >= max(10.0, cw * 0.14):
                gap_diff = right_gap - left_gap
                if gap_diff > max(6.0, slack * 0.28):
                    detected_align = "left"
                elif -gap_diff > max(6.0, slack * 0.28):
                    detected_align = "right"
                else:
                    detected_align = "center"
        else:
            pad_h = max(2, int((y1 - y0) * 0.18))
            ink_rect = QRectF(x0 + 2, y0 + pad_h, max(10, (x1 - x0) - 4), max(12, (y1 - y0) - 2 * pad_h))
            char_height = int(ink_rect.height())
            bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]
            ink_rgb = (242, 242, 244) if bg_lum < 110 else (28, 30, 34)
            is_bold = False

        # Adaptive scan blur estimation
        blur_sigma = MaskProcessor._estimate_blur_sigma(crop, ink_mask, max_contrast, bg_std, has_pdf_hint)

        # Incorporate PDF metadata hints when available
        font_family = "Arial"
        if pdf_hint:
            mapped = MaskProcessor._map_pdf_font_to_candidate(
                pdf_hint.get("font", ""),
                is_serif=bool(pdf_hint.get("serif", False)),
                is_mono=bool(pdf_hint.get("mono", False)),
            )
            if mapped:
                font_family = mapped
            if "bold" in pdf_hint:
                is_bold = bool(pdf_hint["bold"])
            # For crisp digital PDFs, trust PDF span color if close to visual detection
            if blur_sigma <= 0.25 and "color_rgb" in pdf_hint:
                p_col = pdf_hint["color_rgb"]
                if isinstance(p_col, (tuple, list)) and len(p_col) == 3:
                    col_dist = float(np.linalg.norm(np.array(p_col, dtype=np.float32) - np.array(ink_rgb, dtype=np.float32)))
                    if col_dist < 75.0:
                        ink_rgb = tuple(int(c) for c in p_col)

        skew_angle = 0.0 if (has_pdf_hint and blur_sigma <= 0.15) else MaskProcessor._estimate_line_skew_angle_from_crop(sub_arr)
        sample_str = (pdf_hint.get("text", "") if pdf_hint else "").strip() or "0123456789"
        pixel_size = MaskProcessor.calibrate_font_pixel_size(font_family, is_bold, char_height, sample_str)
        font_index = CANDIDATE_FONTS.index(font_family) if font_family in CANDIDATE_FONTS else 0

        return {
            "select_rect": QRectF(x0, y0, x1 - x0, y1 - y0),
            "ink_rect": ink_rect,
            "orig_ink_strength": orig_ink_strength,
            "char_height": char_height,
            "pixel_size": pixel_size,
            "font_family": font_family,
            "font_index": font_index,
            "bold": is_bold,
            "underline": detected_underline,
            "stretch": 100,
            "stroke_delta": 0.0,
            "darkness": 0.0,
            "color": QColor(*ink_rgb),
            "ink_rgb": ink_rgb,
            "bg_rgb": bg_rgb,
            "bg_std": bg_std,
            "skew_angle": skew_angle,
            "blur_sigma": blur_sigma,
            "align": detected_align,
            "offset_x": 0.0,
            "offset_y": 0.0,
            "has_pdf_hint": has_pdf_hint,
        }

    @staticmethod
    def erase_region_smart(source_qimg: QImage, rect: QRectF, polygon: QPolygonF | None = None) -> QImage:
        if source_qimg is None or source_qimg.isNull():
            return QImage()
        w, h = source_qimg.width(), source_qimg.height()
        if w < 2 or h < 2:
            return source_qimg.copy()
        r = rect.normalized().toRect()
        x0 = max(0, min(w - 2, r.left()))
        y0 = max(0, min(h - 2, r.top()))
        x1 = max(x0 + 2, min(w, r.right() + 1))
        y1 = max(y0 + 2, min(h, r.bottom() + 1))

        cw, ch = x1 - x0, y1 - y0
        pad = 6
        ex0 = max(0, x0 - pad)
        ey0 = max(0, y0 - pad)
        ex1 = min(w, x1 + pad)
        ey1 = min(h, y1 + pad)
        ext_qimg = source_qimg.copy(ex0, ey0, ex1 - ex0, ey1 - ey0)
        ext_arr = MaskProcessor.qimage_to_numpy(ext_qimg)

        rx0, ry0 = x0 - ex0, y0 - ey0
        rx1, ry1 = rx0 + cw, ry0 + ch
        crop = ext_arr[ry0:ry1, rx0:rx1].astype(np.float32)

        bg_rgb, raw_bg_std = MaskProcessor._sample_background_stats(ext_arr, rx0, ry0, rx1, ry1)
        bg_med = np.array(bg_rgb, dtype=np.float32)
        bg_std = float(np.clip(raw_bg_std * 0.55, 0.3, 6.0))

        diff = np.linalg.norm(crop - bg_med.reshape((1, 1, 3)), axis=2)

        edge_protect = np.zeros((ch, cw), dtype=bool)
        if ch > 8 and cw > 8:
            for edge_slice in [
                (slice(0, 2), slice(None)),
                (slice(ch - 2, ch), slice(None)),
                (slice(None), slice(0, 2)),
                (slice(None), slice(cw - 2, cw)),
            ]:
                if np.mean(diff[edge_slice] > 30.0) > 0.75:
                    edge_protect[edge_slice] = True

        clean_patch = crop.copy()
        ink_pixels = (diff > 12.0) & (~edge_protect)

        if polygon is not None and not polygon.isEmpty() and polygon.count() >= 3:
            poly_mask_img = QImage(cw, ch, QImage.Format.Format_ARGB32_Premultiplied)
            poly_mask_img.fill(Qt.GlobalColor.transparent)
            pm_painter = QPainter(poly_mask_img)
            pm_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pm_painter.setPen(Qt.PenStyle.NoPen)
            pm_painter.setBrush(QColor(255, 255, 255, 255))
            local_poly = polygon.translated(-x0, -y0)
            pm_painter.drawPolygon(local_poly)
            pm_painter.end()
            ptr = poly_mask_img.bits()
            ptr.setsize(poly_mask_img.sizeInBytes())
            pm_arr = np.frombuffer(ptr, dtype=np.uint8).reshape((ch, poly_mask_img.bytesPerLine() // 4, 4))
            poly_inside = pm_arr[:, :cw, 3] > 32
            ink_pixels = ink_pixels & poly_inside

        ink_pil = Image.fromarray((ink_pixels.astype(np.uint8) * 255), mode="L")
        ink_dilated = ink_pil.filter(ImageFilter.MaxFilter(5))
        ink_feathered = ink_dilated.filter(ImageFilter.GaussianBlur(radius=1.6))
        alpha = (np.array(ink_feathered, dtype=np.float32) / 255.0)[:, :, np.newaxis]

        paper_base = crop.copy()
        paper_base[ink_pixels] = bg_med
        paper_smooth_pil = Image.fromarray(np.clip(paper_base, 0, 255).astype(np.uint8)).filter(
            ImageFilter.GaussianBlur(radius=max(3, min(12, min(cw, ch) // 3)))
        )
        paper_surface = np.array(paper_smooth_pil, dtype=np.float32)

        if bg_std > 0.3:
            rng = np.random.default_rng(seed=(x0 * 73856093 ^ y0 * 19349663) & 0xFFFFFFFF)
            noise = rng.normal(0.0, bg_std, size=(ch, cw, 3)).astype(np.float32)
            paper_surface = np.clip(paper_surface + noise, 0, 255)

        alpha[edge_protect] = 0.0
        blended_crop = clean_patch * (1.0 - alpha) + paper_surface * alpha
        patch_qimg = MaskProcessor.numpy_to_qimage(blended_crop)

        result = source_qimg.copy()
        painter = QPainter(result)
        painter.drawImage(x0, y0, patch_qimg)
        painter.end()
        return result

    @staticmethod
    def render_replacement(erased_qimg: QImage, new_text: str, style: dict) -> QImage:
        """
        אלגוריתם טשטוש סריקה אמיתי (Low-Res Box Downsample + JPEG Compression + Blocky Hybrid Upsample)
        מואץ לעבודה על תת-האזור הפעיל בלבד (ROI) למהירות תגובה מיידית (60+ FPS).
        """
        if erased_qimg is None or erased_qimg.isNull():
            return QImage()
        if not new_text or not new_text.strip():
            return erased_qimg.copy()

        text = new_text.strip()
        w, h = erased_qimg.width(), erased_qimg.height()

        font_family = style.get("font_family", "Arial")
        pixel_size = max(6, int(style.get("pixel_size", 20)))
        is_bold = bool(style.get("bold", False))
        is_underline = bool(style.get("underline", False))
        stretch = max(50, min(200, int(style.get("stretch", 100))))
        stroke_delta = float(style.get("stroke_delta", 0.0))
        darkness = float(style.get("darkness", 0.0))
        ink_rgb = style.get("ink_rgb", (28, 30, 34))
        bg_rgb = style.get("bg_rgb", (244, 244, 242))
        skew_angle = float(style.get("skew_angle", 0.0))
        blur_level = float(style.get("blur_sigma", 1.05))
        align = style.get("align", "center")
        offset_x = float(style.get("offset_x", 0.0))
        offset_y = float(style.get("offset_y", 0.0))

        ink_rect: QRectF = style.get("ink_rect", style.get("select_rect", QRectF(0, 0, 100, 30)))

        font = QFont(font_family)
        font.setPixelSize(pixel_size)
        font.setBold(is_bold)
        font.setStretch(stretch)

        fm = QFontMetrics(font)
        has_hebrew = bool(_RE_HEBREW.search(text))
        render_str = text if has_hebrew else ("\u200e" + text + "\u200e")

        trect = fm.tightBoundingRect(text)
        tw = max(1, trect.width())
        th = max(1, trect.height())

        if align == "right":
            target_left = ink_rect.right() - tw
        elif align == "left":
            target_left = ink_rect.left()
        else:
            target_left = ink_rect.center().x() - (tw / 2.0)

        target_top = ink_rect.center().y() - (th / 2.0)

        pad = max(28, pixel_size)
        lx0 = max(0, int(round(target_left + offset_x)) - pad)
        ly0 = max(0, int(round(target_top + offset_y)) - pad)
        lx1 = min(w, int(round(target_left + offset_x + tw)) + pad)
        ly1 = min(h, int(round(target_top + offset_y + th)) + pad)

        if lx1 <= lx0 or ly1 <= ly0:
            return erased_qimg.copy()

        lw, lh = lx1 - lx0, ly1 - ly0

        # 1. ציור האותיות על מסיכה מקומית
        mask_qimg = QImage(lw, lh, QImage.Format.Format_ARGB32_Premultiplied)
        mask_qimg.fill(Qt.GlobalColor.transparent)

        draw_x = (target_left - trect.left() + offset_x) - lx0
        draw_y = (target_top - trect.top() + offset_y) - ly0

        path = QPainterPath()
        path.addText(QPointF(draw_x, draw_y), font, render_str)
        if is_underline:
            ul_y = draw_y + max(2.0, float(fm.underlinePos()))
            ul_thick = max(1.25, float(fm.lineWidth()) + max(0.0, stroke_delta * 0.8))
            path.addRect(QRectF((target_left + offset_x) - lx0, ul_y, float(tw), ul_thick))

        p = QPainter(mask_qimg)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if abs(skew_angle) > 0.05:
            cx, cy = lw / 2.0, lh / 2.0
            p.translate(cx, cy)
            p.rotate(skew_angle)
            p.translate(-cx, -cy)

        p.setBrush(QBrush(QColor(255, 255, 255, 255)))
        if stroke_delta > 0.05:
            pen = QPen(
                QColor(255, 255, 255, 255),
                stroke_delta * 2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin
            )
            p.setPen(pen)
        else:
            p.setPen(Qt.PenStyle.NoPen)

        p.drawPath(path)
        p.end()

        ptr = mask_qimg.bits()
        ptr.setsize(mask_qimg.sizeInBytes())
        raw_arr = np.frombuffer(ptr, dtype=np.uint8).reshape((lh, mask_qimg.bytesPerLine() // 4, 4))
        alpha_np = raw_arr[:, :lw, 3].astype(np.float32) / 255.0

        if stroke_delta < -0.05:
            gamma = 1.0 + abs(stroke_delta) * 1.3
            alpha_np = np.power(alpha_np, gamma)

        # 2. חילוץ תת-האזור בלבד מתמונת הרקע (חוסך 99% מזמן ההמרה ל-NumPy!)
        patch_source = erased_qimg.copy(lx0, ly0, lw, lh)
        bg_patch = MaskProcessor.qimage_to_numpy(patch_source).astype(np.float32)

        dark_vec = np.array(ink_rgb, dtype=np.float32).reshape((1, 1, 3))
        bg_vec = np.array(bg_rgb, dtype=np.float32).reshape((1, 1, 3))

        if darkness > 0:
            factor = min(1.0, darkness / 85.0)
            dark_vec = dark_vec * (1.0 - factor)
        elif darkness < 0:
            factor = min(0.92, abs(darkness) / 85.0)
            dark_vec = dark_vec * (1.0 - factor) + bg_vec * factor

        rng = np.random.default_rng(seed=(lx0 * 2654435761 ^ ly0 * 1597334677) & 0xFFFFFFFF)
        if blur_level > 0.08:
            toner_sigma = min(0.10, 0.03 + blur_level * 0.07)
            toner_var = rng.normal(1.0, toner_sigma, size=(lh, lw, 1)).astype(np.float32)
            a_3d = np.clip(alpha_np[:, :, np.newaxis] * toner_var, 0.0, 1.0)
        else:
            a_3d = np.clip(alpha_np[:, :, np.newaxis], 0.0, 1.0)

        pre_scan_patch = bg_patch * (1.0 - a_3d) + dark_vec * a_3d
        pre_scan_pil = Image.fromarray(np.clip(pre_scan_patch, 0, 255).astype(np.uint8))

        # 3. אלגוריתם הטשטוש והפיקסלציה של הסורק
        if blur_level > 0.08:
            downsample_scale = 1.0 + blur_level * 1.05
            low_w = max(8, int(round(lw / downsample_scale)))
            low_h = max(6, int(round(lh / downsample_scale)))

            low_pil = pre_scan_pil.resize((low_w, low_h), Image.Resampling.BOX)

            sensor_sigma = 0.35 + blur_level * 0.22
            low_pil = low_pil.filter(ImageFilter.GaussianBlur(radius=sensor_sigma))

            low_np = np.asarray(low_pil, dtype=np.float32)
            noise_amp = 2.0 + blur_level * 3.2
            sensor_noise = rng.normal(0.0, noise_amp, size=(low_h, low_w, 1)).astype(np.float32)
            low_np = np.clip(low_np + sensor_noise, 0, 255)
            low_pil = Image.fromarray(low_np.astype(np.uint8))

            jpeg_q = int(np.clip(68 - blur_level * 24, 24, 72))
            with io.BytesIO() as j_buf:
                low_pil.save(j_buf, format="JPEG", quality=jpeg_q)
                j_buf.seek(0)
                with Image.open(j_buf) as opened_jpeg:
                    low_jpeg_pil = opened_jpeg.convert("RGB")

            up_bil = low_jpeg_pil.resize((lw, lh), Image.Resampling.BILINEAR)
            up_near = low_jpeg_pil.resize((lw, lh), Image.Resampling.NEAREST)
            blocky_weight = float(np.clip(0.22 + blur_level * 0.14, 0.15, 0.48))
            scanned_pil = Image.blend(up_bil, up_near, blocky_weight)
            scanned_np = np.asarray(scanned_pil, dtype=np.float32)
        else:
            scanned_np = np.asarray(pre_scan_pil, dtype=np.float32)

        inf_pil = Image.fromarray(np.clip(alpha_np * 255.0, 0, 255).astype(np.uint8), mode="L")
        inf_mask_pil = inf_pil.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(radius=2.5))
        inf_alpha = np.clip((np.asarray(inf_mask_pil, dtype=np.float32) / 255.0) * 1.6, 0.0, 1.0)[:, :, np.newaxis]

        final_patch = bg_patch * (1.0 - inf_alpha) + scanned_np * inf_alpha
        final_patch_qimg = MaskProcessor.numpy_to_qimage(final_patch)

        result = erased_qimg.copy()
        painter = QPainter(result)
        painter.drawImage(lx0, ly0, final_patch_qimg)
        painter.end()
        return result

    @staticmethod
    def extract_transparent_stamp(src_qimg: QImage) -> QImage:
        """
        מסיר אוטומטית רקע לבן/אפור בהיר מתמונת חתימה או חותמת, שומר על צבעי הדיו המקוריים (שחור, כחול, אדום וכו')
        וחותך שוליים ריקים (Auto-Trim) להטמעה נקייה על המסמך.
        """
        if src_qimg is None or src_qimg.isNull():
            return QImage()

        rgba_img = src_qimg.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = rgba_img.width(), rgba_img.height()
        if w < 2 or h < 2:
            return rgba_img.copy()

        bpl = rgba_img.bytesPerLine()
        ptr = rgba_img.bits()
        ptr.setsize(h * bpl)
        raw = np.frombuffer(ptr, dtype=np.uint8).reshape((h, bpl))
        arr = raw[:, :w * 4].reshape((h, w, 4)).astype(np.float32).copy()

        orig_alpha = arr[:, :, 3]
        # Check if image already has meaningful transparency (e.g., drawn signature or transparent PNG)
        has_real_alpha = bool(np.mean(orig_alpha < 20) > 0.15)

        if not has_real_alpha:
            rgb = arr[:, :, :3]
            # Sample border pixels to detect paper background color accurately
            border_px = np.concatenate([
                rgb[0, :, :],
                rgb[-1, :, :],
                rgb[:, 0, :],
                rgb[:, -1, :],
            ], axis=0)
            bg_med = np.median(border_px, axis=0)
            bg_lum = float(0.299 * bg_med[0] + 0.587 * bg_med[1] + 0.114 * bg_med[2])

            # Only knock out background if it's light/neutral paper
            if bg_lum > 150.0:
                diff = np.linalg.norm(rgb - bg_med.reshape(1, 1, 3), axis=2)
                max_diff = max(45.0, float(np.percentile(diff, 99.5)))
                low_cut = max(18.0, min(42.0, max_diff * 0.16))
                high_cut = max(low_cut + 28.0, min(115.0, max_diff * 0.52))
                new_alpha = np.clip((diff - low_cut) / (high_cut - low_cut), 0.0, 1.0) * 255.0
                # Slight un-premultiplication of light paper halo on semi-transparent edges
                a_norm = (new_alpha / 255.0)[:, :, np.newaxis]
                safe_a = np.maximum(a_norm, 0.25)
                dehalo = bg_med.reshape(1, 1, 3) + (rgb - bg_med.reshape(1, 1, 3)) / safe_a
                blend = np.clip((0.85 - a_norm) / 0.6, 0.0, 1.0)
                arr[:, :, :3] = np.clip(rgb * (1.0 - blend * 0.45) + np.clip(dehalo, 0, 255) * (blend * 0.45), 0, 255)
                arr[:, :, 3] = np.minimum(orig_alpha, new_alpha)

        # Auto-trim empty transparent margins
        alpha_mask = arr[:, :, 3] >= 16
        rows = np.where(np.any(alpha_mask, axis=1))[0]
        cols = np.where(np.any(alpha_mask, axis=0))[0]
        if len(rows) >= 2 and len(cols) >= 2:
            pad = 4
            y0 = max(0, int(rows[0]) - pad)
            y1 = min(h, int(rows[-1]) + 1 + pad)
            x0 = max(0, int(cols[0]) - pad)
            x1 = min(w, int(cols[-1]) + 1 + pad)
            arr = arr[y0:y1, x0:x1]

        out_u8 = np.ascontiguousarray(np.clip(arr, 0, 255).astype(np.uint8))
        oh, ow, _ = out_u8.shape
        out_qimg = QImage(out_u8.data, ow, oh, ow * 4, QImage.Format.Format_RGBA8888)
        return out_qimg.copy()

    @staticmethod
    def render_stamp_overlay(base_qimg: QImage, stamp_rgba: QImage, style: dict) -> QImage:
        """
        מטמיע חתימה או חותמת שקופה על גבי העמוד עם שליטה בגודל, זווית, כהות וסינתזת סריקה טבעית.
        """
        if base_qimg is None or base_qimg.isNull() or stamp_rgba is None or stamp_rgba.isNull():
            return base_qimg.copy() if base_qimg is not None else QImage()

        w, h = base_qimg.width(), base_qimg.height()
        ink_rect: QRectF = style.get("ink_rect", style.get("select_rect", QRectF(w * 0.35, h * 0.4, 240, 100)))
        offset_x = float(style.get("offset_x", 0.0))
        offset_y = float(style.get("offset_y", 0.0))
        skew_angle = float(style.get("skew_angle", 0.0))
        darkness = float(style.get("darkness", 0.0))
        blur_level = float(style.get("blur_sigma", 0.45))

        # Map pixel_size slider (6..120) smoothly to target stamp height
        base_stamp_h = float(style.get("base_stamp_height", max(40.0, ink_rect.height())))
        size_val = max(6.0, float(style.get("pixel_size", 40)))
        target_h = max(16, int(round(base_stamp_h * (size_val / 40.0))))
        aspect = stamp_rgba.width() / max(1.0, float(stamp_rgba.height()))
        target_w = max(16, int(round(target_h * aspect)))

        scaled_stamp = stamp_rgba.scaled(
            target_w, target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGBA8888)
        tw, th = scaled_stamp.width(), scaled_stamp.height()

        cx = ink_rect.center().x() + offset_x
        cy = ink_rect.center().y() + offset_y
        pad = max(24, int(round(max(tw, th) * 0.35)))

        lx0 = max(0, int(round(cx - tw / 2.0)) - pad)
        ly0 = max(0, int(round(cy - th / 2.0)) - pad)
        lx1 = min(w, int(round(cx + tw / 2.0)) + pad)
        ly1 = min(h, int(round(cy + th / 2.0)) + pad)
        if lx1 <= lx0 or ly1 <= ly0:
            return base_qimg.copy()

        lw, lh = lx1 - lx0, ly1 - ly0
        canvas = QImage(lw, lh, QImage.Format.Format_RGBA8888)
        canvas.fill(Qt.GlobalColor.transparent)

        p = QPainter(canvas)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        local_cx = cx - lx0
        local_cy = cy - ly0
        p.translate(local_cx, local_cy)
        if abs(skew_angle) > 0.05:
            p.rotate(skew_angle)
        p.drawImage(QRectF(-tw / 2.0, -th / 2.0, tw, th), scaled_stamp)
        p.end()

        bpl = canvas.bytesPerLine()
        ptr = canvas.bits()
        ptr.setsize(lh * bpl)
        st_arr = np.frombuffer(ptr, dtype=np.uint8).reshape((lh, bpl))[:, :lw * 4].reshape((lh, lw, 4)).astype(np.float32)

        st_rgb = st_arr[:, :, :3]
        st_alpha = st_arr[:, :, 3:4] / 255.0

        patch_src = base_qimg.copy(lx0, ly0, lw, lh)
        bg_patch = MaskProcessor.qimage_to_numpy(patch_src).astype(np.float32)

        # Apply darkness / opacity tone adjustment
        if darkness > 0:
            factor = min(0.85, darkness / 90.0)
            st_rgb = st_rgb * (1.0 - factor)
            st_alpha = np.clip(st_alpha * (1.0 + factor * 0.5), 0.0, 1.0)
        elif darkness < 0:
            factor = min(0.85, abs(darkness) / 90.0)
            st_alpha = st_alpha * (1.0 - factor)

        # Natural ink blend (mix of normal alpha + multiply so paper texture shows through gently)
        mul_rgb = (bg_patch * st_rgb) / 255.0
        ink_blend = st_rgb * 0.55 + mul_rgb * 0.45
        composed = bg_patch * (1.0 - st_alpha) + ink_blend * st_alpha

        if blur_level > 0.10:
            pil_c = Image.fromarray(np.clip(composed, 0, 255).astype(np.uint8))
            pil_c = pil_c.filter(ImageFilter.GaussianBlur(radius=min(1.6, blur_level * 0.55)))
            blurred_np = np.asarray(pil_c, dtype=np.float32)
            # Only apply scan blur inside stamp influence region
            inf = np.clip(st_alpha * 1.4, 0.0, 1.0)
            composed = bg_patch * (1.0 - inf) + blurred_np * inf

        final_patch_qimg = MaskProcessor.numpy_to_qimage(composed)
        result = base_qimg.copy()
        painter = QPainter(result)
        painter.drawImage(lx0, ly0, final_patch_qimg)
        painter.end()
        return result
