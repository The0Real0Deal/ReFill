"""
Friendly Paywall & Inline License Activation Modal (TrialEndedDialog) for ReFill.

Design & UX:
- Matches ReFill's minimalist design system with full Light / Dark / System theme awareness.
- Full RTL (Hebrew) and LTR (English) layout mirroring, crisp typography, zero gradients, zero emojis.
- Shown automatically when the free HWID trial quota is exhausted (cached or HTTP 402),
  and accessible anytime from the toolbar free-uses pill or the Settings dialog.
- Primary CTA opens the checkout/pricing page in the default browser with ?device_id=<sha256_hwid>.
- Inline License Key activation validates against Vercel/Polar.sh asynchronously, stores the
  DPAPI-encrypted license locally, unlocks unlimited usage immediately, and closes the dialog.
"""

from __future__ import annotations

import webbrowser

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from license_dialog import LicenseActivateWorker
from license_manager import (
    PURCHASE_URL,
    LicenseCheckResult,
    LicenseManager,
    clean_license_key,
)
from proxy_client import FREE_TRIAL_LIMIT, build_purchase_url
from theme import (
    get_palette,
    install_dialog_open_animation,
    resolve_theme,
    trial_dialog_qss,
)
from ui_icons import get_icon


class TrialEndedDialog(QDialog):
    """
    Minimalist freemium paywall & license activation dialog for ReFill.
    Emits `license_activated` upon successful Polar.sh/Vercel key verification.
    """

    license_activated = pyqtSignal(object)  # LicenseCheckResult

    def __init__(
        self,
        license_manager: LicenseManager,
        lang: str = "he",
        theme: str = "dark",
        used: int = FREE_TRIAL_LIMIT,
        limit: int = FREE_TRIAL_LIMIT,
        purchase_url: str = PURCHASE_URL,
        initial_notice: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.license_manager = license_manager
        self.lang = lang if lang in ("he", "en") else "he"
        self.theme = resolve_theme(theme)
        self.used = max(0, int(used))
        self.limit = max(1, int(limit))
        self.remaining = max(0, self.limit - self.used)
        self.purchase_url = purchase_url or PURCHASE_URL
        self._worker: LicenseActivateWorker | None = None
        self.activated_result: LicenseCheckResult | None = None

        is_en = (self.lang == "en")
        is_exhausted = (self.remaining <= 0)
        pal = get_palette(self.theme)

        self.setModal(True)
        self.setFixedWidth(540)
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if is_en else Qt.LayoutDirection.RightToLeft
        )
        self.setStyleSheet(trial_dialog_qss(self.theme))

        if is_exhausted:
            self.setWindowTitle(
                "Free Trial Ended — ReFill" if is_en else "השימושים החינמיים הסתיימו — ReFill"
            )
        else:
            self.setWindowTitle(
                "Upgrade & License — ReFill" if is_en else "שדרוג והפעלת רישיון — ReFill"
            )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 22)
        layout.setSpacing(14)

        # Subtle status pill at top
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        if is_exhausted:
            badge_text = (
                f"{self.limit} / {self.limit} free AI edits used"
                if is_en
                else f"נוצלו {self.limit} מתוך {self.limit} עריכות חינם"
            )
        else:
            if is_en:
                badge_text = (
                    "1 free edit remaining"
                    if self.remaining == 1
                    else f"{self.remaining} free edits remaining"
                )
            else:
                badge_text = (
                    "נשארה עריכה 1 חינם"
                    if self.remaining == 1
                    else f"נשארו {self.remaining} עריכות חינם"
                )
        self.lbl_badge = QLabel(badge_text)
        self.lbl_badge.setObjectName("trialBadge")
        top_row.addWidget(self.lbl_badge)
        top_row.addStretch()
        layout.addLayout(top_row)

        # Clear Headline
        if is_exhausted:
            headline_text = (
                f"You've used all {self.limit} free AI edits"
                if is_en
                else f"ניצלת את כל {self.limit} העריכות החינמיות שלך"
            )
        else:
            headline_text = (
                "Upgrade to ReFill Pro"
                if is_en
                else "שדרג לגרסת ReFill Pro"
            )
        self.lbl_headline = QLabel(headline_text)
        self.lbl_headline.setObjectName("trialHeadline")
        self.lbl_headline.setWordWrap(True)
        layout.addWidget(self.lbl_headline)

        # Simple, Human-Friendly Explanation
        if is_exhausted:
            body_text = (
                "We hope you enjoyed using ReFill! To continue editing and cleaning "
                "documents without limits, upgrade to ReFill Pro (₪10/month, cancel anytime)."
                if is_en
                else "מקווים שנהנית מהעבודה עם ReFill! כדי להמשיך לערוך ולתקן מסמכים "
                "ללא הגבלה, שדרג ל-ReFill Pro (10 ₪ לחודש בלבד, ביטול בכל עת)."
            )
        else:
            body_text = (
                "Enjoy unlimited AI document editing and cleaning with ReFill Pro "
                "(₪10/month, cancel anytime). Purchase below or enter an existing license key."
                if is_en
                else "קבל עריכה וניקוי מסמכים ללא הגבלה עם ReFill Pro "
                "(10 ₪ לחודש בלבד, ביטול בכל עת). רכוש למטה או הזן מפתח רישיון קיים."
            )
        self.lbl_body = QLabel(body_text)
        self.lbl_body.setObjectName("trialBody")
        self.lbl_body.setWordWrap(True)
        layout.addWidget(self.lbl_body)

        # Clear 3-Step Purchase & Activation Guide Card
        self.steps_card = QFrame()
        self.steps_card.setObjectName("activationStepsCard")
        steps_layout = QVBoxLayout(self.steps_card)
        steps_layout.setContentsMargins(14, 12, 14, 12)
        steps_layout.setSpacing(8)

        self.lbl_steps_title = QLabel(
            "How to purchase & activate in 3 simple steps:"
            if is_en
            else "איך רוכשים ומפעילים את ReFill Pro ב-3 שלבים פשוטים:"
        )
        self.lbl_steps_title.setObjectName("activationStepsTitle")
        steps_layout.addWidget(self.lbl_steps_title)

        guide_steps = (
            [
                ("1", "Click the button below and complete secure checkout (₪10/mo, cancel anytime)."),
                ("2", "Your license key appears immediately on screen and is also emailed to you (from Polar)."),
                ("3", "Copy the key, paste it in the box below, and click 'Activate License' to unlock instantly."),
            ]
            if is_en
            else [
                ("1", "לחץ על הכפתור למטה והשלם תשלום מאובטח באתר (10 ₪/חודש, ביטול בכל עת)."),
                ("2", "מיד בסיום התשלום מפתח הרישיון יופיע על המסך ויישלח גם למייל שלך (מ-Polar)."),
                ("3", "העתק את המפתח, הדבק אותו בתיבה למטה ולחץ 'הפעל רישיון' — הגישה תיפתח מיד."),
            ]
        )
        for num, text in guide_steps:
            step_row = QHBoxLayout()
            step_row.setContentsMargins(0, 0, 0, 0)
            step_row.setSpacing(9)

            badge = QLabel(num)
            badge.setObjectName("trialStepNum")
            badge.setFixedSize(18, 18)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            step_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

            lbl_step = QLabel(text)
            lbl_step.setObjectName("trialStepText")
            lbl_step.setWordWrap(True)
            step_row.addWidget(lbl_step, 1)

            steps_layout.addLayout(step_row)

        layout.addWidget(self.steps_card)

        layout.addSpacing(2)

        # Primary Call-to-Action Button
        self.btn_purchase = QPushButton(
            " Purchase ReFill Pro (₪10/mo)" if is_en else " לרכישת ReFill Pro באתר (10 ₪/חודש)"
        )
        self.btn_purchase.setObjectName("purchaseBtn")
        self.btn_purchase.setIcon(
            get_icon("external-link", color="#FFFFFF", size=16, stroke_width=2.1)
        )
        self.btn_purchase.setIconSize(QSize(16, 16))
        self.btn_purchase.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_purchase.setDefault(True)
        self.btn_purchase.clicked.connect(self._on_purchase_clicked)
        layout.addWidget(self.btn_purchase)

        # Subtle Divider
        layout.addSpacing(4)
        divider = QFrame()
        divider.setObjectName("trialDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(divider)
        layout.addSpacing(2)

        # Inline License Key Activation Row
        self.lbl_activation_section = QLabel(
            "License Key Activation" if is_en else "הפעלת מפתח רישיון"
        )
        self.lbl_activation_section.setObjectName("activationSectionLbl")
        layout.addWidget(self.lbl_activation_section)

        inline_row = QHBoxLayout()
        inline_row.setContentsMargins(0, 0, 0, 0)
        inline_row.setSpacing(8)

        self.key_input = QLineEdit()
        self.key_input.setObjectName("licenseKeyInput")
        self.key_input.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.key_input.setPlaceholderText(
            "Already purchased? Paste your license key here..."
            if is_en
            else "כבר רכשת? הדבק כאן את מפתח הרישיון..."
        )
        self.key_input.returnPressed.connect(self._on_activate_clicked)
        inline_row.addWidget(self.key_input, 1)

        self.btn_paste = QPushButton("Paste" if is_en else "הדבק")
        self.btn_paste.setObjectName("pasteKeyBtn")
        self.btn_paste.setToolTip(
            "Paste license key from clipboard" if is_en else "הדבק מפתח רישיון מהלוח"
        )
        self.btn_paste.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_paste.clicked.connect(self._on_paste_clicked)
        inline_row.addWidget(self.btn_paste)

        self.btn_activate = QPushButton(
            "Activate License" if is_en else "הפעל רישיון"
        )
        self.btn_activate.setObjectName("activateInlineBtn")
        self.btn_activate.setIcon(
            get_icon("key", color=pal["icon_primary"], size=14, stroke_width=2.0)
        )
        self.btn_activate.setIconSize(QSize(14, 14))
        self.btn_activate.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_activate.clicked.connect(self._on_activate_clicked)
        inline_row.addWidget(self.btn_activate)

        layout.addLayout(inline_row)

        # Feedback label (hidden unless initial_notice or validation error/success)
        self.lbl_feedback = QLabel()
        self.lbl_feedback.setObjectName("trialErrorLbl")
        self.lbl_feedback.setWordWrap(True)
        if initial_notice:
            self.lbl_feedback.setText(initial_notice)
            self.lbl_feedback.show()
        else:
            self.lbl_feedback.hide()
        layout.addWidget(self.lbl_feedback)

        # Subtle Dismiss Link
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 4, 0, 0)
        footer_row.addStretch()
        self.btn_dismiss = QPushButton("Not now" if is_en else "אולי אחר כך")
        self.btn_dismiss.setObjectName("dismissTrialBtn")
        self.btn_dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dismiss.clicked.connect(self.reject)
        footer_row.addWidget(self.btn_dismiss)
        layout.addLayout(footer_row)

        self.adjustSize()
        install_dialog_open_animation(self)

    def _on_purchase_clicked(self):
        checkout_url = build_purchase_url(self.purchase_url, lang=self.lang)
        webbrowser.open(checkout_url)

    def _on_paste_clicked(self):
        clipboard = QApplication.clipboard()
        raw = clipboard.text() if clipboard is not None else ""
        cleaned = clean_license_key(raw)
        if cleaned:
            self.key_input.setText(cleaned)
        else:
            self.key_input.paste()
        self.key_input.setFocus()

    def _set_busy(self, busy: bool):
        is_en = (self.lang == "en")
        self.btn_activate.setEnabled(not busy)
        self.btn_paste.setEnabled(not busy)
        self.key_input.setEnabled(not busy)
        self.btn_purchase.setEnabled(not busy)
        if busy:
            self.btn_activate.setText("Activating..." if is_en else "מפעיל...")
        else:
            self.btn_activate.setText("Activate License" if is_en else "הפעל רישיון")

    def _show_feedback(self, message: str, is_success: bool = False):
        self.lbl_feedback.setObjectName("trialSuccessLbl" if is_success else "trialErrorLbl")
        # Force QSS re-evaluation after objectName change
        self.lbl_feedback.style().unpolish(self.lbl_feedback)
        self.lbl_feedback.style().polish(self.lbl_feedback)
        self.lbl_feedback.setText(message)
        self.lbl_feedback.show()
        self.adjustSize()

    def _on_activate_clicked(self):
        key = clean_license_key(self.key_input.text())
        self.key_input.setText(key)
        if not key:
            self._show_feedback(
                "Please paste your license key first."
                if self.lang == "en"
                else "אנא הדבק תחילה את מפתח הרישיון שלך.",
                is_success=False,
            )
            self.key_input.setFocus()
            return

        self.lbl_feedback.hide()
        self._set_busy(True)
        self._worker = LicenseActivateWorker(self.license_manager, key, parent=self)
        self._worker.finished_result.connect(self._on_activate_finished)
        self._worker.start()

    def _on_activate_finished(self, result: LicenseCheckResult):
        self._set_busy(False)
        if result.ok:
            self.activated_result = result
            self._show_feedback(result.message(self.lang), is_success=True)
            self.license_activated.emit(result)
            self.accept()
            return
        self._show_feedback(result.message(self.lang), is_success=False)

    def reject(self):
        if self._worker is not None and self._worker.isRunning():
            return
        super().reject()

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)
