/**
 * ReFill AI Edit, Server-Tracked Free Trial & Polar.sh License Endpoint (/api/edit)
 *
 * - GET  /api/edit: Returns authoritative server-side trial/license status
 *                   with `X-Trial-Remaining` header (never mutates `device_trials`).
 * - POST /api/edit:
 *     1. If `Authorization: Bearer <LICENSE_KEY>` (or `X-License-Key`) is sent:
 *        - Valid & active Polar.sh license -> proceed.
 *        - Invalid or expired license -> reject immediately with `401 Unauthorized`.
 *     2. If no license key (Free Trial mode):
 *        - Enforce `device_trials` in Supabase (12 free uses, max 2 new trial devices
 *          per hashed IP per 30 days).
 *        - Decrement `uses_remaining` before Gemini; if `uses_remaining <= 0`, reject
 *          with `402 Payment Required` (`TRIAL_EXHAUSTED`) without calling Gemini.
 *        - Refund 1 credit if Gemini fails/times out so server errors never waste a trial edit.
 *     3. Always include `X-Trial-Remaining` in response headers.
 */

const {
  applySecurityHeaders,
  enforceCors,
  getClientIp,
  checkRateLimit,
  readJsonBody,
  requirePostJson,
} = require("./_lib/security");

const {
  FREE_TRIAL_LIMIT,
  hashClientIp,
  peekDeviceTrial,
  refundDeviceTrial,
  verifyPolarLicense,
  extractCallerIdentity,
  applyTrialHeaders,
  buildTrialSummary,
  authorizeAndConsumeTrial,
} = require("./_lib/quota");

const ALLOWED_FONTS = new Set([
  "Arial",
  "Calibri",
  "David",
  "Segoe UI",
  "Tahoma",
  "Times New Roman",
  "Verdana",
  "Courier New",
  "FrankRuehl",
]);

const BASE64_RE = /^[A-Za-z0-9+/=]+$/;
const MAX_IMAGE_B64_CHARS = 1_600_000; // ~1.2 MB decoded

const GEMINI_MODEL_URL =
  "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent";

const VISION_PROMPT =
  "Read the exact text/number inside the red rectangle in this document crop, and identify its closest matching font. " +
  "Return ONLY a JSON object with keys:\n" +
  '{"orig_text": "exact string inside the red box", ' +
  '"font_family": one of ["Arial", "Calibri", "David", "Segoe UI", "Tahoma", "Times New Roman", "Verdana", "Courier New", "FrankRuehl"], ' +
  '"bold": boolean}';

async function handleGetTrialStatus(req, res) {
  const ip = getClientIp(req);
  const ipRl = checkRateLimit(`edit:status:ip:${ip}`, 60, 60_000);
  res.setHeader("X-RateLimit-Remaining", String(ipRl.remaining));
  if (!ipRl.allowed) {
    res.setHeader("Retry-After", String(ipRl.retryAfterSec));
    return res.status(429).json({ error: "Rate limit exceeded" });
  }

  const caller = extractCallerIdentity(req);
  if (!caller.ok) {
    return res.status(caller.status).json({ error: caller.error });
  }

  if (caller.isAdmin) {
    const summary = buildTrialSummary({ licensed: true });
    applyTrialHeaders(res, summary);
    return res.status(200).json({ ...summary, quota: summary });
  }

  if (caller.licenseKey) {
    const check = await verifyPolarLicense(caller.licenseKey, caller.activationId);
    if (!check.valid) {
      if (check.transient) {
        return res.status(503).json({
          error: "LICENSE_SERVICE_UNAVAILABLE",
          status_code: "network_error",
          message: check.reason || "License verification service temporarily unavailable.",
        });
      }
      return res.status(401).json({
        error: "INVALID_LICENSE",
        status_code: check.statusCode || "invalid",
        message: check.reason || "License key is invalid or expired.",
      });
    }
    const summary = buildTrialSummary({ licensed: true });
    applyTrialHeaders(res, summary);
    return res.status(200).json({ ...summary, quota: summary });
  }

  try {
    const ipHash = hashClientIp(req);
    const peek = await peekDeviceTrial(caller.deviceId, ipHash);
    const summary = buildTrialSummary({
      licensed: false,
      usesRemaining: peek.usesRemaining,
      limit: FREE_TRIAL_LIMIT,
      ipLimited: peek.ipLimited,
    });
    applyTrialHeaders(res, summary);
    return res.status(200).json({ ...summary, quota: summary });
  } catch {
    return res.status(503).json({ error: "Trial store temporarily unavailable" });
  }
}

async function handlePostEdit(req, res) {
  if (!requirePostJson(req, res)) return;

  const ip = getClientIp(req);
  const ipRl = checkRateLimit(`edit:ip:${ip}`, 30, 60_000);
  res.setHeader("X-RateLimit-Remaining", String(ipRl.remaining));
  if (!ipRl.allowed) {
    res.setHeader("Retry-After", String(ipRl.retryAfterSec));
    return res.status(429).json({ error: "Rate limit exceeded" });
  }

  let body;
  try {
    body = await readJsonBody(req, 2 * 1024 * 1024);
  } catch (err) {
    return res
      .status(err.statusCode || 400)
      .json({ error: err.message || "Invalid request" });
  }

  const action = String(body.action || "vision").trim().toLowerCase();
  if (action !== "vision" && action !== "erase") {
    return res.status(400).json({ error: "Invalid action" });
  }

  // Validate vision payload BEFORE decrementing trial uses so malformed requests never burn credits
  let imageB64 = "";
  let mimeType = "image/png";
  if (action !== "erase") {
    const apiKeyCheck = process.env.GEMINI_API_KEY;
    if (!apiKeyCheck) {
      return res.status(503).json({ error: "Vision service unavailable" });
    }
    const { image_b64, mime_type } = body;
    if (
      typeof image_b64 !== "string" ||
      image_b64.length < 32 ||
      image_b64.length > MAX_IMAGE_B64_CHARS ||
      !BASE64_RE.test(image_b64)
    ) {
      return res.status(400).json({ error: "Invalid image_b64 payload" });
    }
    if (mime_type !== undefined && mime_type !== "image/png" && mime_type !== "image/jpeg") {
      return res.status(400).json({ error: "Unsupported mime_type" });
    }
    mimeType = mime_type === "image/jpeg" ? "image/jpeg" : "image/png";
    const hasValidMagic =
      (mimeType === "image/png" && image_b64.startsWith("iVBORw0KGgo")) ||
      (mimeType === "image/jpeg" && image_b64.startsWith("/9j/"));
    if (!hasValidMagic) {
      return res.status(400).json({ error: "Unsupported or corrupted image format" });
    }
    imageB64 = image_b64;
  }

  // Execute exact Polar.sh License / Supabase device_trials verification BEFORE calling Gemini
  let authz;
  try {
    authz = await authorizeAndConsumeTrial(req);
  } catch {
    return res.status(503).json({ error: "Trial verification service unavailable" });
  }

  if (!authz.allowed) {
    if (authz.summary) {
      applyTrialHeaders(res, authz.summary);
    }
    return res.status(authz.status || 402).json(authz.payload);
  }

  // Object Erasure action: already authorized & decremented above
  if (action === "erase") {
    applyTrialHeaders(res, authz.summary);
    return res.status(200).json({
      ok: true,
      action: "erase",
      trial_remaining: authz.summary.trial_remaining,
      uses_remaining: authz.summary.uses_remaining,
      quota: authz.summary,
    });
  }

  // Generative Fill / Gemini Vision API call
  const apiKey = process.env.GEMINI_API_KEY;
  const upstreamPayload = {
    contents: [
      {
        parts: [
          { text: VISION_PROMPT },
          { inlineData: { mimeType, data: imageB64 } },
        ],
      },
    ],
  };

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);

    const upstreamResp = await fetch(GEMINI_MODEL_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": apiKey,
      },
      body: JSON.stringify(upstreamPayload),
      signal: controller.signal,
    }).finally(() => clearTimeout(timer));

    if (!upstreamResp.ok) {
      if (authz.consumedTrial) {
        const refunded = await refundDeviceTrial(authz.deviceId);
        if (refunded !== null) {
          applyTrialHeaders(res, buildTrialSummary({ licensed: false, usesRemaining: refunded }));
        }
      }
      return res.status(502).json({ error: "Upstream vision request failed" });
    }

    const data = await upstreamResp.json();
    const rawText = data?.candidates?.[0]?.content?.parts?.[0]?.text || "";

    let sanitized = null;
    const sIdx = rawText.indexOf("{");
    const eIdx = rawText.lastIndexOf("}");
    if (sIdx !== -1 && eIdx !== -1 && eIdx > sIdx) {
      try {
        const parsed = JSON.parse(rawText.slice(sIdx, eIdx + 1));
        sanitized = {
          orig_text:
            typeof parsed.orig_text === "string"
              ? parsed.orig_text.slice(0, 500)
              : "",
          font_family: ALLOWED_FONTS.has(parsed.font_family)
            ? parsed.font_family
            : null,
          bold: typeof parsed.bold === "boolean" ? parsed.bold : false,
        };
      } catch {
        sanitized = null;
      }
    }

    applyTrialHeaders(res, authz.summary);
    return res.status(200).json({
      result: sanitized,
      trial_remaining: authz.summary.trial_remaining,
      uses_remaining: authz.summary.uses_remaining,
      quota: authz.summary,
    });
  } catch {
    if (authz.consumedTrial) {
      const refunded = await refundDeviceTrial(authz.deviceId);
      if (refunded !== null) {
        applyTrialHeaders(res, buildTrialSummary({ licensed: false, usesRemaining: refunded }));
      }
    }
    return res.status(502).json({ error: "Vision proxy error" });
  }
}

module.exports = async function handler(req, res) {
  applySecurityHeaders(res);
  if (!enforceCors(req, res)) return;

  if (req.method === "GET") {
    return handleGetTrialStatus(req, res);
  }
  if (req.method === "POST") {
    return handlePostEdit(req, res);
  }
  return res.status(405).json({ error: "Method not allowed" });
};
