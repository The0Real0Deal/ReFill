"""
Polar.sh License Key Activation, Validation & DPAPI Persistence for ReFill.

Security & Architecture:
- Uses ONLY Polar.sh's public Customer Portal License Keys API:
  * POST /v1/customer-portal/license-keys/activate
  * POST /v1/customer-portal/license-keys/validate
  * POST /v1/customer-portal/license-keys/deactivate
- NEVER embeds any secret POLAR_ACCESS_TOKEN in the desktop client.
- Strictly verifies HTTP 200 OK AND:
  * license_key.status == "granted" (rejects "revoked", "disabled", etc.)
  * license_key.benefit_id == "c88a725d-6287-445c-81d9-3dac70cef190"
  * license_key.expires_at is absent/null or in the future
- Persists {key, activation_id, last_validated_at} in %AppData%\\ReFill\\license.dat
  encrypted with Windows DPAPI (CryptProtectData) + MachineGuid-bound entropy.
- Startup & Offline Grace Policy:
  * Validated within last 24h -> unlock immediately, re-validate asynchronously in background.
  * Older than 24h -> validate on startup; if network error and within 3-day grace period from
    last_validated_at, allow entry; if > 3 days offline, lock workspace.
  * Explicit Polar error (404/422/403) or status != "granted" / mismatched benefit / expired ->
    immediately delete local license file, lock workspace, and return to activation screen.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import hashlib
import json
import os
import re
import socket
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import requests

from hwid import get_machine_guid as _hwid_get_machine_guid

# Polar.sh Organization & Product Configuration (public IDs only, NO secret API keys)
POLAR_ORGANIZATION_ID = "7b0d37dd-7413-491f-9599-ad0320f05a59"
POLAR_PRODUCT_ID = "5993b094-d637-4525-9377-fbc35c157d47"
POLAR_BENEFIT_ID = "c88a725d-6287-445c-81d9-3dac70cef190"
LICENSE_KEY_PREFIX = "REFILL-"
PURCHASE_URL = "https://refill-website-one.vercel.app/#pricing"

POLAR_API_BASE = "https://api.polar.sh/v1/customer-portal/license-keys"
ACTIVATE_URL = f"{POLAR_API_BASE}/activate"
VALIDATE_URL = f"{POLAR_API_BASE}/validate"
DEACTIVATE_URL = f"{POLAR_API_BASE}/deactivate"

OFFLINE_GRACE_SECONDS = 3 * 24 * 3600         # 3 days
MAX_CLOCK_SKEW_BACKWARD_SECONDS = 300         # 5 minutes tolerance for benign NTP/DST clock adjustments
REQUEST_TIMEOUT_SECONDS = 12

# Strips whitespace, surrounding quotes, and invisible Unicode BiDi / zero-width chars from RTL emails
_INVISIBLE_KEY_CHARS_RE = re.compile(r'[\s"\'`\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]+')


def clean_license_key(raw: str | None) -> str:
    """Normalizes a pasted license key by stripping whitespace, quotes, and invisible RTL/zero-width marks."""
    if not raw:
        return ""
    return _INVISIBLE_KEY_CHARS_RE.sub("", str(raw))

_JSON_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
}
_LICENSE_SESSION = requests.Session()

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def get_windows_machine_guid() -> str:
    """Reads Windows MachineGuid from HKLM\\SOFTWARE\\Microsoft\\Cryptography."""
    guid = _hwid_get_machine_guid()
    if guid:
        return guid
    # Fallback if registry cannot be read
    return hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:36]


def get_machine_label() -> str:
    """Builds a unique, deterministic machine label from hostname and MachineGuid."""
    hostname = socket.gethostname() or "WindowsPC"
    guid = get_windows_machine_guid()
    return f"{hostname}-{guid[:12]}"


def _dpapi_entropy_bytes() -> bytes:
    guid = get_windows_machine_guid()
    return hashlib.sha256(f"ReFill::DPAPI::{guid}".encode()).digest()


def dpapi_encrypt(plaintext: bytes) -> bytes:
    """Encrypts bytes using Windows DPAPI (CryptProtectData) bound to user + MachineGuid."""
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI is only available on Windows.")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    entropy = _dpapi_entropy_bytes()
    in_buf = (ctypes.c_byte * len(plaintext)).from_buffer_copy(plaintext)
    ent_buf = (ctypes.c_byte * len(entropy)).from_buffer_copy(entropy)

    blob_in = _DATA_BLOB(len(plaintext), in_buf)
    blob_ent = _DATA_BLOB(len(entropy), ent_buf)
    blob_out = _DATA_BLOB()

    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        ctypes.byref(blob_ent),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()

    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def dpapi_decrypt(ciphertext: bytes) -> bytes:
    """Decrypts bytes protected by Windows DPAPI (CryptUnprotectData)."""
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI is only available on Windows.")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    entropy = _dpapi_entropy_bytes()
    in_buf = (ctypes.c_byte * len(ciphertext)).from_buffer_copy(ciphertext)
    ent_buf = (ctypes.c_byte * len(entropy)).from_buffer_copy(entropy)

    blob_in = _DATA_BLOB(len(ciphertext), in_buf)
    blob_ent = _DATA_BLOB(len(entropy), ent_buf)
    blob_out = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        ctypes.byref(blob_ent),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()

    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def get_license_file_path() -> str:
    """Returns %AppData%\\ReFill\\license.dat (roaming AppData as required)."""
    app_data = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(app_data, "ReFill")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "license.dat")


@dataclass
class LicenseRecord:
    key: str
    activation_id: str
    last_validated_at: float


@dataclass
class LicenseCheckResult:
    """Normalized outcome of an activation, validation, or startup check."""
    ok: bool
    status_code: str          # "granted", "needs_activation", "invalid", "expired", "revoked", "limit_reached", "network_error", "benefit_mismatch"
    message_he: str = ""
    message_en: str = ""
    needs_background_revalidation: bool = False
    record: LicenseRecord | None = None

    def message(self, lang: str = "he") -> str:
        return self.message_en if lang == "en" else self.message_he


def _parse_iso_datetime_utc(value: str) -> datetime | None:
    """Parses an ISO-8601 timestamp string into an aware UTC datetime, or returns None."""
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _extract_polar_error_text(data: object) -> str:
    """Extracts a human-inspectable error string from Polar FastAPI/Pydantic JSON error payloads."""
    if not isinstance(data, dict):
        return ""
    parts: list[str] = []
    err = data.get("error")
    if isinstance(err, str) and err.strip():
        parts.append(err.strip())
    detail = data.get("detail")
    if isinstance(detail, str) and detail.strip():
        parts.append(detail.strip())
    elif isinstance(detail, list):
        for item in detail:
            if isinstance(item, dict):
                msg = str(item.get("msg") or "").strip()
                if msg:
                    parts.append(msg)
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
    msg = data.get("message")
    if isinstance(msg, str) and msg.strip():
        parts.append(msg.strip())
    return " ".join(parts)


def _classify_polar_error(
    http_status: int,
    raw_error: str = "",
    license_status: str = "",
) -> tuple[str, str, str]:
    """Maps Polar.sh error status codes/details to (status_code, msg_he, msg_en)."""
    err_lower = (raw_error or "").lower()
    st_lower = (license_status or "").lower()

    if (
        "limit" in err_lower
        or "maximum" in err_lower
        or "too many" in err_lower
        or "activation limit" in err_lower
        or "already reached" in err_lower
    ):
        return (
            "limit_reached",
            "הגעת למגבלת המכשירים של מפתח רישיון זה. נתק תחילה את המחשב הקודם דרך 'הגדרות ← נתק מכשיר', או רכוש רישיון נוסף.",
            "Device activation limit reached for this license key. Deactivate your previous computer via Settings > Deactivate, or purchase another license.",
        )

    if st_lower == "expired" or "expired" in err_lower:
        return (
            "expired",
            "מפתח הרישיון פג תוקף או שהמנוי אינו פעיל עוד. אנא חדש את המנוי כדי להמשיך.",
            "This license key has expired. Please renew your subscription to continue.",
        )

    if (
        st_lower in ("revoked", "disabled", "inactive")
        or "revoked" in err_lower
        or "disabled" in err_lower
        or "inactive" in err_lower
    ):
        return (
            "revoked",
            "מפתח הרישיון בוטל או הושבת ואינו פעיל עוד.",
            "This license key has been revoked or disabled and is no longer active.",
        )

    if http_status == 404 or "not found" in err_lower or "does not exist" in err_lower:
        return (
            "invalid",
            "מפתח הרישיון שגוי או לא נמצא. אנא בדוק את המפתח ונסה שוב.",
            "Invalid or unrecognized license key. Please check the key and try again.",
        )

    if http_status == 403:
        return (
            "revoked",
            "מפתח הרישיון בוטל, הושבת או שהגעת למגבלת המכשירים המותרת.",
            "This license key is revoked, disabled, or has reached its device limit.",
        )

    return (
        "invalid",
        "מפתח הרישיון שגוי או לא תקין. אנא בדוק את המפתח ונסה שוב.",
        "Invalid license key. Please check the key and try again.",
    )


def _verify_polar_license_object(
    data: object,
    require_activation_id: bool = False,
) -> tuple[bool, str, str, str, str]:
    """
    Strictly verifies Polar.sh Customer Portal License Key JSON payload (on HTTP 200 OK):
      - status === "granted" (rejects "revoked", "disabled", etc.)
      - benefit_id === POLAR_BENEFIT_ID
      - organization_id (if present) === POLAR_ORGANIZATION_ID
      - expires_at (if present and non-null) is in the future
      - activation_id is present when require_activation_id=True
    Returns (is_valid, status_code, msg_he, msg_en, activation_id).
    """
    if not isinstance(data, dict):
        return (
            False,
            "invalid",
            "תגובה לא תקינה משרת הרישיונות.",
            "Invalid response from license server.",
            "",
        )

    # /activate returns LicenseKeyActivationRead: { id: activation_id, license_key: { status, benefit_id, ... } }
    # /validate returns ValidatedLicenseKey: { status, benefit_id, ..., activation?: { id } } (or nested license_key)
    nested_lk = data.get("license_key")
    if isinstance(nested_lk, dict):
        lk_obj = nested_lk
        activation_id = str(data.get("id") or "").strip()
    else:
        lk_obj = data
        act_obj = data.get("activation")
        activation_id = str(act_obj.get("id") or "").strip() if isinstance(act_obj, dict) else ""

    # 1. Verify status === "granted"
    lk_status = str(lk_obj.get("status") or "").strip().lower()
    if lk_status != "granted":
        code, he, en = _classify_polar_error(200, "", lk_status)
        return (False, code, he, en, "")

    # 2. Verify benefit_id matches ReFill Pro License Key Benefit
    benefit_id = str(lk_obj.get("benefit_id") or "").strip()
    if benefit_id != POLAR_BENEFIT_ID:
        return (
            False,
            "benefit_mismatch",
            "מפתח הרישיון אינו שייך למוצר ReFill Pro.",
            "This license key does not belong to ReFill Pro.",
            "",
        )

    # 3. Verify organization_id if present in payload
    org_id = str(lk_obj.get("organization_id") or "").strip()
    if org_id and org_id != POLAR_ORGANIZATION_ID:
        return (
            False,
            "benefit_mismatch",
            "מפתח הרישיון אינו שייך לארגון ReFill.",
            "This license key does not belong to the ReFill organization.",
            "",
        )

    # 4. Verify expires_at is not in the past (fail closed if non-empty & unparseable)
    expires_at = lk_obj.get("expires_at")
    if expires_at is not None and str(expires_at).strip() != "":
        expires_dt = _parse_iso_datetime_utc(str(expires_at))
        if expires_dt is None or expires_dt <= datetime.now(UTC):
            return (
                False,
                "expired",
                "מפתח הרישיון פג תוקף או שהמנוי אינו פעיל עוד. אנא חדש את המנוי כדי להמשיך.",
                "This license key has expired. Please renew your subscription to continue.",
                "",
            )

    # 5. Require activation_id on first-time activation
    if require_activation_id and not activation_id:
        return (
            False,
            "invalid",
            "שרת הרישיונות לא החזיר מזהה הפעלה למכשיר (activation_id).",
            "License server did not return a device activation_id.",
            "",
        )

    return (
        True,
        "granted",
        "הרישיון פעיל ומאומת.",
        "License is active and verified.",
        activation_id,
    )


class LicenseManager:
    """Manages encrypted local license persistence and Polar.sh Customer Portal License API calls."""

    def __init__(self, license_file_path: str | None = None):
        self._file_path = license_file_path or get_license_file_path()
        self._session_valid = False
        self._current_record: LicenseRecord | None = None

    def has_valid_session(self) -> bool:
        return self._session_valid and self._current_record is not None

    def restore_cached_session(self) -> LicenseRecord | None:
        """Restores an in-memory Pro session from the DPAPI file if within offline grace."""
        rec = self.load_record()
        if rec is not None:
            age = time.time() - rec.last_validated_at
            if -MAX_CLOCK_SKEW_BACKWARD_SECONDS <= age <= OFFLINE_GRACE_SECONDS:
                self._current_record = rec
                self._session_valid = True
                return rec
        return None

    def get_active_credentials(self) -> tuple[str, str]:
        """Returns (license_key, activation_id) for active license headers, or ('', '')."""
        if self._session_valid and self._current_record is not None:
            return (self._current_record.key, self._current_record.activation_id)
        return ("", "")

    def invalidate_session(self) -> None:
        self._session_valid = False
        self._current_record = None

    def load_record(self) -> LicenseRecord | None:
        """Loads and decrypts the local Polar.sh license record, or returns None if missing/corrupt/legacy."""
        if not os.path.exists(self._file_path):
            return None
        try:
            with open(self._file_path, "rb") as f:
                encrypted = f.read()
            if not encrypted:
                return None
            raw = dpapi_decrypt(encrypted)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or data.get("provider") != "polar":
                return None
            key = str(data.get("key") or "").strip()
            activation_id = str(data.get("activation_id") or "").strip()
            last_val = float(data.get("last_validated_at") or 0)
            if not key or not activation_id or last_val <= 0:
                return None
            return LicenseRecord(
                key=key,
                activation_id=activation_id,
                last_validated_at=last_val,
            )
        except Exception:
            return None

    def save_record(self, record: LicenseRecord) -> None:
        """Encrypts and persists {key, activation_id, last_validated_at} via Windows DPAPI."""
        payload = json.dumps(
            {
                "provider": "polar",
                "key": record.key,
                "activation_id": record.activation_id,
                "last_validated_at": record.last_validated_at,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        encrypted = dpapi_encrypt(payload)
        os.makedirs(os.path.dirname(self._file_path), exist_ok=True)
        tmp_path = f"{self._file_path}.tmp"
        with open(tmp_path, "wb") as f:
            f.write(encrypted)
        os.replace(tmp_path, self._file_path)

    def clear_record(self) -> None:
        """Revokes local license state by deleting the encrypted license file."""
        self.invalidate_session()
        try:
            if os.path.exists(self._file_path):
                os.remove(self._file_path)
        except Exception:
            pass

    def masked_key(self) -> str:
        rec = self._current_record or self.load_record()
        if not rec or not rec.key:
            return ""
        k = rec.key.strip()
        if k.upper().startswith(LICENSE_KEY_PREFIX) and len(k) > len(LICENSE_KEY_PREFIX) + 4:
            return f"{LICENSE_KEY_PREFIX}••••-••••-{k[-4:]}"
        if len(k) <= 6:
            return "••••"
        return f"••••-••••-••••-{k[-4:]}"

    def _try_proxy_activate(self, clean_key: str) -> LicenseCheckResult | None:
        """
        Attempts license activation via our Vercel /api/license/verify endpoint first.
        Returns None if the proxy route is unavailable/not yet deployed so caller can
        fall back seamlessly to Polar.sh's public Customer Portal API.
        """
        try:
            from proxy_client import post_proxy

            resp = post_proxy(
                "/api/license/verify",
                {
                    "action": "activate",
                    "license_key": clean_key,
                    "label": get_machine_label(),
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except Exception:
            return None

        if resp is None:
            return None

        try:
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}

            # If route is not deployed yet on proxy (generic 404 without polar provider marker) -> fallback
            if resp.status_code == 404 and not (isinstance(data, dict) and data.get("provider") == "polar"):
                return None

            if resp.status_code >= 500 or resp.status_code == 429:
                return None

            if resp.status_code == 200 and isinstance(data, dict) and data.get("ok"):
                activation_id = str(data.get("activation_id") or "").strip()
                if activation_id:
                    rec = LicenseRecord(
                        key=clean_key,
                        activation_id=activation_id,
                        last_validated_at=time.time(),
                    )
                    self.save_record(rec)
                    self._current_record = rec
                    self._session_valid = True
                    return LicenseCheckResult(
                        ok=True,
                        status_code="granted",
                        message_he="הרישיון הופעל בהצלחה!",
                        message_en="License activated successfully!",
                        record=rec,
                    )

            if isinstance(data, dict) and data.get("provider") == "polar":
                if str(data.get("status_code") or "").strip().lower() == "benefit_mismatch":
                    return LicenseCheckResult(
                        ok=False,
                        status_code="benefit_mismatch",
                        message_he="מפתח הרישיון אינו שייך למוצר ReFill Pro.",
                        message_en="This license key does not belong to ReFill Pro.",
                    )
                raw_err = _extract_polar_error_text(data)
                code, msg_he, msg_en = _classify_polar_error(
                    resp.status_code,
                    raw_err,
                    str(data.get("license_status") or ""),
                )
                return LicenseCheckResult(
                    ok=False,
                    status_code=code,
                    message_he=msg_he,
                    message_en=msg_en,
                )
            return None
        finally:
            resp.close()

    def activate_license(self, license_key: str) -> LicenseCheckResult:
        """
        Activates a Polar.sh license key via Vercel /api/license/verify (with direct
        Polar.sh Customer Portal API fallback), verifies strictly, and saves DPAPI record.
        """
        clean_key = clean_license_key(license_key)
        if not clean_key:
            return LicenseCheckResult(
                ok=False,
                status_code="invalid",
                message_he="אנא הזן מפתח רישיון.",
                message_en="Please enter a license key.",
            )

        proxy_result = self._try_proxy_activate(clean_key)
        if proxy_result is not None:
            return proxy_result

        try:
            with _LICENSE_SESSION.post(
                ACTIVATE_URL,
                json={
                    "key": clean_key,
                    "organization_id": POLAR_ORGANIZATION_ID,
                    "label": get_machine_label(),
                },
                headers=_JSON_HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
            ) as resp:
                status_code = resp.status_code
                try:
                    data = resp.json() if resp.content else {}
                except ValueError:
                    data = {}
        except requests.RequestException:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="שגיאת רשת: לא ניתן להתחבר לשרת הרישיונות. בדוק את חיבור האינטרנט ונסה שוב.",
                message_en="Network error: unable to reach the license server. Check your internet connection and try again.",
            )

        if status_code >= 500 or status_code == 429:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="שרת הרישיונות אינו זמין כרגע. נסה שוב בעוד מספר רגעים.",
                message_en="The license server is temporarily unavailable. Please try again shortly.",
            )

        if status_code != 200:
            raw_err = _extract_polar_error_text(data)
            code, msg_he, msg_en = _classify_polar_error(status_code, raw_err)
            return LicenseCheckResult(
                ok=False,
                status_code=code,
                message_he=msg_he,
                message_en=msg_en,
            )

        ok, code, msg_he, msg_en, activation_id = _verify_polar_license_object(
            data, require_activation_id=True
        )
        if not ok:
            return LicenseCheckResult(
                ok=False,
                status_code=code,
                message_he=msg_he,
                message_en=msg_en,
            )

        rec = LicenseRecord(
            key=clean_key,
            activation_id=activation_id,
            last_validated_at=time.time(),
        )
        self.save_record(rec)
        self._current_record = rec
        self._session_valid = True
        return LicenseCheckResult(
            ok=True,
            status_code="granted",
            message_he="הרישיון הופעל בהצלחה!",
            message_en="License activated successfully!",
            record=rec,
        )

    def validate_with_server(self, record: LicenseRecord) -> LicenseCheckResult:
        """Calls POST /v1/customer-portal/license-keys/validate and enforces strict Polar verification."""
        try:
            with _LICENSE_SESSION.post(
                VALIDATE_URL,
                json={
                    "key": record.key,
                    "organization_id": POLAR_ORGANIZATION_ID,
                    "activation_id": record.activation_id,
                },
                headers=_JSON_HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
            ) as resp:
                status_code = resp.status_code
                json_invalid = False
                try:
                    data = resp.json() if resp.content else {}
                except ValueError:
                    json_invalid = True
                    data = {}
        except requests.RequestException:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="שגיאת רשת בעת אימות הרישיון.",
                message_en="Network error while validating license.",
                record=record,
            )

        if status_code >= 500 or status_code == 429:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="שרת הרישיונות אינו זמין כרגע.",
                message_en="License server temporarily unavailable.",
                record=record,
            )

        if json_invalid and status_code == 200:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="תגובה לא תקינה משרת האימות.",
                message_en="Unexpected response from validation server.",
                record=record,
            )

        if status_code != 200:
            # Explicit Polar rejection (404 / 422 / 403 / 400): immediately delete local license & lock
            raw_err = _extract_polar_error_text(data)
            code, msg_he, msg_en = _classify_polar_error(status_code, raw_err)
            self.clear_record()
            return LicenseCheckResult(
                ok=False,
                status_code=code,
                message_he=msg_he,
                message_en=msg_en,
            )

        ok, code, msg_he, msg_en, _ = _verify_polar_license_object(
            data, require_activation_id=False
        )
        if not ok:
            # Server returned 200 but status != "granted", wrong benefit_id, or expired -> revoke immediately
            self.clear_record()
            return LicenseCheckResult(
                ok=False,
                status_code=code,
                message_he=msg_he,
                message_en=msg_en,
            )

        updated = LicenseRecord(
            key=record.key,
            activation_id=record.activation_id,
            last_validated_at=time.time(),
        )
        self.save_record(updated)
        self._current_record = updated
        self._session_valid = True
        return LicenseCheckResult(
            ok=True,
            status_code="granted",
            message_he=msg_he,
            message_en=msg_en,
            record=updated,
        )

    def _try_proxy_deactivate(self, record: LicenseRecord) -> LicenseCheckResult | None:
        """Attempts deactivation via /api/license/verify first so warm server caches evict immediately."""
        try:
            from proxy_client import post_proxy

            resp = post_proxy(
                "/api/license/verify",
                {
                    "action": "deactivate",
                    "license_key": record.key,
                    "activation_id": record.activation_id,
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except Exception:
            return None

        if resp is None:
            return None

        try:
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}

            if resp.status_code == 404 and not (isinstance(data, dict) and data.get("provider") == "polar"):
                return None

            if resp.status_code >= 500 or resp.status_code == 429:
                return None

            if resp.status_code in (200, 204):
                self.clear_record()
                return LicenseCheckResult(
                    ok=True,
                    status_code="needs_activation",
                    message_he="המכשיר נותק מהרישיון בהצלחה.",
                    message_en="This device has been deactivated successfully.",
                )

            if resp.status_code in (400, 403, 404, 422) and isinstance(data, dict) and data.get("provider") == "polar":
                self.clear_record()
                return LicenseCheckResult(
                    ok=True,
                    status_code="needs_activation",
                    message_he="הרישיון הוסר ממכשיר זה.",
                    message_en="License removed from this device.",
                )
            return None
        finally:
            resp.close()

    def deactivate_current_device(self) -> LicenseCheckResult:
        """Calls /api/license/verify (fallback: Polar /deactivate) and clears local encrypted state."""
        rec = self._current_record or self.load_record()
        if rec is None:
            self.clear_record()
            return LicenseCheckResult(
                ok=True,
                status_code="needs_activation",
                message_he="הרישיון הוסר ממכשיר זה.",
                message_en="License removed from this device.",
            )

        proxy_res = self._try_proxy_deactivate(rec)
        if proxy_res is not None:
            return proxy_res

        try:
            with _LICENSE_SESSION.post(
                DEACTIVATE_URL,
                json={
                    "key": rec.key,
                    "organization_id": POLAR_ORGANIZATION_ID,
                    "activation_id": rec.activation_id,
                },
                headers=_JSON_HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
            ) as resp:
                status_code = resp.status_code
        except requests.RequestException:
            return LicenseCheckResult(
                ok=False,
                status_code="network_error",
                message_he="שגיאת רשת: לא ניתן לבטל את ההפעלה מול השרת. בדוק את החיבור לאינטרנט.",
                message_en="Network error: unable to reach the server to deactivate this device.",
            )

        # Polar returns 204 No Content (or 200 OK) on successful deactivation
        if status_code in (200, 204):
            self.clear_record()
            return LicenseCheckResult(
                ok=True,
                status_code="needs_activation",
                message_he="המכשיר נותק מהרישיון בהצלחה.",
                message_en="This device has been deactivated successfully.",
            )

        # If key/activation is already removed or invalid on server, clear local state so user isn't stuck
        if status_code in (400, 403, 404, 422):
            self.clear_record()
            return LicenseCheckResult(
                ok=True,
                status_code="needs_activation",
                message_he="הרישיון הוסר ממכשיר זה.",
                message_en="License removed from this device.",
            )

        return LicenseCheckResult(
            ok=False,
            status_code="network_error",
            message_he="שרת הרישיונות אינו זמין כרגע. נסה שוב מאוחר יותר.",
            message_en="License server is temporarily unavailable. Please try again later.",
        )
