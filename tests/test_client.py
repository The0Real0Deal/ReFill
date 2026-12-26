"""
Automated Verification Suite for ReFill Desktop Client Security, Offline Gating,
Crop Compression, Paywall UX, and Secret Hygiene.
"""

from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

if os.name != "nt":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PyQt6.QtCore import QRectF  # noqa: E402
from PyQt6.QtGui import QColor, QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import huggingface_worker  # noqa: E402
import license_manager  # noqa: E402
import proxy_client  # noqa: E402
from trial_dialog import TrialEndedDialog  # noqa: E402

_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        app = _QAPP
    return app


class TestReFillClientSecurityAndUX(unittest.TestCase):
    def tearDown(self):
        proxy_client.register_license_provider(None)

    def test_frozen_build_ignores_proxy_env_override(self):
        with patch.object(sys, "frozen", True, create=True), patch.dict(
            os.environ, {"REFILL_PROXY_URL": "none"}, clear=False
        ):
            self.assertEqual(
                proxy_client.resolve_proxy_base_url(),
                proxy_client.DEFAULT_PROXY_URL.rstrip("/"),
            )

        with patch.object(sys, "frozen", True, create=True), patch.dict(
            os.environ, {"REFILL_PROXY_URL": "https://evil.example.com"}, clear=False
        ):
            self.assertEqual(
                proxy_client.resolve_proxy_base_url(),
                proxy_client.DEFAULT_PROXY_URL.rstrip("/"),
            )

    def test_non_frozen_explicit_env_override_works_for_tests(self):
        self.assertEqual(
            proxy_client.resolve_proxy_base_url({"REFILL_PROXY_URL": "none"}),
            "",
        )
        self.assertEqual(
            proxy_client.resolve_proxy_base_url({"REFILL_PROXY_URL": "http://127.0.0.1:3000/"}),
            "http://127.0.0.1:3000",
        )

    def test_free_trial_offline_erase_fails_closed(self):
        proxy_client.register_license_provider(lambda: ("", ""))
        with (
            patch.object(proxy_client, "is_backend_configured", return_value=True),
            patch.object(proxy_client, "post_ai_proxy", return_value=None),
            self.assertRaises(proxy_client.ProxyUnavailableError),
        ):
            proxy_client.consume_erase_edit()

        worker = huggingface_worker.QuotaEraseWorker()
        allowed_events = []
        net_errors = []
        worker.allowed.connect(allowed_events.append)
        worker.network_error.connect(net_errors.append)

        with patch.object(
            huggingface_worker,
            "consume_erase_edit",
            side_effect=proxy_client.ProxyUnavailableError("NETWORK_REQUIRED"),
        ):
            worker.run()

        self.assertEqual(allowed_events, [])
        self.assertEqual(net_errors, ["NETWORK_REQUIRED"])

    def test_free_trial_offline_inpaint_fails_closed(self):
        _ensure_qapp()
        proxy_client.register_license_provider(lambda: ("", ""))

        img = QImage(320, 120, QImage.Format.Format_RGBA8888)
        img.fill(QColor(255, 255, 255, 255))

        worker = huggingface_worker.HuggingFaceInpaintWorker(
            source_qimage=img,
            select_rect=QRectF(40, 30, 120, 40),
            new_text="1234",
        )
        finished_events = []
        net_errors = []
        worker.finished.connect(lambda *args: finished_events.append(args))
        worker.network_error.connect(net_errors.append)

        with patch.object(huggingface_worker, "is_backend_configured", return_value=True), patch.object(
            huggingface_worker, "post_ai_proxy", return_value=None
        ):
            worker.run()

        self.assertEqual(finished_events, [])
        self.assertEqual(net_errors, ["NETWORK_REQUIRED"])

    def test_empty_text_inpaint_does_not_bypass_quota(self):
        _ensure_qapp()
        proxy_client.register_license_provider(lambda: ("", ""))
        img = QImage(200, 100, QImage.Format.Format_RGBA8888)
        img.fill(QColor(255, 255, 255, 255))

        worker = huggingface_worker.HuggingFaceInpaintWorker(
            source_qimage=img,
            select_rect=QRectF(20, 20, 80, 30),
            new_text="   ",
        )
        finished_events = []
        errors = []
        worker.finished.connect(lambda *args: finished_events.append(args))
        worker.error.connect(errors.append)
        worker.run()

        self.assertEqual(finished_events, [])
        self.assertEqual(errors, ["INVALID_IMAGE"])

    def test_pro_licensed_offline_grace_allows_erase_and_inpaint(self):
        _ensure_qapp()
        proxy_client.register_license_provider(lambda: ("REFILL-VALID-TEST", "act_123"))

        with patch.object(proxy_client, "is_backend_configured", return_value=True), patch.object(
            proxy_client, "post_ai_proxy", return_value=None
        ):
            ok, status = proxy_client.consume_erase_edit()
            self.assertFalse(ok)
            self.assertIsNone(status)

        img = QImage(320, 120, QImage.Format.Format_RGBA8888)
        img.fill(QColor(255, 255, 255, 255))
        worker = huggingface_worker.HuggingFaceInpaintWorker(
            source_qimage=img,
            select_rect=QRectF(40, 30, 120, 40),
            new_text="500",
        )
        finished_events = []
        net_errors = []
        worker.finished.connect(lambda *args: finished_events.append(args))
        worker.network_error.connect(net_errors.append)

        with patch.object(huggingface_worker, "is_backend_configured", return_value=True), patch.object(
            huggingface_worker, "post_ai_proxy", return_value=None
        ):
            worker.run()

        self.assertEqual(net_errors, [])
        self.assertEqual(len(finished_events), 1)

    def test_oversized_crop_is_downscaled_and_compressed(self):
        _ensure_qapp()
        proxy_client.register_license_provider(lambda: ("", ""))

        # Build a noisy 2400x2400 image that would blow past 1.6M base64 chars as raw PNG
        raw_bytes = os.urandom(2400 * 2400 * 4)
        noisy = QImage(raw_bytes, 2400, 2400, 2400 * 4, QImage.Format.Format_RGBA8888).copy()

        worker = huggingface_worker.HuggingFaceInpaintWorker(
            source_qimage=noisy,
            select_rect=QRectF(100, 100, 2200, 2200),
            new_text="999",
        )

        captured_payloads = []

        def fake_post(path, payload, timeout=10.0, extra_headers=None):
            captured_payloads.append((path, payload))
            resp = MagicMock()
            resp.status_code = 200
            resp.content = b'{"result":{"orig_text":"100","font_family":"Arial","bold":false}}'
            resp.headers = {"X-Trial-Remaining": "11", "X-Quota-Limit": "12", "X-License-Active": "false"}
            resp.json.return_value = {"result": {"orig_text": "100", "font_family": "Arial", "bold": False}}
            resp.close = MagicMock()
            return resp

        with patch.object(huggingface_worker, "post_ai_proxy", side_effect=fake_post):
            vis, quota = worker._analyze_with_proxy_vision(QRectF(100, 100, 2200, 2200))

        self.assertEqual(len(captured_payloads), 1)
        path, payload = captured_payloads[0]
        self.assertEqual(path, "/api/edit")
        self.assertIn(payload["mime_type"], ("image/png", "image/jpeg"))
        self.assertLessEqual(len(payload["image_b64"]), 1_600_000)
        self.assertIsNotNone(vis)
        self.assertEqual(quota.remaining, 11)

    def test_trial_dialog_he_en_light_dark_and_paste_button(self):
        _ensure_qapp()
        mgr = license_manager.LicenseManager(license_file_path=str(ROOT_DIR / "tests" / "_tmp_lic.dat"))
        for lang in ("he", "en"):
            for theme in ("light", "dark"):
                dlg = TrialEndedDialog(
                    license_manager=mgr,
                    lang=lang,
                    theme=theme,
                    used=12,
                    limit=12,
                )
                self.assertTrue(hasattr(dlg, "btn_paste"))
                self.assertTrue(hasattr(dlg, "steps_card"))
                self.assertNotIn("חבילת", dlg.lbl_body.text())
                self.assertNotIn("credit pack", dlg.lbl_body.text().lower())
                dlg.close()
                dlg.deleteLater()

        url = proxy_client.build_purchase_url(license_manager.PURCHASE_URL, device_id="abc12345")
        self.assertIn("device_id=abc12345", url)
        self.assertTrue(url.endswith("#pricing"))

        url_en = proxy_client.build_purchase_url(
            license_manager.PURCHASE_URL, device_id="abc12345", lang="en"
        )
        self.assertIn("device_id=abc12345", url_en)
        self.assertIn("lang=en", url_en)
        self.assertTrue(url_en.endswith("#pricing"))

    def test_clean_license_key_strips_rtl_and_zero_width_marks(self):
        dirty = '  "\u200f\u202aREFILL-ABCD-1234\u202c\u200b\ufeff" \n'
        self.assertEqual(license_manager.clean_license_key(dirty), "REFILL-ABCD-1234")
        self.assertEqual(license_manager.clean_license_key(""), "")
        self.assertEqual(license_manager.clean_license_key(None), "")

    def test_restore_cached_session_clock_skew_and_grace_window(self):
        import time

        mgr = license_manager.LicenseManager(license_file_path=str(ROOT_DIR / "tests" / "_tmp_skew.dat"))
        now = time.time()

        # Benign 2-minute NTP backward skew should restore cleanly
        with patch.object(
            mgr,
            "load_record",
            return_value=license_manager.LicenseRecord("REFILL-TEST", "act_1", now + 120),
        ):
            self.assertIsNotNone(mgr.restore_cached_session())
            self.assertTrue(mgr.has_valid_session())

        mgr.invalidate_session()

        # Malicious 1-hour future clock tampering must NOT restore
        with patch.object(
            mgr,
            "load_record",
            return_value=license_manager.LicenseRecord("REFILL-TEST", "act_1", now + 3600),
        ):
            self.assertIsNone(mgr.restore_cached_session())
            self.assertFalse(mgr.has_valid_session())

        # Expired >3 day offline grace must NOT restore
        with patch.object(
            mgr,
            "load_record",
            return_value=license_manager.LicenseRecord(
                "REFILL-TEST", "act_1", now - license_manager.OFFLINE_GRACE_SECONDS - 60
            ),
        ):
            self.assertIsNone(mgr.restore_cached_session())
            self.assertFalse(mgr.has_valid_session())

    def test_inpaint_worker_emits_english_progress_and_updater_semver(self):
        _ensure_qapp()
        import updater

        self.assertTrue(updater.is_newer_version("2.0.1", "2.0.0"))
        self.assertFalse(updater.is_newer_version("2.0.0", "2.0.0"))
        self.assertFalse(updater.is_newer_version("1.9.9", "2.0.0"))
        self.assertTrue(updater._is_trusted_update_url(updater.VERSION_URL))
        self.assertFalse(updater._is_trusted_update_url("https://evil.example.com/ReFill.exe"))
        self.assertFalse(updater._is_trusted_update_url("http://" + updater.ALLOWED_UPDATE_HOST + "/ReFill.exe"))

        proxy_client.register_license_provider(lambda: ("REFILL-PRO-KEY", "act_99"))
        img = QImage(240, 100, QImage.Format.Format_RGBA8888)
        img.fill(QColor(255, 255, 255, 255))
        worker = huggingface_worker.HuggingFaceInpaintWorker(
            source_qimage=img,
            select_rect=QRectF(20, 20, 80, 30),
            new_text="42",
            lang="en",
        )
        progress_msgs = []
        worker.progress.connect(progress_msgs.append)
        with patch.object(huggingface_worker, "is_backend_configured", return_value=False):
            worker.run()
        self.assertTrue(any("Sampling original text pixels" in m for m in progress_msgs))
        self.assertTrue(any("Matching font" in m for m in progress_msgs))

    def test_corrupt_pdf_and_installer_guards_and_benefit_mismatch(self):
        _ensure_qapp()
        import tempfile

        import installer
        import pdf_engine

        with tempfile.TemporaryDirectory() as td:
            bad_pdf = os.path.join(td, "corrupt.pdf")
            with open(bad_pdf, "wb") as f:
                f.write(b"not a real pdf payload")
            mgr = pdf_engine.PDFDocumentManager()
            self.assertFalse(mgr.load_file(bad_pdf))
            mgr.cleanup()

        desktop = installer.get_windows_desktop_dir()
        self.assertTrue(bool(desktop))
        wiz = installer.ReFillInstallerWizard()
        self.assertFalse(wiz.p_install.is_installing())
        wiz.close()
        wiz.deleteLater()

        lm = license_manager.LicenseManager(license_file_path=str(ROOT_DIR / "tests" / "_tmp_bm.dat"))
        fake_resp = MagicMock()
        fake_resp.status_code = 401
        fake_resp.content = b'{"ok":false,"provider":"polar","status_code":"benefit_mismatch","error":"wrong"}'
        fake_resp.json.return_value = {
            "ok": False,
            "provider": "polar",
            "status_code": "benefit_mismatch",
            "error": "License key does not belong to ReFill Pro",
        }
        fake_resp.close = MagicMock()
        with patch.object(proxy_client, "post_proxy", return_value=fake_resp):
            res = lm._try_proxy_activate("REFILL-OTHER-PROD")
        self.assertIsNotNone(res)
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "benefit_mismatch")

    def test_no_embedded_secrets_in_python_sources(self):
        secret_patterns = [
            re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
            re.compile(r"polar_oat_[0-9A-Za-z\-_]{10,}"),
            re.compile(r"phc_[0-9A-Za-z]{20,}"),
            re.compile(r"eyJ[A-Za-z0-9\-_]{20,}\.[A-Za-z0-9\-_]{20,}"),
        ]
        for py_file in ROOT_DIR.glob("*.py"):
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            for pat in secret_patterns:
                self.assertIsNone(
                    pat.search(content),
                    f"Potential secret matching {pat.pattern} found in {py_file.name}",
                )


if __name__ == "__main__":
    unittest.main()
