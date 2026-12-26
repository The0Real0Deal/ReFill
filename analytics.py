"""
מנוע אנליטיקה מלא ומקיף עבור ReFill מבוסס PostHog:
- פועל ברקע באופן אסינכרוני לחלוטין (Non-Blocking Background Thread) כך שלעולם לא מאט את ממשק המשתמש.
- מזהה משתמשים באופן עקבי (Persistent distinct_id) ומגדיר אוטומטית תכונות משתמש וקבוצות משתמשים (Cohorts: משתמשים חדשים, משתמשים חוזרים, Power Users, שפת ממשק, גרסת תוכנה, מערכת הפעלה).
- עוקב אחר כל פעולות המשתמש: פתיחת התוכנה, משך סשן, פתיחת מסמכים (PDF/תמונה ומספר עמודים), בחירת כלי סימון (מלבן/לאסו/מצולע), החלפת טקסט, ניקוי אזור, כוונון סליידרים וקו תחתון, אישור/ביטול עריכה, Undo/Redo, שמירת מסמכים, החלפת שפה, עדכוני גרסה ותקלות.
"""

import os
import re
import sys
import uuid
import time
import json
import queue
import platform
import threading
from datetime import datetime, timezone
from proxy_client import get_device_id, post_proxy

_RE_DIGIT = re.compile(r"\d")
_RE_HEBREW = re.compile(r"[\u0590-\u05FF]")
_RE_LATIN = re.compile(r"[A-Za-z]")


def _analytics_state_path() -> str:
    app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(app_data, "ReFill")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "analytics_state.json")


class PostHogAnalytics:
    """מנהל אנליטיקה אסינכרוני מול PostHog REST API (/capture/)."""

    def __init__(self, app_version: str = "2.0.0"):
        self.app_version = app_version
        self.state_path = _analytics_state_path()
        self.state = self._load_or_init_state()

        self.distinct_id: str = self.state["distinct_id"]
        self.session_id: str = str(uuid.uuid4())
        self.session_start_ts: float = time.time()

        # מונים לסשן הנוכחי
        self.session_docs_opened: int = 0
        self.session_edits_confirmed: int = 0
        self.session_areas_cleared: int = 0
        self.session_saves: int = 0
        self.session_undos: int = 0
        self.current_lang: str = self.state.get("last_language", "he")

        # עדכון מספר הסשנים הכולל של המשתמש
        self.state["total_sessions"] = int(self.state.get("total_sessions", 0)) + 1
        self.state["last_seen_at"] = datetime.now(timezone.utc).isoformat()
        self.state["last_version"] = self.app_version
        self._save_state()

        self._queue: queue.Queue = queue.Queue(maxsize=500)
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._background_sender, name="ReFillPostHogWorker", daemon=True)
        self._worker.start()

    def _load_or_init_state(self) -> dict:
        now_utc = datetime.now(timezone.utc)
        iso_now = now_utc.isoformat()
        cohort_month = now_utc.strftime("%Y-%m")
        cohort_week = now_utc.strftime("%Y-W%W")

        default_state = {
            "distinct_id": f"refill_{uuid.uuid4().hex[:16]}",
            "first_seen_at": iso_now,
            "first_version": self.app_version,
            "install_cohort_month": cohort_month,
            "install_cohort_week": cohort_week,
            "total_sessions": 0,
            "total_documents_opened": 0,
            "total_text_generations": 0,
            "total_edits_confirmed": 0,
            "total_areas_cleared": 0,
            "total_documents_saved": 0,
            "last_language": "he",
        }
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict) and loaded.get("distinct_id"):
                        default_state.update(loaded)
                        return default_state
        except Exception:
            pass
        return default_state

    def _save_state(self):
        try:
            tmp_path = f"{self.state_path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.state_path)
        except Exception:
            pass

    def _compute_user_tier(self) -> str:
        """מחשב את קבוצת המשתמש (User Segment / Cohort) לפי היקף הפעילות שלו."""
        total_edits = int(self.state.get("total_edits_confirmed", 0)) + int(self.state.get("total_areas_cleared", 0))
        total_sessions = int(self.state.get("total_sessions", 1))
        if total_edits >= 15:
            return "power_user"
        if total_edits >= 3 or total_sessions >= 3:
            return "regular_user"
        if total_sessions == 1 and total_edits == 0:
            return "new_user"
        return "casual_user"

    def _base_person_properties(self) -> dict:
        """תכונות קבועות ודינמיות של המשתמש ($set) עבור פילוח קבוצות משתמשים ב-PostHog."""
        return {
            "app_name": "ReFill",
            "app_version": self.app_version,
            "user_tier": self._compute_user_tier(),
            "ui_language": self.current_lang,
            "os_name": platform.system(),
            "os_release": platform.release(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "is_packaged_exe": bool(getattr(sys, "frozen", False)),
            "total_sessions": self.state.get("total_sessions", 1),
            "total_documents_opened": self.state.get("total_documents_opened", 0),
            "total_text_generations": self.state.get("total_text_generations", 0),
            "total_edits_confirmed": self.state.get("total_edits_confirmed", 0),
            "total_areas_cleared": self.state.get("total_areas_cleared", 0),
            "total_documents_saved": self.state.get("total_documents_saved", 0),
            "install_cohort_month": self.state.get("install_cohort_month", ""),
            "install_cohort_week": self.state.get("install_cohort_week", ""),
        }

    def _person_set_once_properties(self) -> dict:
        return {
            "first_seen_at": self.state.get("first_seen_at", ""),
            "first_version": self.state.get("first_version", self.app_version),
            "install_cohort_month": self.state.get("install_cohort_month", ""),
            "install_cohort_week": self.state.get("install_cohort_week", ""),
        }

    def capture(self, event_name: str, properties: dict | None = None):
        """שולח אירוע אנליטיקה ברקע דרך שרת ה-Proxy המאובטח."""
        props = {
            "$session_id": self.session_id,
            "$lib": "refill-desktop-python",
            "$lib_version": self.app_version,
            "$os": platform.system(),
            "$os_version": platform.release(),
            "app_version": self.app_version,
            "ui_language": self.current_lang,
            "user_tier": self._compute_user_tier(),
            "session_number": self.state.get("total_sessions", 1),
            "is_packaged_exe": bool(getattr(sys, "frozen", False)),
            "$set": self._base_person_properties(),
            "$set_once": self._person_set_once_properties(),
        }
        if properties:
            props.update(properties)

        payload = {
            "event": event_name,
            "distinct_id": self.distinct_id,
            "properties": props,
        }
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            pass

    def identify_user(self, extra_props: dict | None = None):
        """שולח אירוע $identify ל-PostHog לעדכון פרופיל המשתמש וקבוצות המשתמשים."""
        set_props = self._base_person_properties()
        if extra_props:
            set_props.update(extra_props)
        self.capture("$identify", {"$set": set_props, "$set_once": self._person_set_once_properties()})

    # ── עוזרי דיווח ייעודיים לפעולות ב-ReFill ──

    def track_app_started(self, language: str, screen_width: int = 0, screen_height: int = 0):
        self.current_lang = language
        self.state["last_language"] = language
        self._save_state()
        self.identify_user({
            "screen_width": screen_width,
            "screen_height": screen_height,
            "$screen_width": screen_width,
            "$screen_height": screen_height,
        })
        self.capture("app_started", {
            "$screen_width": screen_width,
            "$screen_height": screen_height,
            "is_first_session": self.state.get("total_sessions", 1) == 1,
        })

    def track_document_opened(self, file_path: str, is_pdf: bool, page_count: int):
        self.session_docs_opened += 1
        self.state["total_documents_opened"] = int(self.state.get("total_documents_opened", 0)) + 1
        self._save_state()
        ext = os.path.splitext(file_path)[1].lower().lstrip(".")
        self.capture("document_opened", {
            "document_type": "pdf" if is_pdf else "image",
            "file_extension": ext or ("pdf" if is_pdf else "img"),
            "page_count": page_count,
            "is_multi_page": page_count > 1,
        })

    def track_selection_mode_changed(self, mode: str):
        self.capture("selection_mode_changed", {
            "selection_mode": mode,
        })

    def track_region_selected(self, mode: str, width: float, height: float, style: dict | None = None):
        props = {
            "selection_mode": mode,
            "selection_width_px": int(round(width)),
            "selection_height_px": int(round(height)),
            "selection_area_px": int(round(width * height)),
        }
        if style:
            props["detected_font"] = style.get("font_family", "Arial")
            props["detected_pixel_size"] = int(style.get("pixel_size", 20))
            props["detected_bold"] = bool(style.get("bold", False))
        self.capture("region_selected", props)

    def track_text_generated(self, mode: str, text: str, style: dict | None = None):
        self.state["total_text_generations"] = int(self.state.get("total_text_generations", 0)) + 1
        self._save_state()

        clean = (text or "").strip()
        has_digits = bool(_RE_DIGIT.search(clean))
        has_hebrew = bool(_RE_HEBREW.search(clean))
        has_latin = bool(_RE_LATIN.search(clean))
        if has_digits and not (has_hebrew or has_latin):
            content_kind = "numeric_or_amount"
        elif has_hebrew:
            content_kind = "hebrew_text"
        elif has_latin:
            content_kind = "english_text"
        else:
            content_kind = "mixed_or_symbols"

        props = {
            "selection_mode": mode,
            "text_length": len(clean),
            "content_type": content_kind,
            "has_digits": has_digits,
            "has_hebrew": has_hebrew,
        }
        if style:
            props["matched_font"] = style.get("font_family", "Arial")
            props["pixel_size"] = int(style.get("pixel_size", 20))
            props["is_bold"] = bool(style.get("bold", False))
        self.capture("text_generated", props)

    def track_area_cleared(self, mode: str, width: float, height: float):
        self.session_areas_cleared += 1
        self.state["total_areas_cleared"] = int(self.state.get("total_areas_cleared", 0)) + 1
        self._save_state()
        self.capture("area_cleared", {
            "selection_mode": mode,
            "selection_width_px": int(round(width)),
            "selection_height_px": int(round(height)),
        })

    def track_edit_confirmed(self, mode: str, style: dict | None = None):
        self.session_edits_confirmed += 1
        self.state["total_edits_confirmed"] = int(self.state.get("total_edits_confirmed", 0)) + 1
        self._save_state()
        props = {
            "selection_mode": mode,
        }
        if style:
            props["final_font"] = style.get("font_family", "Arial")
            props["final_pixel_size"] = int(style.get("pixel_size", 20))
            props["underline_enabled"] = bool(style.get("underline", False))
            props["blur_sigma"] = round(float(style.get("blur_sigma", 1.05)), 2)
            props["skew_angle"] = round(float(style.get("skew_angle", 0.0)), 1)
            props["darkness"] = round(float(style.get("darkness", 0.0)), 1)
            props["stroke_delta"] = round(float(style.get("stroke_delta", 0.0)), 2)
            props["stretch"] = int(style.get("stretch", 100))
            props["was_repositioned"] = bool(
                abs(float(style.get("offset_x", 0.0))) > 0.5 or abs(float(style.get("offset_y", 0.0))) > 0.5
            )
        self.capture("edit_confirmed", props)

    def track_edit_canceled(self, stage: str, mode: str):
        self.capture("edit_canceled", {
            "stage": stage,
            "selection_mode": mode,
        })

    def track_undo(self):
        self.session_undos += 1
        self.capture("undo_triggered", {"session_undos": self.session_undos})

    def track_redo(self):
        self.capture("redo_triggered")

    def track_document_saved(self, dest_path: str, page_count: int, edited_pages: int):
        self.session_saves += 1
        self.state["total_documents_saved"] = int(self.state.get("total_documents_saved", 0)) + 1
        self._save_state()
        ext = os.path.splitext(dest_path)[1].lower().lstrip(".")
        self.capture("document_saved", {
            "output_format": ext or "unknown",
            "page_count": page_count,
            "edited_pages_count": edited_pages,
        })

    def track_language_changed(self, new_lang: str):
        old_lang = self.current_lang
        self.current_lang = new_lang
        self.state["last_language"] = new_lang
        self._save_state()
        self.capture("language_changed", {
            "from_language": old_lang,
            "to_language": new_lang,
        })

    def track_error(self, context: str, error_msg: str):
        self.capture("app_error", {
            "context": context,
            "error_message": str(error_msg)[:300],
        })

    def flush_and_close(self):
        """שולח אירוע סיום סשן (app_closed) וממתין עד 1.5 שניות לריקון התור."""
        duration_sec = round(time.time() - self.session_start_ts, 1)
        self.capture("app_closed", {
            "session_duration_sec": duration_sec,
            "session_documents_opened": self.session_docs_opened,
            "session_edits_confirmed": self.session_edits_confirmed,
            "session_areas_cleared": self.session_areas_cleared,
            "session_saves": self.session_saves,
            "session_undos": self.session_undos,
        })
        self._stop_event.set()
        self._worker.join(timeout=1.5)

    def _background_sender(self):
        while not self._stop_event.is_set() or not self._queue.empty():
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            resp = None
            try:
                item["distinct_id"] = get_device_id()
                resp = post_proxy(
                    "/api/analytics",
                    item,
                    timeout=4.0,
                    app_version=self.app_version,
                )
            except Exception:
                pass
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass
                self._queue.task_done()
