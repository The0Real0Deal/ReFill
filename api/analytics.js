const {
  applySecurityHeaders,
  enforceCors,
  getClientIp,
  checkRateLimit,
  authenticateRequest,
  readJsonBody,
  requirePostJson,
} = require("./_lib/security");

const EVENT_NAME_RE = /^[a-zA-Z0-9_.:$-]{1,64}$/;
const DISTINCT_ID_RE = /^[a-zA-Z0-9_.:-]{1,128}$/;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function sanitizeValue(val, depth = 0) {
  if (val === null || typeof val === "boolean") return val;
  if (typeof val === "number") return Number.isFinite(val) ? val : null;
  if (typeof val === "string") return val.slice(0, 1000);
  if (depth >= 2) return null;
  if (Array.isArray(val)) {
    return val.slice(0, 30).map((v) => sanitizeValue(v, depth + 1));
  }
  if (typeof val === "object") {
    const out = {};
    for (const [k, v] of Object.entries(val).slice(0, 30)) {
      if (FORBIDDEN_KEYS.has(k) || typeof k !== "string" || k.length > 64) {
        continue;
      }
      out[k] = sanitizeValue(v, depth + 1);
    }
    return out;
  }
  return null;
}

module.exports = async function handler(req, res) {
  applySecurityHeaders(res);
  if (!enforceCors(req, res)) return;
  if (!requirePostJson(req, res)) return;

  const auth = authenticateRequest(req);
  if (!auth.ok) {
    return res.status(auth.status).json({ error: auth.error });
  }

  const ip = getClientIp(req);
  const ipRl = checkRateLimit(`analytics:ip:${ip}`, 90, 60_000);
  const subRl = checkRateLimit(`analytics:sub:${auth.sub}`, 60, 60_000);
  res.setHeader(
    "X-RateLimit-Remaining",
    String(Math.min(ipRl.remaining, subRl.remaining))
  );
  if (!ipRl.allowed || !subRl.allowed) {
    res.setHeader(
      "Retry-After",
      String(Math.max(ipRl.retryAfterSec, subRl.retryAfterSec))
    );
    return res.status(429).json({ error: "Rate limit exceeded" });
  }

  const posthogKey = process.env.POSTHOG_API_KEY;
  const posthogHost = (process.env.POSTHOG_HOST || "https://us.i.posthog.com").replace(
    /\/+$/,
    ""
  );
  if (!posthogKey) {
    return res.status(503).json({ error: "Analytics service unavailable" });
  }

  let body;
  try {
    body = await readJsonBody(req, 64 * 1024);
  } catch (err) {
    return res
      .status(err.statusCode || 400)
      .json({ error: err.message || "Invalid request" });
  }

  const { event, distinct_id, properties, timestamp } = body;
  if (typeof event !== "string" || !EVENT_NAME_RE.test(event)) {
    return res.status(400).json({ error: "Invalid event name" });
  }
  if (typeof distinct_id !== "string" || !DISTINCT_ID_RE.test(distinct_id)) {
    return res.status(400).json({ error: "Invalid distinct_id" });
  }
  if (auth.role !== "admin" && distinct_id !== auth.sub) {
    return res.status(403).json({ error: "Forbidden: distinct_id mismatch" });
  }

  let safeProps = {};
  if (properties !== undefined) {
    if (
      !properties ||
      typeof properties !== "object" ||
      Array.isArray(properties)
    ) {
      return res.status(400).json({ error: "Invalid properties object" });
    }
    const keys = Object.keys(properties);
    if (keys.length > 40) {
      return res.status(400).json({ error: "Too many properties" });
    }
    safeProps = sanitizeValue(properties, 0) || {};
  }

  const payload = {
    api_key: posthogKey,
    event,
    distinct_id,
    properties: safeProps,
  };
  if (typeof timestamp === "string" && timestamp.length <= 40) {
    payload.timestamp = timestamp;
  }

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);

    const upstreamResp = await fetch(`${posthogHost}/capture/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    }).finally(() => clearTimeout(timer));

    if (!upstreamResp.ok) {
      return res.status(502).json({ error: "Upstream analytics error" });
    }
    return res.status(200).json({ ok: true });
  } catch {
    return res.status(502).json({ error: "Analytics proxy error" });
  }
};
