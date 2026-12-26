const crypto = require("node:crypto");

const RATE_LIMIT_STORE = new Map();
const MAX_STORE_ENTRIES = 10000;

function applySecurityHeaders(res) {
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Frame-Options", "DENY");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate");
  res.setHeader("Pragma", "no-cache");
  res.setHeader("X-Robots-Tag", "noindex, nofollow");
}

function getAllowedOrigins() {
  const raw = process.env.ALLOWED_ORIGINS || "";
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function enforceCors(req, res) {
  const origin = req.headers.origin;
  if (!origin) {
    // Non-browser native desktop client (no Origin header)
    if (req.method === "OPTIONS") {
      res.status(405).json({ error: "Method not allowed" });
      return false;
    }
    return true;
  }

  const allowed = getAllowedOrigins();
  if (!allowed.includes(origin)) {
    res.status(403).json({ error: "Origin not allowed" });
    return false;
  }

  res.setHeader("Access-Control-Allow-Origin", origin);
  res.setHeader("Vary", "Origin");
  res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  res.setHeader(
    "Access-Control-Allow-Headers",
    "Content-Type, Authorization, X-Admin-Key, X-Session-Token, X-Device-ID, X-License-Key, X-License-Activation-ID"
  );
  res.setHeader(
    "Access-Control-Expose-Headers",
    "X-Trial-Remaining, X-Quota-Used, X-Quota-Limit, X-Quota-Remaining, X-License-Active"
  );
  res.setHeader("Access-Control-Max-Age", "600");

  if (req.method === "OPTIONS") {
    res.status(204).end();
    return false;
  }
  return true;
}

function getClientIp(req) {
  // Prefer Vercel edge-injected headers over client-spoofable X-Forwarded-For prefixes
  const vercelXff = req.headers["x-vercel-forwarded-for"];
  if (typeof vercelXff === "string" && vercelXff.trim()) {
    return vercelXff.split(",")[0].trim().slice(0, 64);
  }
  const realIp = req.headers["x-real-ip"];
  if (typeof realIp === "string" && realIp.trim()) {
    return realIp.trim().slice(0, 64);
  }
  const xff = req.headers["x-forwarded-for"];
  if (typeof xff === "string" && xff.trim()) {
    return xff.split(",")[0].trim().slice(0, 64);
  }
  return String(req.socket?.remoteAddress || "unknown").slice(0, 64);
}

function checkRateLimit(key, maxRequests, windowMs) {
  const now = Date.now();
  if (RATE_LIMIT_STORE.size >= MAX_STORE_ENTRIES) {
    for (const [k, entry] of RATE_LIMIT_STORE.entries()) {
      if (entry.resetAt <= now) {
        RATE_LIMIT_STORE.delete(k);
      }
    }
    while (RATE_LIMIT_STORE.size >= MAX_STORE_ENTRIES) {
      const oldestKey = RATE_LIMIT_STORE.keys().next().value;
      if (oldestKey === undefined) break;
      RATE_LIMIT_STORE.delete(oldestKey);
    }
  }

  let entry = RATE_LIMIT_STORE.get(key);
  if (!entry || entry.resetAt <= now) {
    entry = { count: 1, resetAt: now + windowMs };
    RATE_LIMIT_STORE.set(key, entry);
    return {
      allowed: true,
      remaining: Math.max(0, maxRequests - 1),
      retryAfterSec: Math.ceil(windowMs / 1000),
    };
  }

  entry.count += 1;
  const retryAfterSec = Math.max(1, Math.ceil((entry.resetAt - now) / 1000));
  if (entry.count > maxRequests) {
    return { allowed: false, remaining: 0, retryAfterSec };
  }
  return {
    allowed: true,
    remaining: Math.max(0, maxRequests - entry.count),
    retryAfterSec,
  };
}

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function b64UrlEncode(input) {
  const buf = Buffer.isBuffer(input) ? input : Buffer.from(String(input), "utf8");
  return buf.toString("base64url");
}

function b64UrlDecode(str) {
  return Buffer.from(str, "base64url").toString("utf8");
}

function signSessionToken(payload, secret, ttlSec = 3600) {
  const now = Math.floor(Date.now() / 1000);
  const header = b64UrlEncode(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64UrlEncode(
    JSON.stringify({
      ...payload,
      iat: now,
      exp: now + ttlSec,
    })
  );
  const signingInput = `${header}.${body}`;
  const sig = crypto
    .createHmac("sha256", secret)
    .update(signingInput)
    .digest("base64url");
  return `${signingInput}.${sig}`;
}

function verifySessionToken(token, secret) {
  if (typeof token !== "string" || !secret) return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  const [header, body, sig] = parts;
  if (!header || !body || !sig) return null;

  const signingInput = `${header}.${body}`;
  const expectedSig = crypto
    .createHmac("sha256", secret)
    .update(signingInput)
    .digest("base64url");

  if (!constantTimeEqual(sig, expectedSig)) return null;

  try {
    const parsedHeader = JSON.parse(b64UrlDecode(header));
    if (parsedHeader?.alg !== "HS256" || parsedHeader.typ !== "JWT") {
      return null;
    }
    const parsed = JSON.parse(b64UrlDecode(body));
    const now = Math.floor(Date.now() / 1000);
    if (typeof parsed.exp !== "number" || parsed.exp <= now) return null;
    if (typeof parsed.iat !== "number" || parsed.iat > now + 60) return null;
    if (typeof parsed.sub !== "string" || !parsed.sub) return null;
    return parsed;
  } catch {
    return null;
  }
}

function authenticateRequest(req) {
  const adminKeyHeader = req.headers["x-admin-key"];
  const adminKeyEnv = process.env.ADMIN_API_KEY;
  if (
    typeof adminKeyHeader === "string" &&
    adminKeyHeader.length > 0 &&
    typeof adminKeyEnv === "string" &&
    adminKeyEnv.length >= 16
  ) {
    if (constantTimeEqual(adminKeyHeader, adminKeyEnv)) {
      return { ok: true, role: "admin", sub: "admin" };
    }
    return { ok: false, status: 401, error: "Invalid credentials" };
  }

  const authHeader = req.headers.authorization;
  if (typeof authHeader !== "string" || !authHeader.startsWith("Bearer ")) {
    return { ok: false, status: 401, error: "Missing authorization token" };
  }

  const token = authHeader.slice(7).trim();
  const secret = process.env.SESSION_SIGNING_SECRET;
  if (!secret || secret.length < 16) {
    return { ok: false, status: 503, error: "Server auth not configured" };
  }

  const claims = verifySessionToken(token, secret);
  if (!claims) {
    return { ok: false, status: 401, error: "Invalid or expired session token" };
  }

  return { ok: true, role: claims.role || "app_session", sub: claims.sub };
}

async function readJsonBody(req, maxBytes) {
  if (req.body !== undefined && req.body !== null) {
    if (typeof req.body === "object" && !Array.isArray(req.body)) {
      const size = Buffer.byteLength(JSON.stringify(req.body), "utf8");
      if (size > maxBytes) {
        const err = new Error("Payload too large");
        err.statusCode = 413;
        throw err;
      }
      return req.body;
    }
    if (typeof req.body === "string") {
      if (Buffer.byteLength(req.body, "utf8") > maxBytes) {
        const err = new Error("Payload too large");
        err.statusCode = 413;
        throw err;
      }
      let parsed;
      try {
        parsed = JSON.parse(req.body);
      } catch {
        const err = new Error("Malformed JSON");
        err.statusCode = 400;
        throw err;
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        const err = new Error("Invalid JSON object");
        err.statusCode = 400;
        throw err;
      }
      return parsed;
    }
  }

  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > maxBytes) {
      const err = new Error("Payload too large");
      err.statusCode = 413;
      throw err;
    }
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString("utf8");
  if (!raw.trim()) {
    const err = new Error("Empty request body");
    err.statusCode = 400;
    throw err;
  }
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    const err = new Error("Malformed JSON");
    err.statusCode = 400;
    throw err;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    const err = new Error("JSON body must be an object");
    err.statusCode = 400;
    throw err;
  }
  return parsed;
}

function requirePostJson(req, res) {
  if (req.method !== "POST") {
    res.status(405).json({ error: "Method not allowed" });
    return false;
  }
  const ct = String(req.headers["content-type"] || "").toLowerCase();
  if (!ct.includes("application/json")) {
    res.status(415).json({ error: "Content-Type must be application/json" });
    return false;
  }
  return true;
}

module.exports = {
  applySecurityHeaders,
  enforceCors,
  getClientIp,
  checkRateLimit,
  constantTimeEqual,
  signSessionToken,
  verifySessionToken,
  authenticateRequest,
  readJsonBody,
  requirePostJson,
};
