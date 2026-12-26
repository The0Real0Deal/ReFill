const {
  applySecurityHeaders,
  enforceCors,
  getClientIp,
  checkRateLimit,
  signSessionToken,
  readJsonBody,
  requirePostJson,
} = require("../_lib/security");

const DEVICE_ID_RE = /^[a-zA-Z0-9_-]{8,64}$/;
const VERSION_RE = /^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$/;

module.exports = async function handler(req, res) {
  applySecurityHeaders(res);
  if (!enforceCors(req, res)) return;
  if (!requirePostJson(req, res)) return;

  const ip = getClientIp(req);
  const rl = checkRateLimit(`session:${ip}`, 10, 60_000);
  res.setHeader("X-RateLimit-Remaining", String(rl.remaining));
  if (!rl.allowed) {
    res.setHeader("Retry-After", String(rl.retryAfterSec));
    return res.status(429).json({ error: "Too many session requests" });
  }

  const secret = process.env.SESSION_SIGNING_SECRET;
  if (!secret || secret.length < 16) {
    return res.status(503).json({ error: "Service unavailable" });
  }

  let body;
  try {
    body = await readJsonBody(req, 4096);
  } catch (err) {
    return res.status(err.statusCode || 400).json({ error: err.message || "Invalid request" });
  }

  const { device_id, app_version, client } = body;
  if (typeof device_id !== "string" || !DEVICE_ID_RE.test(device_id)) {
    return res.status(400).json({ error: "Invalid device_id" });
  }
  if (typeof app_version !== "string" || !VERSION_RE.test(app_version)) {
    return res.status(400).json({ error: "Invalid app_version" });
  }
  if (client !== "refill-desktop") {
    return res.status(400).json({ error: "Invalid client identifier" });
  }

  const ttlSec = 3600;
  const token = signSessionToken(
    {
      sub: device_id,
      role: "app_session",
      ver: app_version,
    },
    secret,
    ttlSec
  );

  return res.status(200).json({
    token,
    expires_in: ttlSec,
    token_type: "Bearer",
  });
};
