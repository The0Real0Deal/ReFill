/**
 * Server-Side Free Trial (Supabase `device_trials`) & Polar.sh License Enforcement.
 *
 * Verification flow BEFORE calling Gemini:
 *  1. If a License Key is provided (`Authorization: Bearer <LICENSE_KEY>` or `X-License-Key`):
 *     - Validate strictly against Polar.sh Customer Portal API.
 *     - If valid & active -> allow request (`licensed: true`).
 *     - If invalid, revoked, or expired -> reject immediately with HTTP 401 Unauthorized.
 *  2. If NO License Key is provided (Free Trial mode):
 *     - Require deterministic SHA-256 `X-Device-ID`.
 *     - Check `public.device_trials` in Supabase:
 *       * New device: enforce max 2 new trial devices per hashed IP (`ip_hash`) per 30 days,
 *         create row with `uses_remaining = FREE_TRIAL_LIMIT`, decrement by 1, and allow request.
 *       * Existing device with `uses_remaining > 0`: decrement by 1 and allow request.
 *       * Existing device with `uses_remaining <= 0`: reject with HTTP 402 Payment Required (`TRIAL_EXHAUSTED`).
 *     - Always expose `X-Trial-Remaining` response header for the desktop client UI.
 *     - Refund 1 credit if the upstream Gemini API errors/times out after decrementing.
 */

const crypto = require("node:crypto");
const { constantTimeEqual, getClientIp, verifySessionToken } = require("./security");

const FREE_TRIAL_LIMIT = Math.max(
  1,
  Number.parseInt(process.env.FREE_TRIAL_LIMIT || process.env.FREE_QUOTA_LIMIT || "12", 10) || 12
);
const TRIAL_MAX_DEVICES_PER_IP = Math.max(
  1,
  Number.parseInt(process.env.TRIAL_MAX_DEVICES_PER_IP || "2", 10) || 2
);
const TRIAL_IP_WINDOW_DAYS = Math.max(
  1,
  Number.parseInt(process.env.TRIAL_IP_WINDOW_DAYS || "30", 10) || 30
);

const POLAR_API_BASE = "https://api.polar.sh/v1/customer-portal/license-keys";
const POLAR_ORGANIZATION_ID = (
  process.env.POLAR_ORGANIZATION_ID || "7b0d37dd-7413-491f-9599-ad0320f05a59"
).trim();
const POLAR_BENEFIT_ID = (
  process.env.POLAR_BENEFIT_ID || "c88a725d-6287-445c-81d9-3dac70cef190"
).trim();

const DEVICE_ID_RE = /^[a-zA-Z0-9_-]{8,128}$/;
const LICENSE_KEY_RE = /^[a-zA-Z0-9_-]{6,128}$/;
const JWT_SHAPE_RE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
// Strips whitespace, surrounding quotes, and invisible Unicode BiDi / zero-width chars copied from RTL emails
const INVISIBLE_KEY_CHARS_RE = /[\s"'`\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]+/g;

function cleanLicenseKey(raw) {
  if (typeof raw !== "string") return "";
  return raw.replace(INVISIBLE_KEY_CHARS_RE, "");
}

// Warm-instance cache for verified Polar.sh licenses (5 min TTL)
const LICENSE_CACHE = new Map();
const LICENSE_CACHE_TTL_MS = 5 * 60 * 1000;
const MAX_LICENSE_CACHE_ENTRIES = 2000;

// In-memory fallback `device_trials` map for local dev/testing when Supabase is unset
// deviceId -> { device_id, uses_remaining, created_at, last_used_at, ip_hash }
const MEMORY_TRIAL_STORE = new Map();
let _warnedMemoryFallback = false;
let _warnedMissingIpSalt = false;

function isProductionRuntime() {
  return (
    process.env.VERCEL === "1" ||
    process.env.VERCEL_ENV === "production" ||
    process.env.NODE_ENV === "production"
  );
}

function assertTrialStoreAvailable() {
  if (!getSupabaseConfig() && isProductionRuntime() && process.env.ALLOW_MEMORY_TRIAL_STORE !== "true") {
    throw new Error("Supabase trial store is not configured in production");
  }
}

function getSupabaseConfig() {
  const url = (process.env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
  const key = (
    process.env.SUPABASE_SERVICE_ROLE_KEY ||
    process.env.SUPABASE_SECRET_KEY ||
    ""
  ).trim();
  if (url && key) {
    return { url, key };
  }
  return null;
}

function getStorageBackendName() {
  return getSupabaseConfig() ? "supabase" : "memory";
}

function hashClientIp(req) {
  const ip = getClientIp(req);
  const configuredSalt = (
    process.env.IP_HASH_SALT ||
    process.env.SESSION_SIGNING_SECRET ||
    ""
  ).trim();
  if (!configuredSalt && isProductionRuntime() && !_warnedMissingIpSalt) {
    _warnedMissingIpSalt = true;
    console.error("[ReFill Security] IP_HASH_SALT is not configured in production!");
  }
  const salt = configuredSalt || "refill-ip-salt-v1";
  return crypto
    .createHash("sha256")
    .update(`${salt}:${ip}`)
    .digest("hex");
}

async function supabaseFetch(path, options = {}) {
  const cfg = getSupabaseConfig();
  if (!cfg) throw new Error("Supabase not configured");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    return await fetch(`${cfg.url}${path}`, {
      ...options,
      headers: {
        apikey: cfg.key,
        Authorization: `Bearer ${cfg.key}`,
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Reads current remaining free trial uses WITHOUT creating a record or decrementing.
 */
async function peekDeviceTrial(deviceId, ipHash) {
  const sb = getSupabaseConfig();
  const windowCutoffIso = new Date(
    Date.now() - TRIAL_IP_WINDOW_DAYS * 24 * 60 * 60 * 1000
  ).toISOString();

  if (sb) {
    const encodedDev = encodeURIComponent(deviceId);
    const resp = await supabaseFetch(
      `/rest/v1/device_trials?device_id=eq.${encodedDev}&select=device_id,uses_remaining`,
      { method: "GET" }
    );
    if (!resp.ok) {
      throw new Error(`Supabase read failed (${resp.status})`);
    }
    const rows = await resp.json();
    if (Array.isArray(rows) && rows.length > 0) {
      const rem = Math.max(0, Number.parseInt(String(rows[0].uses_remaining ?? 0), 10) || 0);
      return { exists: true, usesRemaining: rem, ipLimited: false };
    }

    // New device: check 30-day IP cap without writing
    const encodedIp = encodeURIComponent(ipHash);
    const ipResp = await supabaseFetch(
      `/rest/v1/device_trials?ip_hash=eq.${encodedIp}&created_at=gte.${encodeURIComponent(windowCutoffIso)}&select=device_id`,
      { method: "GET" }
    );
    if (!ipResp.ok) {
      throw new Error(`Supabase IP check failed (${ipResp.status})`);
    }
    const ipRows = await ipResp.json();
    const recentCount = Array.isArray(ipRows) ? ipRows.length : 0;
    if (recentCount >= TRIAL_MAX_DEVICES_PER_IP) {
      return { exists: false, usesRemaining: 0, ipLimited: true };
    }
    return { exists: false, usesRemaining: FREE_TRIAL_LIMIT, ipLimited: false };
  }

  assertTrialStoreAvailable();
  if (!_warnedMemoryFallback) {
    _warnedMemoryFallback = true;
    console.warn(
      "[ReFill Trial] SUPABASE_URL is not configured; using ephemeral in-memory device_trials store."
    );
  }

  const existing = MEMORY_TRIAL_STORE.get(deviceId);
  if (existing) {
    return { exists: true, usesRemaining: Math.max(0, existing.uses_remaining), ipLimited: false };
  }

  const cutoffMs = Date.now() - TRIAL_IP_WINDOW_DAYS * 24 * 60 * 60 * 1000;
  let recentForIp = 0;
  for (const row of MEMORY_TRIAL_STORE.values()) {
    if (row.ip_hash === ipHash && Date.parse(row.created_at) >= cutoffMs) {
      recentForIp += 1;
    }
  }
  if (recentForIp >= TRIAL_MAX_DEVICES_PER_IP) {
    return { exists: false, usesRemaining: 0, ipLimited: true };
  }
  return { exists: false, usesRemaining: FREE_TRIAL_LIMIT, ipLimited: false };
}

/**
 * Atomically checks, creates (if new + within IP 30-day limit), and decrements 1 trial use
 * in `device_trials` BEFORE calling Gemini.
 */
async function consumeDeviceTrial(deviceId, ipHash) {
  const sb = getSupabaseConfig();
  if (sb) {
    // 1. Prefer atomic PostgreSQL RPC (advisory-locked against race conditions)
    const rpcResp = await supabaseFetch("/rest/v1/rpc/consume_device_trial", {
      method: "POST",
      body: JSON.stringify({
        p_device_id: deviceId,
        p_ip_hash: ipHash,
        p_default_uses: FREE_TRIAL_LIMIT,
        p_max_devices_per_ip: TRIAL_MAX_DEVICES_PER_IP,
      }),
    });
    if (rpcResp.ok) {
      const payload = await rpcResp.json();
      const row = Array.isArray(payload) ? payload[0] : payload;
      if (row && typeof row.allowed === "boolean") {
        return {
          allowed: row.allowed,
          status: String(row.status || (row.allowed ? "CONSUMED" : "TRIAL_EXHAUSTED")),
          usesRemaining: Math.max(0, Number.parseInt(String(row.uses_remaining ?? 0), 10) || 0),
        };
      }
    }

    // 2. Direct PostgREST fallback when only the `device_trials` table exists (with optimistic-lock retry)
    const encodedDev = encodeURIComponent(deviceId);
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const nowIso = new Date().toISOString();
      const getResp = await supabaseFetch(
        `/rest/v1/device_trials?device_id=eq.${encodedDev}&select=device_id,uses_remaining`,
        { method: "GET" }
      );
      if (!getResp.ok) {
        throw new Error(`Supabase read failed (${getResp.status})`);
      }
      const rows = await getResp.json();

      if (!Array.isArray(rows) || rows.length === 0) {
        const cutoffIso = new Date(
          Date.now() - TRIAL_IP_WINDOW_DAYS * 24 * 60 * 60 * 1000
        ).toISOString();
        const ipResp = await supabaseFetch(
          `/rest/v1/device_trials?ip_hash=eq.${encodeURIComponent(ipHash)}&created_at=gte.${encodeURIComponent(cutoffIso)}&select=device_id`,
          { method: "GET" }
        );
        if (!ipResp.ok) {
          throw new Error(`Supabase IP rate check failed (${ipResp.status})`);
        }
        const ipRows = await ipResp.json();
        if (Array.isArray(ipRows) && ipRows.length >= TRIAL_MAX_DEVICES_PER_IP) {
          return { allowed: false, status: "TRIAL_IP_LIMIT_EXCEEDED", usesRemaining: 0 };
        }

        const nextRem = Math.max(0, FREE_TRIAL_LIMIT - 1);
        const insResp = await supabaseFetch("/rest/v1/device_trials", {
          method: "POST",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify({
            device_id: deviceId,
            uses_remaining: nextRem,
            created_at: nowIso,
            last_used_at: nowIso,
            ip_hash: ipHash,
          }),
        });
        if (insResp.status === 409 && attempt === 0) {
          continue;
        }
        if (!insResp.ok) {
          throw new Error(`Supabase insert failed (${insResp.status})`);
        }
        return { allowed: true, status: "CREATED_AND_CONSUMED", usesRemaining: nextRem };
      }

      const currentRem = Math.max(0, Number.parseInt(String(rows[0].uses_remaining ?? 0), 10) || 0);
      if (currentRem <= 0) {
        return { allowed: false, status: "TRIAL_EXHAUSTED", usesRemaining: 0 };
      }

      const nextRem = currentRem - 1;
      const patchResp = await supabaseFetch(
        `/rest/v1/device_trials?device_id=eq.${encodedDev}&uses_remaining=eq.${currentRem}`,
        {
          method: "PATCH",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify({
            uses_remaining: nextRem,
            last_used_at: nowIso,
          }),
        }
      );
      if (!patchResp.ok) {
        throw new Error(`Supabase update failed (${patchResp.status})`);
      }
      const updated = await patchResp.json();
      if (Array.isArray(updated) && updated.length > 0) {
        return { allowed: true, status: "CONSUMED", usesRemaining: nextRem };
      }
      // Concurrent modification (0 rows updated): retry once
    }
    throw new Error("Supabase concurrent trial update conflict");
  }

  // In-memory store (local dev/tests)
  assertTrialStoreAvailable();
  const nowIso = new Date().toISOString();
  const existing = MEMORY_TRIAL_STORE.get(deviceId);
  if (!existing) {
    const cutoffMs = Date.now() - TRIAL_IP_WINDOW_DAYS * 24 * 60 * 60 * 1000;
    let recentForIp = 0;
    for (const row of MEMORY_TRIAL_STORE.values()) {
      if (row.ip_hash === ipHash && Date.parse(row.created_at) >= cutoffMs) {
        recentForIp += 1;
      }
    }
    if (recentForIp >= TRIAL_MAX_DEVICES_PER_IP) {
      return { allowed: false, status: "TRIAL_IP_LIMIT_EXCEEDED", usesRemaining: 0 };
    }

    const nextRem = Math.max(0, FREE_TRIAL_LIMIT - 1);
    MEMORY_TRIAL_STORE.set(deviceId, {
      device_id: deviceId,
      uses_remaining: nextRem,
      created_at: nowIso,
      last_used_at: nowIso,
      ip_hash: ipHash,
    });
    return { allowed: true, status: "CREATED_AND_CONSUMED", usesRemaining: nextRem };
  }

  if (existing.uses_remaining <= 0) {
    return { allowed: false, status: "TRIAL_EXHAUSTED", usesRemaining: 0 };
  }

  existing.uses_remaining -= 1;
  existing.last_used_at = nowIso;
  return { allowed: true, status: "CONSUMED", usesRemaining: existing.uses_remaining };
}

/**
 * Refunds 1 trial credit when the upstream Gemini API fails after decrementing.
 */
async function refundDeviceTrial(deviceId) {
  const sb = getSupabaseConfig();
  if (sb) {
    try {
      const rpcResp = await supabaseFetch("/rest/v1/rpc/refund_device_trial", {
        method: "POST",
        body: JSON.stringify({
          p_device_id: deviceId,
          p_max_uses: FREE_TRIAL_LIMIT,
        }),
      });
      if (rpcResp.ok) {
        const val = await rpcResp.json();
        return Math.max(0, Number.parseInt(String(val ?? 0), 10) || 0);
      }

      const encodedDev = encodeURIComponent(deviceId);
      const getResp = await supabaseFetch(
        `/rest/v1/device_trials?device_id=eq.${encodedDev}&select=uses_remaining`,
        { method: "GET" }
      );
      if (getResp.ok) {
        const rows = await getResp.json();
        if (Array.isArray(rows) && rows.length > 0) {
          const cur = Math.max(0, Number.parseInt(String(rows[0].uses_remaining ?? 0), 10) || 0);
          const refunded = Math.min(FREE_TRIAL_LIMIT, cur + 1);
          await supabaseFetch(`/rest/v1/device_trials?device_id=eq.${encodedDev}`, {
            method: "PATCH",
            body: JSON.stringify({
              uses_remaining: refunded,
              last_used_at: new Date().toISOString(),
            }),
          });
          return refunded;
        }
      }
    } catch {
      return null;
    }
    return null;
  }

  assertTrialStoreAvailable();
  const existing = MEMORY_TRIAL_STORE.get(deviceId);
  if (existing) {
    existing.uses_remaining = Math.min(FREE_TRIAL_LIMIT, existing.uses_remaining + 1);
    existing.last_used_at = new Date().toISOString();
    return existing.uses_remaining;
  }
  return null;
}

function verifyPolarPayload(data, requireActivationId = false) {
  if (!data || typeof data !== "object") {
    return { valid: false, statusCode: "invalid", reason: "Invalid response payload", activationId: "" };
  }

  const nested = data.license_key && typeof data.license_key === "object" ? data.license_key : null;
  const lkObj = nested || data;
  let activationId = "";
  if (nested) {
    activationId = String(data.id || "").trim();
  } else if (data.activation && typeof data.activation === "object") {
    activationId = String(data.activation.id || "").trim();
  }

  const lkStatus = String(lkObj.status || "").trim().toLowerCase();
  if (lkStatus !== "granted") {
    return {
      valid: false,
      statusCode: lkStatus === "expired" ? "expired" : "revoked",
      reason: `License status is '${lkStatus || "unknown"}'`,
      licenseStatus: lkStatus,
      activationId: "",
    };
  }

  const benefitId = String(lkObj.benefit_id || "").trim();
  if (POLAR_BENEFIT_ID && benefitId !== POLAR_BENEFIT_ID) {
    return {
      valid: false,
      statusCode: "benefit_mismatch",
      reason: "License key does not belong to ReFill Pro",
      licenseStatus: lkStatus,
      activationId: "",
    };
  }

  const orgId = String(lkObj.organization_id || "").trim();
  if (POLAR_ORGANIZATION_ID && orgId && orgId !== POLAR_ORGANIZATION_ID) {
    return {
      valid: false,
      statusCode: "benefit_mismatch",
      reason: "License key organization mismatch",
      licenseStatus: lkStatus,
      activationId: "",
    };
  }

  const expiresAt = lkObj.expires_at;
  let expiresAtMs = null;
  if (expiresAt !== null && expiresAt !== undefined && String(expiresAt).trim() !== "") {
    const expMs = Date.parse(String(expiresAt));
    if (!Number.isFinite(expMs) || expMs <= Date.now()) {
      return {
        valid: false,
        statusCode: "expired",
        reason: "License key has expired",
        licenseStatus: "expired",
        activationId: "",
      };
    }
    expiresAtMs = expMs;
  }

  const limitActivations = Number(lkObj.limit_activations || 0);
  if ((requireActivationId || (Number.isFinite(limitActivations) && limitActivations > 0)) && !activationId) {
    return {
      valid: false,
      statusCode: requireActivationId ? "invalid" : "activation_required",
      reason: requireActivationId
        ? "Missing activation_id from Polar.sh"
        : "Device activation_id is required for this license",
      licenseStatus: lkStatus,
      activationId: "",
    };
  }

  return {
    valid: true,
    statusCode: "granted",
    reason: "Active",
    licenseStatus: lkStatus,
    activationId,
    expiresAtMs,
  };
}

async function verifyPolarLicense(licenseKey, activationId = "") {
  const cleanKey = cleanLicenseKey(licenseKey);
  const cleanAct = String(activationId || "").trim();
  if (!cleanKey || !LICENSE_KEY_RE.test(cleanKey)) {
    return { valid: false, statusCode: "invalid", reason: "Malformed license key" };
  }

  const cacheKey = crypto
    .createHash("sha256")
    .update(`${cleanKey}::${cleanAct}`)
    .digest("hex");

  const now = Date.now();
  const cached = LICENSE_CACHE.get(cacheKey);
  if (cached && cached.expiresAt > now) {
    return cached.result;
  }

  if (LICENSE_CACHE.size >= MAX_LICENSE_CACHE_ENTRIES) {
    for (const [k, entry] of LICENSE_CACHE.entries()) {
      if (entry.expiresAt <= now) LICENSE_CACHE.delete(k);
    }
    while (LICENSE_CACHE.size >= MAX_LICENSE_CACHE_ENTRIES) {
      const oldestKey = LICENSE_CACHE.keys().next().value;
      if (oldestKey === undefined) break;
      LICENSE_CACHE.delete(oldestKey);
    }
  }

  const body = {
    key: cleanKey,
    organization_id: POLAR_ORGANIZATION_ID,
  };
  if (cleanAct) {
    body.activation_id = cleanAct;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const resp = await fetch(`${POLAR_API_BASE}/validate`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
      signal: controller.signal,
    });

    if (resp.status >= 500 || resp.status === 429) {
      return {
        valid: false,
        transient: true,
        statusCode: "network_error",
        reason: "License server temporarily unavailable",
      };
    }

    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }

    if (resp.status !== 200) {
      return {
        valid: false,
        transient: false,
        statusCode: resp.status === 404 ? "invalid" : "revoked",
        reason: data?.detail || data?.error || `Polar HTTP ${resp.status}`,
      };
    }

    const check = verifyPolarPayload(data, false);
    if (check.valid) {
      const cacheUntil =
        typeof check.expiresAtMs === "number"
          ? Math.min(now + LICENSE_CACHE_TTL_MS, check.expiresAtMs)
          : now + LICENSE_CACHE_TTL_MS;
      if (cacheUntil > now) {
        LICENSE_CACHE.set(cacheKey, {
          result: check,
          expiresAt: cacheUntil,
        });
      }
    }
    return check;
  } catch {
    return {
      valid: false,
      transient: true,
      statusCode: "network_error",
      reason: "Unable to contact Polar.sh",
    };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Extracts caller identity, device_id, optional session JWT, and optional license key:
 *  - `Authorization: Bearer <LICENSE_KEY>` (any non-JWT Bearer token) -> licenseKey
 *  - `Authorization: Bearer <HS256_SESSION_JWT>` or `X-Session-Token` -> session token
 *  - `X-License-Key` -> licenseKey (backward-compatible alias)
 *  - `X-Device-ID` -> deterministic SHA-256 machine ID
 */
function extractCallerIdentity(req) {
  const adminKeyHeader = req.headers["x-admin-key"];
  const adminKeyEnv = process.env.ADMIN_API_KEY;
  if (
    typeof adminKeyHeader === "string" &&
    adminKeyHeader.length > 0 &&
    typeof adminKeyEnv === "string" &&
    adminKeyEnv.length >= 16
  ) {
    if (constantTimeEqual(adminKeyHeader, adminKeyEnv)) {
      return {
        ok: true,
        isAdmin: true,
        deviceId: String(req.headers["x-device-id"] || "admin").trim(),
        licenseKey: "",
        activationId: "",
      };
    }
    return { ok: false, status: 401, error: "Invalid admin credentials" };
  }

  let licenseKey = cleanLicenseKey(req.headers["x-license-key"] || "");
  const activationId = String(req.headers["x-license-activation-id"] || "").trim();
  let sessionSub = "";

  const authHeader = String(req.headers.authorization || "").trim();
  if (authHeader.startsWith("Bearer ")) {
    const bearer = authHeader.slice(7).trim();
    if (bearer) {
      if (JWT_SHAPE_RE.test(bearer)) {
        const secret = process.env.SESSION_SIGNING_SECRET;
        if (secret && secret.length >= 16) {
          const claims = verifySessionToken(bearer, secret);
          if (!claims) {
            return { ok: false, status: 401, error: "Invalid or expired session token" };
          }
          sessionSub = claims.sub;
        }
      } else if (!licenseKey) {
        licenseKey = cleanLicenseKey(bearer);
      }
    }
  }

  const xSession = String(req.headers["x-session-token"] || "").trim();
  if (xSession && !sessionSub && process.env.SESSION_SIGNING_SECRET) {
    const claims = verifySessionToken(xSession, process.env.SESSION_SIGNING_SECRET);
    if (claims) {
      sessionSub = claims.sub;
    }
  }

  const rawDeviceId = String(req.headers["x-device-id"] || "").trim();
  const deviceId = rawDeviceId || sessionSub;

  if (rawDeviceId && !DEVICE_ID_RE.test(rawDeviceId)) {
    return { ok: false, status: 400, error: "Invalid X-Device-ID header" };
  }
  if (rawDeviceId && sessionSub && rawDeviceId !== sessionSub) {
    return { ok: false, status: 403, error: "X-Device-ID mismatch with session token" };
  }
  if (!deviceId && !licenseKey) {
    return { ok: false, status: 400, error: "Missing X-Device-ID header" };
  }

  return {
    ok: true,
    isAdmin: false,
    deviceId: deviceId || "licensed-client",
    licenseKey,
    activationId,
  };
}

function applyTrialHeaders(res, summary) {
  if (!summary) return;
  if (summary.licensed) {
    res.setHeader("X-License-Active", "true");
    res.setHeader("X-Quota-Limit", String(summary.limit ?? FREE_TRIAL_LIMIT));
  } else {
    const rem = Math.max(0, Number(summary.usesRemaining ?? summary.remaining ?? 0));
    const lim = Math.max(1, Number(summary.limit ?? FREE_TRIAL_LIMIT));
    const used = Math.max(0, lim - rem);
    res.setHeader("X-License-Active", "false");
    res.setHeader("X-Trial-Remaining", String(rem));
    res.setHeader("X-Quota-Remaining", String(rem));
    res.setHeader("X-Quota-Limit", String(lim));
    res.setHeader("X-Quota-Used", String(used));
  }
}

function buildTrialSummary({ licensed, usesRemaining, limit = FREE_TRIAL_LIMIT, ipLimited = false }) {
  if (licensed) {
    return {
      licensed: true,
      uses_remaining: null,
      trial_remaining: null,
      used: 0,
      limit,
      remaining: limit,
      ip_limited: false,
    };
  }
  const rem = Math.max(0, Number(usesRemaining ?? 0));
  return {
    licensed: false,
    uses_remaining: rem,
    trial_remaining: rem,
    used: Math.max(0, limit - rem),
    limit,
    remaining: rem,
    ip_limited: Boolean(ipLimited),
  };
}

/**
 * Executes the exact verification flow BEFORE calling Gemini:
 *  1. License Key provided -> validate against Polar.sh; invalid/expired => 401 Unauthorized.
 *  2. No License Key -> check/create/decrement `device_trials` in Supabase with 2-devices/30d IP cap;
 *     exhausted => 402 Payment Required (`TRIAL_EXHAUSTED`).
 */
async function authorizeAndConsumeTrial(req) {
  const caller = extractCallerIdentity(req);
  if (!caller.ok) {
    return {
      allowed: false,
      status: caller.status,
      payload: { error: caller.error },
    };
  }

  if (caller.isAdmin) {
    return {
      allowed: true,
      deviceId: caller.deviceId,
      licensed: true,
      consumedTrial: false,
      summary: buildTrialSummary({ licensed: true }),
    };
  }

  // Step 1: License Key provided -> verify strictly; reject with 401 if invalid/expired, 503 if Polar is down
  if (caller.licenseKey) {
    const licCheck = await verifyPolarLicense(caller.licenseKey, caller.activationId);
    if (!licCheck.valid) {
      if (licCheck.transient) {
        return {
          allowed: false,
          status: 503,
          deviceId: caller.deviceId,
          licensed: false,
          consumedTrial: false,
          payload: {
            error: "LICENSE_SERVICE_UNAVAILABLE",
            status_code: "network_error",
            message: licCheck.reason || "License verification service temporarily unavailable.",
          },
        };
      }
      return {
        allowed: false,
        status: 401,
        deviceId: caller.deviceId,
        licensed: false,
        consumedTrial: false,
        payload: {
          error: "INVALID_LICENSE",
          status_code: licCheck.statusCode || "invalid",
          message: licCheck.reason || "License key is invalid or expired.",
        },
      };
    }
    return {
      allowed: true,
      deviceId: caller.deviceId,
      licensed: true,
      consumedTrial: false,
      summary: buildTrialSummary({ licensed: true }),
    };
  }

  // Step 2: Free Trial mode (no License Key) -> enforce Supabase `device_trials` + IP 30d limit
  const ipHash = hashClientIp(req);
  const trial = await consumeDeviceTrial(caller.deviceId, ipHash);

  if (!trial.allowed) {
    const summary = buildTrialSummary({
      licensed: false,
      usesRemaining: 0,
      ipLimited: trial.status === "TRIAL_IP_LIMIT_EXCEEDED",
    });

    if (trial.status === "TRIAL_IP_LIMIT_EXCEEDED") {
      return {
        allowed: false,
        status: 402,
        deviceId: caller.deviceId,
        licensed: false,
        consumedTrial: false,
        summary,
        payload: {
          error: "TRIAL_EXHAUSTED",
          reason: "TRIAL_IP_LIMIT_EXCEEDED",
          uses_remaining: 0,
          trial_remaining: 0,
          used: FREE_TRIAL_LIMIT,
          limit: FREE_TRIAL_LIMIT,
          message: `Maximum free trial devices reached for this network (${TRIAL_MAX_DEVICES_PER_IP} per ${TRIAL_IP_WINDOW_DAYS} days). Please activate a license key.`,
        },
      };
    }

    return {
      allowed: false,
      status: 402,
      deviceId: caller.deviceId,
      licensed: false,
      consumedTrial: false,
      summary,
      payload: {
        error: "TRIAL_EXHAUSTED",
        uses_remaining: 0,
        trial_remaining: 0,
        used: FREE_TRIAL_LIMIT,
        limit: FREE_TRIAL_LIMIT,
      },
    };
  }

  return {
    allowed: true,
    deviceId: caller.deviceId,
    licensed: false,
    consumedTrial: true,
    summary: buildTrialSummary({
      licensed: false,
      usesRemaining: trial.usesRemaining,
    }),
  };
}

function clearCachedLicense(licenseKey, activationId = "") {
  const cleanKey = cleanLicenseKey(licenseKey);
  const cleanAct = String(activationId || "").trim();
  if (!cleanKey) return;

  const keysToDelete = [
    crypto.createHash("sha256").update(`${cleanKey}::${cleanAct}`).digest("hex"),
    crypto.createHash("sha256").update(`${cleanKey}::`).digest("hex"),
  ];
  for (const k of keysToDelete) {
    LICENSE_CACHE.delete(k);
  }
}

function resetMemoryQuotaStoreForTests() {
  MEMORY_TRIAL_STORE.clear();
  LICENSE_CACHE.clear();
}

module.exports = {
  FREE_TRIAL_LIMIT,
  FREE_QUOTA_LIMIT: FREE_TRIAL_LIMIT,
  TRIAL_MAX_DEVICES_PER_IP,
  TRIAL_IP_WINDOW_DAYS,
  POLAR_API_BASE,
  POLAR_ORGANIZATION_ID,
  POLAR_BENEFIT_ID,
  LICENSE_KEY_RE,
  cleanLicenseKey,
  isProductionRuntime,
  getStorageBackendName,
  hashClientIp,
  peekDeviceTrial,
  consumeDeviceTrial,
  refundDeviceTrial,
  verifyPolarPayload,
  verifyPolarLicense,
  clearCachedLicense,
  extractCallerIdentity,
  applyTrialHeaders,
  buildTrialSummary,
  authorizeAndConsumeTrial,
  resetMemoryQuotaStoreForTests,
};
