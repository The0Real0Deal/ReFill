/**
 * ReFill Polar.sh License Verification & Activation Proxy Endpoint (/api/license/verify)
 *
 * Handles:
 *  - action: "activate"   -> POST Polar /v1/customer-portal/license-keys/activate
 *  - action: "validate"   -> POST Polar /v1/customer-portal/license-keys/validate
 *  - action: "deactivate" -> POST Polar /v1/customer-portal/license-keys/deactivate
 *
 * Strictly verifies status === "granted", benefit_id, organization_id, and expires_at.
 */

const {
  applySecurityHeaders,
  enforceCors,
  getClientIp,
  checkRateLimit,
  readJsonBody,
  requirePostJson,
} = require("../_lib/security");

const {
  POLAR_API_BASE,
  POLAR_ORGANIZATION_ID,
  LICENSE_KEY_RE,
  cleanLicenseKey,
  verifyPolarPayload,
  clearCachedLicense,
  extractCallerIdentity,
  applyTrialHeaders,
  buildTrialSummary,
} = require("../_lib/quota");

module.exports = async function handler(req, res) {
  applySecurityHeaders(res);
  if (!enforceCors(req, res)) return;
  if (!requirePostJson(req, res)) return;

  const caller = extractCallerIdentity(req);
  if (!caller.ok) {
    return res.status(caller.status).json({ error: caller.error });
  }

  const ip = getClientIp(req);
  const ipRl = checkRateLimit(`license:ip:${ip}`, 15, 60_000);
  const subRl = checkRateLimit(`license:dev:${caller.deviceId}`, 12, 60_000);
  res.setHeader(
    "X-RateLimit-Remaining",
    String(Math.min(ipRl.remaining, subRl.remaining))
  );
  if (!ipRl.allowed || !subRl.allowed) {
    res.setHeader(
      "Retry-After",
      String(Math.max(ipRl.retryAfterSec, subRl.retryAfterSec))
    );
    return res.status(429).json({ error: "Too many license verification attempts" });
  }

  let body;
  try {
    body = await readJsonBody(req, 8192);
  } catch (err) {
    return res
      .status(err.statusCode || 400)
      .json({ error: err.message || "Invalid request" });
  }

  const action = String(body.action || "activate").trim().toLowerCase();
  const licenseKey = cleanLicenseKey(body.license_key || body.key || "");
  const activationId = String(body.activation_id || "").trim();
  const label = String(body.label || `ReFill-${caller.deviceId.slice(0, 12)}`).trim().slice(0, 80);

  if (!licenseKey || !LICENSE_KEY_RE.test(licenseKey)) {
    return res.status(400).json({
      ok: false,
      provider: "polar",
      error: "Invalid license key",
    });
  }

  if (!["activate", "validate", "deactivate"].includes(action)) {
    return res.status(400).json({ ok: false, error: "Invalid action" });
  }

  if (action === "deactivate" && (!activationId || activationId.length > 128)) {
    return res.status(400).json({
      ok: false,
      provider: "polar",
      error: "Missing or invalid activation_id",
    });
  }

  const polarPayload = {
    key: licenseKey,
    organization_id: POLAR_ORGANIZATION_ID,
  };
  if (action === "activate") {
    polarPayload.label = label;
  } else if (activationId) {
    polarPayload.activation_id = activationId;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);

  try {
    const upstream = await fetch(`${POLAR_API_BASE}/${action}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(polarPayload),
      signal: controller.signal,
    }).finally(() => clearTimeout(timer));

    if (action === "deactivate" && (upstream.status === 200 || upstream.status === 204)) {
      clearCachedLicense(licenseKey, activationId);
      return res.status(200).json({
        ok: true,
        provider: "polar",
        status_code: "deactivated",
      });
    }

    let data = {};
    try {
      data = await upstream.json();
    } catch {
      data = {};
    }

    if (upstream.status >= 500 || upstream.status === 429) {
      return res.status(503).json({
        ok: false,
        error: "License server temporarily unavailable",
      });
    }

    if (upstream.status !== 200) {
      return res.status(upstream.status).json({
        ok: false,
        provider: "polar",
        error: data?.error || "License verification failed",
        detail: data?.detail || "",
        message: data?.message || "",
      });
    }

    const check = verifyPolarPayload(data, action === "activate");
    if (!check.valid) {
      return res.status(401).json({
        ok: false,
        provider: "polar",
        status_code: check.statusCode,
        license_status: check.licenseStatus || "",
        error: check.reason,
      });
    }

    const summary = buildTrialSummary({ licensed: true });
    applyTrialHeaders(res, summary);

    return res.status(200).json({
      ok: true,
      provider: "polar",
      status_code: "granted",
      activation_id: check.activationId || activationId,
      quota: summary,
    });
  } catch {
    return res.status(502).json({
      ok: false,
      error: "Unable to reach Polar.sh license server",
    });
  }
};
