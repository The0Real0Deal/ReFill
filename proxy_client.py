"""
Secure Vercel Proxy Client for ReFill Desktop (Open-Source Ready).
- Zero embedded API keys or server secrets (GEMINI_API_KEY, Supabase keys, Polar secrets stay server-side).
- Never stores remaining free-trial counts locally as a source of truth; always reads
  `X-Trial-Remaining` / JSON trial counts directly from backend responses.
- Attaches deterministic SHA-256 `X-Device-ID` on every request, and
  `Authorization: Bearer <LICENSE_KEY>` when a Polar.sh license is active.
- Falls back gracefully when built from GitHub without a configured backend URL (`REFILL_PROXY_URL=none` or empty).
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

from hwid import get_hardware_id

FREE_TRIAL_LIMIT = 12
FREE_QUOTA_LIMIT = FREE_TRIAL_LIMIT

DEFAULT_PROXY_URL = "https://refill-secure-proxy.vercel.app"
_DISABLED_URL_MARKERS = frozenset({"none", "off", "local", "disabled", "false"})


def resolve_proxy_base_url(env: dict[str, str] | None = None) -> str:
    """
    Resolves the configured backend proxy URL.
    - In frozen production builds (ReFill.exe) with default env lookup, ALWAYS enforces DEFAULT_PROXY_URL
      so environment variable overrides (e.g. REFILL_PROXY_URL=none) cannot bypass trial/license checks.
    - In non-frozen dev/test runs (or when an explicit `env` dict is passed), REFILL_PROXY_URL may override
      the URL (https://, http://127.0.0.1, http://localhost) or disable it for local tests.
    """
    if env is None and getattr(sys, "frozen", False):
        return DEFAULT_PROXY_URL.strip().rstrip("/")

    source = os.environ if env is None else env
    if "REFILL_PROXY_URL" in source:
        raw = str(source.get("REFILL_PROXY_URL") or "").strip().rstrip("/")
        if not raw or raw.lower() in _DISABLED_URL_MARKERS:
            return ""
    else:
        raw = DEFAULT_PROXY_URL.strip().rstrip("/")

    if (
        raw.startswith("https://")
        or raw.startswith("http://127.0.0.1")
        or raw.startswith("http://localhost")
    ):
        return raw
    return ""


PROXY_BASE_URL = resolve_proxy_base_url()

_TOKEN_LOCK = threading.Lock()
_CACHED_TOKEN: str | None = None
_TOKEN_EXPIRES_AT: float = 0.0
_SESSION = requests.Session()

_LICENSE_PROVIDER: Callable[[], tuple[str, str]] | None = None


def is_backend_configured() -> bool:
    """Returns True when a valid remote/local Vercel proxy URL is configured."""
    return bool(PROXY_BASE_URL)


@dataclass(frozen=True)
class QuotaStatus:
    """In-memory trial / license snapshot populated exclusively from backend responses."""
    used: int = 0
    limit: int = FREE_TRIAL_LIMIT
    remaining: int | None = None  # None until confirmed by backend response
    licensed: bool = False
    synced: bool = False
    ip_limited: bool = False
    backend_configured: bool = True

    @property
    def is_exhausted(self) -> bool:
        return (not self.licensed) and self.synced and (self.remaining is not None and self.remaining <= 0)


class QuotaExceededError(Exception):
    """Raised when the backend rejects an AI request with HTTP 402 Payment Required (`TRIAL_EXHAUSTED`)."""

    def __init__(
        self,
        used: int = FREE_TRIAL_LIMIT,
        limit: int = FREE_TRIAL_LIMIT,
        message: str = "TRIAL_EXHAUSTED",
        reason: str = "",
    ):
        super().__init__(message)
        self.used = max(0, int(used))
        self.limit = max(1, int(limit))
        self.remaining = max(0, self.limit - self.used)
        self.reason = reason


class LicenseInvalidError(Exception):
    """Raised when the backend rejects a supplied License Key with HTTP 401 Unauthorized."""

    def __init__(self, status_code: str = "invalid", message: str = "INVALID_LICENSE"):
        super().__init__(message)
        self.status_code = status_code
        self.detail = message


class ProxyUnavailableError(Exception):
    """Raised when the backend proxy is unreachable or unavailable during Free Trial verification."""


def register_license_provider(provider: Callable[[], tuple[str, str]] | None) -> None:
    """
    Registers a zero-arg callable returning (license_key, activation_id) for the
    currently active Polar.sh license, or ("", "") when running in Free Trial mode.
    """
    global _LICENSE_PROVIDER
    _LICENSE_PROVIDER = provider


def _get_active_license_credentials() -> tuple[str, str]:
    provider = _LICENSE_PROVIDER
    if provider is None:
        return ("", "")
    try:
        key, activation_id = provider()
        return (str(key or "").strip(), str(activation_id or "").strip())
    except Exception:
        return ("", "")


def has_active_license() -> bool:
    """Returns True when a valid Polar.sh license credential is currently registered."""
    key, _ = _get_active_license_credentials()
    return bool(key)


def safe_response_json(resp: requests.Response | None) -> dict:
    """Safely decodes a JSON object from a requests.Response, returning {} on failure."""
    if resp is None or not resp.content:
        return {}
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def raise_for_proxy_errors(
    resp: requests.Response,
    quota_status: QuotaStatus | None = None,
) -> None:
    """
    Uniformly translates authoritative proxy error responses:
      - HTTP 401 -> LicenseInvalidError
      - HTTP 402 -> QuotaExceededError
    """
    if resp.status_code == 401:
        data = safe_response_json(resp)
        raise LicenseInvalidError(
            status_code=str(data.get("status_code") or "invalid"),
            message=str(data.get("message") or data.get("error") or "License key is invalid or expired."),
        )
    if resp.status_code == 402:
        data = safe_response_json(resp)
        status = quota_status if quota_status is not None else parse_quota_from_response(resp)
        used = status.used if status else FREE_TRIAL_LIMIT
        limit = status.limit if status else FREE_TRIAL_LIMIT
        raise QuotaExceededError(
            used=used,
            limit=limit,
            message=str(data.get("error") or "TRIAL_EXHAUSTED"),
            reason=str(data.get("reason") or ""),
        )


def parse_quota_from_response(resp: requests.Response) -> QuotaStatus | None:
    """
    Extracts authoritative trial/license state strictly from backend response headers
    (`X-Trial-Remaining`, `X-License-Active`, `X-Quota-Limit`) and JSON payload.
    """
    if resp is None:
        return None

    data = safe_response_json(resp)

    headers = getattr(resp, "headers", None) or {}
    h_trial_rem = headers.get("X-Trial-Remaining")
    h_quota_rem = headers.get("X-Quota-Remaining")
    h_limit = headers.get("X-Quota-Limit")
    h_lic = headers.get("X-License-Active")

    limit = FREE_TRIAL_LIMIT
    if h_limit is not None:
        with contextlib.suppress(ValueError):
            limit = max(1, int(h_limit))

    if isinstance(data, dict):
        q = data.get("quota") if isinstance(data.get("quota"), dict) else data
        if "limit" in q:
            with contextlib.suppress(TypeError, ValueError):
                limit = max(1, int(q["limit"]))

        is_licensed = bool(q.get("licensed", False)) or (
            str(h_lic or "").strip().lower() in ("1", "true", "yes")
        )
        if is_licensed:
            return QuotaStatus(
                used=0,
                limit=limit,
                remaining=limit,
                licensed=True,
                synced=True,
                ip_limited=False,
                backend_configured=True,
            )

        err_code = str(data.get("error") or "").upper()
        if resp.status_code == 402 or err_code in ("TRIAL_EXHAUSTED", "FREE_QUOTA_EXCEEDED"):
            return QuotaStatus(
                used=limit,
                limit=limit,
                remaining=0,
                licensed=False,
                synced=True,
                ip_limited=(str(data.get("reason") or "").upper() == "TRIAL_IP_LIMIT_EXCEEDED"),
                backend_configured=True,
            )

        rem_val = None
        if h_trial_rem is not None:
            try:
                rem_val = max(0, int(h_trial_rem))
            except ValueError:
                rem_val = None
        if rem_val is None:
            for field in ("trial_remaining", "uses_remaining", "remaining"):
                if field in q and q[field] is not None:
                    try:
                        rem_val = max(0, int(q[field]))
                        break
                    except (TypeError, ValueError):
                        pass

        if rem_val is not None:
            return QuotaStatus(
                used=max(0, limit - rem_val),
                limit=limit,
                remaining=rem_val,
                licensed=False,
                synced=True,
                ip_limited=bool(q.get("ip_limited", False)),
                backend_configured=True,
            )

    # Pure header fallback
    if str(h_lic or "").strip().lower() in ("1", "true", "yes"):
        return QuotaStatus(used=0, limit=limit, remaining=limit, licensed=True, synced=True, backend_configured=True)

    raw_rem = h_trial_rem if h_trial_rem is not None else h_quota_rem
    if raw_rem is not None:
        try:
            rem_val = max(0, int(raw_rem))
            return QuotaStatus(
                used=max(0, limit - rem_val),
                limit=limit,
                remaining=rem_val,
                licensed=False,
                synced=True,
                backend_configured=True,
            )
        except ValueError:
            pass
    return None


def get_device_id() -> str:
    """Returns the deterministic SHA-256 Hardware Machine ID."""
    return get_hardware_id()


def build_purchase_url(
    base_url: str,
    device_id: str | None = None,
    lang: str | None = None,
) -> str:
    """
    Appends `?device_id=<hashed_hwid>` (and optional `lang=he|en`) to the pricing/checkout URL cleanly
    (preserving any `#pricing` fragment per RFC 3986 and enforcing https://).
    """
    hwid = (device_id or get_device_id()).strip()
    parsed = urlparse(base_url)
    if parsed.scheme != "https" or not parsed.netloc:
        parsed = urlparse("https://refill-website-one.vercel.app/#pricing")
    clean_lang = (lang or "").strip().lower()
    strip_keys = {"device_id"}
    if clean_lang in ("he", "en"):
        strip_keys.add("lang")
    query_pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k not in strip_keys]
    query_pairs.append(("device_id", hwid))
    if clean_lang in ("he", "en"):
        query_pairs.append(("lang", clean_lang))
    new_query = urlencode(query_pairs)
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path or "/",
        parsed.params,
        new_query,
        parsed.fragment,
    ))


def invalidate_session_token() -> None:
    global _CACHED_TOKEN, _TOKEN_EXPIRES_AT
    with _TOKEN_LOCK:
        _CACHED_TOKEN = None
        _TOKEN_EXPIRES_AT = 0.0


def get_session_token(app_version: str = "2.0.0", timeout: float = 5.0) -> str | None:
    """Obtains a short-lived HMAC session JWT for endpoints that require session auth (e.g., /api/analytics)."""
    if not is_backend_configured():
        return None
    global _CACHED_TOKEN, _TOKEN_EXPIRES_AT
    now = time.time()
    device_id = get_device_id()
    with _TOKEN_LOCK:
        if _CACHED_TOKEN and now < (_TOKEN_EXPIRES_AT - 60):
            return _CACHED_TOKEN

        try:
            with _SESSION.post(
                f"{PROXY_BASE_URL}/api/auth/session",
                json={
                    "device_id": device_id,
                    "app_version": app_version,
                    "client": "refill-desktop",
                },
                headers={
                    "Content-Type": "application/json",
                    "X-Device-ID": device_id,
                },
                timeout=timeout,
                allow_redirects=False,
            ) as resp:
                if resp.status_code == 200:
                    data = safe_response_json(resp)
                    token = data.get("token")
                    expires_in = int(data.get("expires_in", 3600))
                    if isinstance(token, str) and token:
                        _CACHED_TOKEN = token
                        _TOKEN_EXPIRES_AT = time.time() + max(120, expires_in)
                        return _CACHED_TOKEN
        except Exception:
            pass
    return None


def _build_ai_headers(
    device_id: str,
    extra_headers: dict[str, str] | None = None,
    include_json_content_type: bool = True,
) -> dict[str, str]:
    """
    Builds headers for AI / Trial / License endpoints:
      - Always attaches `X-Device-ID: <sha256_hwid>`
      - If a Polar.sh license is activated, attaches `Authorization: Bearer <LICENSE_KEY>`
        (and `X-License-Activation-ID` if available).
    """
    headers: dict[str, str] = {
        "X-Device-ID": device_id,
    }
    if include_json_content_type:
        headers["Content-Type"] = "application/json"

    license_key, activation_id = _get_active_license_credentials()
    if license_key:
        headers["Authorization"] = f"Bearer {license_key}"
        if activation_id:
            headers["X-License-Activation-ID"] = activation_id

    if extra_headers:
        headers.update(extra_headers)
    return headers


def post_ai_proxy(
    path: str,
    payload: dict,
    timeout: float = 10.0,
    extra_headers: dict[str, str] | None = None,
) -> requests.Response | None:
    """
    Sends a POST request to an AI/trial/license endpoint with `X-Device-ID` and
    (when licensed) `Authorization: Bearer <LICENSE_KEY>`.
    Returns None gracefully if backend URL is unconfigured or unreachable.
    """
    if not is_backend_configured():
        return None
    device_id = get_device_id()
    url = f"{PROXY_BASE_URL}{path}"
    headers = _build_ai_headers(device_id, extra_headers=extra_headers, include_json_content_type=True)
    try:
        return _SESSION.post(
            url, json=payload, headers=headers, timeout=timeout, allow_redirects=False
        )
    except requests.RequestException:
        return None


def get_ai_proxy(
    path: str,
    timeout: float = 6.0,
    extra_headers: dict[str, str] | None = None,
) -> requests.Response | None:
    """
    Sends a GET request to an AI/trial endpoint with `X-Device-ID` and
    (when licensed) `Authorization: Bearer <LICENSE_KEY>`.
    """
    if not is_backend_configured():
        return None
    device_id = get_device_id()
    url = f"{PROXY_BASE_URL}{path}"
    headers = _build_ai_headers(device_id, extra_headers=extra_headers, include_json_content_type=False)
    try:
        return _SESSION.get(
            url, headers=headers, timeout=timeout, allow_redirects=False
        )
    except requests.RequestException:
        return None


def post_proxy(
    path: str,
    payload: dict,
    timeout: float = 10.0,
    app_version: str = "2.0.0",
    extra_headers: dict[str, str] | None = None,
) -> requests.Response | None:
    """
    Routes AI/trial/license paths via `X-Device-ID` + `Authorization: Bearer <LICENSE_KEY>`,
    and session-scoped paths (e.g. `/api/analytics`) via HMAC session JWT.
    """
    if not is_backend_configured():
        return None

    if path.startswith("/api/edit") or path.startswith("/api/vision") or path.startswith("/api/license"):
        return post_ai_proxy(path, payload, timeout=timeout, extra_headers=extra_headers)

    device_id = get_device_id()
    token = get_session_token(app_version=app_version, timeout=min(5.0, timeout))
    if not token:
        return None

    url = f"{PROXY_BASE_URL}{path}"
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "X-Device-ID": device_id,
    }
    if extra_headers:
        headers.update(extra_headers)

    try:
        resp = _SESSION.post(
            url, json=payload, headers=headers, timeout=timeout, allow_redirects=False
        )
        if resp.status_code == 401:
            invalidate_session_token()
            token = get_session_token(app_version=app_version, timeout=min(5.0, timeout))
            if not token:
                return resp
            resp.close()
            headers["Authorization"] = f"Bearer {token}"
            resp = _SESSION.post(
                url, json=payload, headers=headers, timeout=timeout, allow_redirects=False
            )
        return resp
    except requests.RequestException:
        return None


def fetch_quota_status(app_version: str = "2.0.0", timeout: float = 6.0) -> QuotaStatus | None:
    """
    Queries GET /api/edit on the Vercel proxy to retrieve the authoritative server-side
    `X-Trial-Remaining` / license status. Never reads or trusts any local counter file.
    Raises LicenseInvalidError if the backend returns HTTP 401 for an invalid/expired license.
    """
    if not is_backend_configured():
        return QuotaStatus(
            used=0,
            limit=FREE_TRIAL_LIMIT,
            remaining=None,
            licensed=False,
            synced=False,
            backend_configured=False,
        )

    resp = get_ai_proxy("/api/edit", timeout=timeout)
    if resp is None:
        return None

    try:
        raise_for_proxy_errors(resp)
        if resp.status_code == 200:
            return parse_quota_from_response(resp)
        return None
    finally:
        resp.close()


def consume_erase_edit(app_version: str = "2.0.0", timeout: float = 6.0) -> tuple[bool, QuotaStatus | None]:
    """
    Notifies POST /api/edit (`action: "erase"`) so the server enforces the trial / license
    status consistently across both Generative Fill and Object Erasure.

    - Raises QuotaExceededError on HTTP 402 (`TRIAL_EXHAUSTED`).
    - Raises LicenseInvalidError on HTTP 401 (`INVALID_LICENSE`).
    - Raises ProxyUnavailableError when unlicensed and backend is unconfigured, unreachable, or returns non-200.
    - Returns (True, QuotaStatus) on HTTP 200 OK.
    - Returns (False, None) gracefully ONLY when an active Pro license is in offline grace.
    """
    if not is_backend_configured():
        if has_active_license():
            return False, None
        raise ProxyUnavailableError("BACKEND_NOT_CONFIGURED")

    resp = post_ai_proxy("/api/edit", {"action": "erase"}, timeout=timeout)
    if resp is None:
        if has_active_license():
            return False, None
        raise ProxyUnavailableError("NETWORK_REQUIRED")

    try:
        quota_status = parse_quota_from_response(resp)
        raise_for_proxy_errors(resp, quota_status=quota_status)
        if resp.status_code == 200:
            return True, quota_status
        if has_active_license():
            return False, None
        raise ProxyUnavailableError(f"SERVER_ERROR_{resp.status_code}")
    finally:
        resp.close()
