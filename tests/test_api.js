/**
 * Comprehensive Automated Verification Suite for ReFill Vercel Serverless APIs.
 * Uses only built-in Node.js modules (node:assert) — zero external dependencies.
 */

const assert = require("node:assert/strict");
const editHandler = require("../api/edit");
const verifyHandler = require("../api/license/verify");
const sessionHandler = require("../api/auth/session");
const analyticsHandler = require("../api/analytics");
const quota = require("../api/_lib/quota");

const VALID_PNG_B64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

function createMockReq({ method = "GET", headers = {}, body = undefined, ip = "203.0.113.10" } = {}) {
  const lowerHeaders = {};
  for (const [k, v] of Object.entries(headers)) {
    lowerHeaders[k.toLowerCase()] = v;
  }
  if (!lowerHeaders["x-real-ip"] && !lowerHeaders["x-vercel-forwarded-for"]) {
    lowerHeaders["x-real-ip"] = ip;
  }
  return {
    method,
    headers: lowerHeaders,
    body,
    socket: { remoteAddress: ip },
  };
}

function createMockRes() {
  const headers = {};
  const res = {
    statusCode: 200,
    headers,
    body: undefined,
    ended: false,
    setHeader(k, v) {
      headers[k.toLowerCase()] = v;
    },
    getHeader(k) {
      return headers[k.toLowerCase()];
    },
    status(code) {
      this.statusCode = code;
      return this;
    },
    json(payload) {
      this.body = payload;
      this.ended = true;
      return this;
    },
    end() {
      this.ended = true;
      return this;
    },
  };
  return res;
}

function makePolarLicenseResponse({
  status = "granted",
  benefitId = quota.POLAR_BENEFIT_ID,
  orgId = quota.POLAR_ORGANIZATION_ID,
  expiresAt = null,
  activationId = "act_test_123",
} = {}) {
  return {
    id: activationId,
    license_key: {
      status,
      benefit_id: benefitId,
      organization_id: orgId,
      expires_at: expiresAt,
    },
  };
}

async function withEnvAndFetch(envOverrides, fetchImpl, fn) {
  const savedEnv = {};
  for (const k of Object.keys(envOverrides)) {
    savedEnv[k] = process.env[k];
    if (envOverrides[k] === undefined) {
      delete process.env[k];
    } else {
      process.env[k] = envOverrides[k];
    }
  }
  const origFetch = global.fetch;
  if (fetchImpl) global.fetch = fetchImpl;
  try {
    await fn();
  } finally {
    global.fetch = origFetch;
    for (const k of Object.keys(envOverrides)) {
      if (savedEnv[k] === undefined) delete process.env[k];
      else process.env[k] = savedEnv[k];
    }
  }
}

async function runTests() {
  let passed = 0;
  async function test(name, fn) {
    quota.resetMemoryQuotaStoreForTests();
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  }

  console.log("Running ReFill API test suite...\n");

  await test("GET /api/edit returns 12 free edits without consuming credit", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      null,
      async () => {
        const req = createMockReq({
          method: "GET",
          headers: { "X-Device-ID": "dev_test_00000001" },
          ip: "198.51.100.1",
        });
        const res = createMockRes();
        await editHandler(req, res);
        assert.equal(res.statusCode, 200);
        assert.equal(res.getHeader("x-trial-remaining"), "12");
        assert.equal(res.getHeader("x-license-active"), "false");
        assert.equal(res.body.uses_remaining, 12);
      }
    );
  });

  await test("12 free edits decrement cleanly and #13 returns 402 TRIAL_EXHAUSTED", async () => {
    let geminiCalls = 0;
    await withEnvAndFetch(
      {
        VERCEL: undefined,
        VERCEL_ENV: undefined,
        NODE_ENV: "test",
        SUPABASE_URL: undefined,
        SUPABASE_SERVICE_ROLE_KEY: undefined,
        GEMINI_API_KEY: "fake-test-gemini-key",
      },
      async (url) => {
        assert.ok(String(url).includes("generativelanguage.googleapis.com"));
        geminiCalls += 1;
        return new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    { text: '{"orig_text":"100","font_family":"Arial","bold":false}' },
                  ],
                },
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      },
      async () => {
        for (let i = 1; i <= 12; i += 1) {
          const req = createMockReq({
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Device-ID": "dev_test_00000002",
            },
            body: { action: "vision", image_b64: VALID_PNG_B64, mime_type: "image/png" },
            ip: "198.51.100.2",
          });
          const res = createMockRes();
          await editHandler(req, res);
          assert.equal(res.statusCode, 200, `Edit #${i} should return 200`);
          assert.equal(res.getHeader("x-trial-remaining"), String(12 - i));
        }
        assert.equal(geminiCalls, 12);

        // 13th edit MUST fail with 402 and MUST NOT call Gemini
        const req13 = createMockReq({
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Device-ID": "dev_test_00000002",
          },
          body: { action: "vision", image_b64: VALID_PNG_B64, mime_type: "image/png" },
          ip: "198.51.100.2",
        });
        const res13 = createMockRes();
        await editHandler(req13, res13);
        assert.equal(res13.statusCode, 402);
        assert.equal(res13.body.error, "TRIAL_EXHAUSTED");
        assert.equal(res13.getHeader("x-trial-remaining"), "0");
        assert.equal(geminiCalls, 12);
      }
    );
  });

  await test("3rd device from same IP within 30 days returns 402 TRIAL_IP_LIMIT_EXCEEDED", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      null,
      async () => {
        for (const dev of ["dev_ipcap_0000001", "dev_ipcap_0000002"]) {
          const req = createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Device-ID": dev },
            body: { action: "erase" },
            ip: "198.51.100.3",
          });
          const res = createMockRes();
          await editHandler(req, res);
          assert.equal(res.statusCode, 200);
        }
        const req3 = createMockReq({
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-ID": "dev_ipcap_0000003" },
          body: { action: "erase" },
          ip: "198.51.100.3",
        });
        const res3 = createMockRes();
        await editHandler(req3, res3);
        assert.equal(res3.statusCode, 402);
        assert.equal(res3.body.reason, "TRIAL_IP_LIMIT_EXCEEDED");
      }
    );
  });

  await test("Invalid mime_type / oversized payload returns 400 without consuming credit", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined, GEMINI_API_KEY: "fake" },
      null,
      async () => {
        const reqBadMime = createMockReq({
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-ID": "dev_val_00000001" },
          body: { action: "vision", image_b64: VALID_PNG_B64, mime_type: "image/gif" },
          ip: "198.51.100.4",
        });
        const resBadMime = createMockRes();
        await editHandler(reqBadMime, resBadMime);
        assert.equal(resBadMime.statusCode, 400);
        assert.equal(resBadMime.body.error, "Unsupported mime_type");

        const reqBadMagic = createMockReq({
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-ID": "dev_val_00000001" },
          body: { action: "vision", image_b64: "AAAA".repeat(20), mime_type: "image/png" },
          ip: "198.51.100.4",
        });
        const resBadMagic = createMockRes();
        await editHandler(reqBadMagic, resBadMagic);
        assert.equal(resBadMagic.statusCode, 400);

        const reqStatus = createMockReq({
          method: "GET",
          headers: { "X-Device-ID": "dev_val_00000001" },
          ip: "198.51.100.4",
        });
        const resStatus = createMockRes();
        await editHandler(reqStatus, resStatus);
        assert.equal(resStatus.body.uses_remaining, 12);
      }
    );
  });

  await test("Gemini upstream 500 refunds consumed trial credit", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined, GEMINI_API_KEY: "fake" },
      async () => new Response("upstream error", { status: 500 }),
      async () => {
        const req = createMockReq({
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-ID": "dev_refund_00001" },
          body: { action: "vision", image_b64: VALID_PNG_B64, mime_type: "image/png" },
          ip: "198.51.100.5",
        });
        const res = createMockRes();
        await editHandler(req, res);
        assert.equal(res.statusCode, 502);
        assert.equal(res.getHeader("x-trial-remaining"), "12");
      }
    );
  });

  await test("Invalid license returns 401; valid Polar license returns 200 without consuming trial", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      async (_url, init) => {
        const parsed = JSON.parse(init.body);
        if (parsed.key === "REFILL-VALID-KEY-1") {
          return new Response(JSON.stringify(makePolarLicenseResponse()), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ detail: "Not found" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      },
      async () => {
        const badReq = createMockReq({
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Device-ID": "dev_lic_00000001",
            Authorization: "Bearer REFILL-BAD-KEY-9",
          },
          body: { action: "erase" },
          ip: "198.51.100.6",
        });
        const badRes = createMockRes();
        await editHandler(badReq, badRes);
        assert.equal(badRes.statusCode, 401);
        assert.equal(badRes.body.error, "INVALID_LICENSE");

        const goodReq = createMockReq({
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Device-ID": "dev_lic_00000001",
            Authorization: "Bearer REFILL-VALID-KEY-1",
          },
          body: { action: "erase" },
          ip: "198.51.100.6",
        });
        const goodRes = createMockRes();
        await editHandler(goodReq, goodRes);
        assert.equal(goodRes.statusCode, 200);
        assert.equal(goodRes.getHeader("x-license-active"), "true");
      }
    );
  });

  await test("Production guard fails closed (503) when Supabase is unset", async () => {
    await withEnvAndFetch(
      { VERCEL: "1", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined, ALLOW_MEMORY_TRIAL_STORE: undefined },
      null,
      async () => {
        const getReq = createMockReq({
          method: "GET",
          headers: { "X-Device-ID": "dev_prod_0000001" },
          ip: "198.51.100.7",
        });
        const getRes = createMockRes();
        await editHandler(getReq, getRes);
        assert.equal(getRes.statusCode, 503);

        const postReq = createMockReq({
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-ID": "dev_prod_0000001" },
          body: { action: "erase" },
          ip: "198.51.100.7",
        });
        const postRes = createMockRes();
        await editHandler(postReq, postRes);
        assert.equal(postRes.statusCode, 503);
      }
    );
  });

  await test("/api/license/verify activate, validate, and deactivate evicts warm cache", async () => {
    let polarValidateCalls = 0;
    let isRevokedAfterDeact = false;

    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      async (url) => {
        const u = String(url);
        if (u.endsWith("/activate")) {
          return new Response(JSON.stringify(makePolarLicenseResponse({ activationId: "act_evict_1" })), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (u.endsWith("/validate")) {
          polarValidateCalls += 1;
          if (isRevokedAfterDeact) {
            return new Response(JSON.stringify({ detail: "Revoked" }), {
              status: 404,
              headers: { "Content-Type": "application/json" },
            });
          }
          return new Response(JSON.stringify(makePolarLicenseResponse({ activationId: "act_evict_1" })), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (u.endsWith("/deactivate")) {
          isRevokedAfterDeact = true;
          return new Response(null, { status: 204 });
        }
        return new Response("not found", { status: 404 });
      },
      async () => {
        // 1. Activate
        const actRes = createMockRes();
        await verifyHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Device-ID": "dev_evict_000001" },
            body: { action: "activate", license_key: "REFILL-EVICT-1234" },
            ip: "198.51.100.8",
          }),
          actRes
        );
        assert.equal(actRes.statusCode, 200);
        assert.equal(actRes.body.activation_id, "act_evict_1");

        // 2. Validate twice -> hits Polar once, warm cache second time
        for (let i = 0; i < 2; i += 1) {
          const valRes = createMockRes();
          await editHandler(
            createMockReq({
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                "X-Device-ID": "dev_evict_000001",
                Authorization: "Bearer REFILL-EVICT-1234",
                "X-License-Activation-ID": "act_evict_1",
              },
              body: { action: "erase" },
              ip: "198.51.100.8",
            }),
            valRes
          );
          assert.equal(valRes.statusCode, 200);
        }
        assert.equal(polarValidateCalls, 1);

        // 3. Deactivate -> evicts warm cache immediately
        const deactRes = createMockRes();
        await verifyHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Device-ID": "dev_evict_000001" },
            body: { action: "deactivate", license_key: "REFILL-EVICT-1234", activation_id: "act_evict_1" },
            ip: "198.51.100.8",
          }),
          deactRes
        );
        assert.equal(deactRes.statusCode, 200);
        assert.equal(deactRes.body.status_code, "deactivated");

        // 4. Subsequent request MUST re-query Polar and fail with 401
        const postDeactRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Device-ID": "dev_evict_000001",
              Authorization: "Bearer REFILL-EVICT-1234",
              "X-License-Activation-ID": "act_evict_1",
            },
            body: { action: "erase" },
            ip: "198.51.100.8",
          }),
          postDeactRes
        );
        assert.equal(polarValidateCalls, 2);
        assert.equal(postDeactRes.statusCode, 401);
      }
    );
  });

  await test("/api/auth/session + /api/analytics reject mismatched distinct_id with 403", async () => {
    await withEnvAndFetch(
      { SESSION_SIGNING_SECRET: "test-signing-secret-must-be-long-enough-1234", POSTHOG_API_KEY: "ph_test" },
      async () => new Response(JSON.stringify({ status: 1 }), { status: 200 }),
      async () => {
        const sRes = createMockRes();
        await sessionHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: { device_id: "dev_sess_0000001", app_version: "2.0.0", client: "refill-desktop" },
            ip: "198.51.100.9",
          }),
          sRes
        );
        assert.equal(sRes.statusCode, 200);
        const token = sRes.body.token;
        assert.ok(token);

        const okRes = createMockRes();
        await analyticsHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
            body: { event: "app_started", distinct_id: "dev_sess_0000001", properties: { ok: true } },
            ip: "198.51.100.9",
          }),
          okRes
        );
        assert.equal(okRes.statusCode, 200);

        const badRes = createMockRes();
        await analyticsHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
            body: { event: "app_started", distinct_id: "other_spoofed_id", properties: {} },
            ip: "198.51.100.9",
          }),
          badRes
        );
        assert.equal(badRes.statusCode, 403);
      }
    );
  });

  await test("License keys with RTL/zero-width invisible chars normalize cleanly; expired key returns 401", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      async (url, init) => {
        const parsed = JSON.parse(init.body);
        if (String(url).endsWith("/activate")) {
          assert.equal(parsed.key, "REFILL-RTL-TEST-99");
          return new Response(JSON.stringify(makePolarLicenseResponse({ activationId: "act_rtl_1" })), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (String(url).endsWith("/validate") && parsed.key === "REFILL-EXPIRED-00") {
          return new Response(
            JSON.stringify(makePolarLicenseResponse({ expiresAt: "2020-01-01T00:00:00Z" })),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response("not found", { status: 404 });
      },
      async () => {
        const rtlRes = createMockRes();
        await verifyHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Device-ID": "dev_rtl_00000001" },
            body: { action: "activate", license_key: ' "\u200fREFILL-RTL-TEST-99\u200b" ' },
            ip: "198.51.100.10",
          }),
          rtlRes
        );
        assert.equal(rtlRes.statusCode, 200);
        assert.equal(rtlRes.body.activation_id, "act_rtl_1");

        const expRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Device-ID": "dev_rtl_00000001",
              Authorization: "Bearer REFILL-EXPIRED-00",
            },
            body: { action: "erase" },
            ip: "198.51.100.10",
          }),
          expRes
        );
        assert.equal(expRes.statusCode, 401);
        assert.equal(expRes.body.status_code, "expired");
      }
    );
  });

  await test("Production guard does NOT fall back to SUPABASE_ANON_KEY and invalid action burns 0 credits", async () => {
    await withEnvAndFetch(
      {
        VERCEL: "1",
        SUPABASE_URL: "https://example.supabase.co",
        SUPABASE_ANON_KEY: "anon-key-must-not-be-used",
        SUPABASE_SERVICE_ROLE_KEY: undefined,
        SUPABASE_SECRET_KEY: undefined,
        ALLOW_MEMORY_TRIAL_STORE: undefined,
      },
      null,
      async () => {
        const res = createMockRes();
        await editHandler(
          createMockReq({
            method: "GET",
            headers: { "X-Device-ID": "dev_anon_0000001" },
            ip: "198.51.100.11",
          }),
          res
        );
        assert.equal(res.statusCode, 503);
      }
    );

    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      null,
      async () => {
        const badActRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Device-ID": "dev_badact_00001" },
            body: { action: "unknown_op" },
            ip: "198.51.100.12",
          }),
          badActRes
        );
        assert.equal(badActRes.statusCode, 400);

        const statusRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "GET",
            headers: { "X-Device-ID": "dev_badact_00001" },
            ip: "198.51.100.12",
          }),
          statusRes
        );
        assert.equal(statusRes.statusCode, 200);
        assert.equal(statusRes.body.uses_remaining, 12);
      }
    );
  });

  await test("License with limit_activations > 0 requires valid activation_id on /api/edit", async () => {
    await withEnvAndFetch(
      { VERCEL: undefined, VERCEL_ENV: undefined, NODE_ENV: "test", SUPABASE_URL: undefined, SUPABASE_SERVICE_ROLE_KEY: undefined },
      async (url, init) => {
        if (String(url).endsWith("/validate")) {
          const parsed = JSON.parse(init.body);
          return new Response(
            JSON.stringify({
              status: "granted",
              benefit_id: quota.POLAR_BENEFIT_ID,
              organization_id: quota.POLAR_ORGANIZATION_ID,
              limit_activations: 1,
              expires_at: null,
              activation: parsed.activation_id ? { id: parsed.activation_id } : null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response("not found", { status: 404 });
      },
      async () => {
        // Without X-License-Activation-ID -> must be rejected with 401 activation_required
        const bypassRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Device-ID": "dev_actlim_00001",
              Authorization: "Bearer REFILL-ACTLIM-1",
            },
            body: { action: "erase" },
            ip: "198.51.100.13",
          }),
          bypassRes
        );
        assert.equal(bypassRes.statusCode, 401);
        assert.equal(bypassRes.body.status_code, "activation_required");

        // With valid X-License-Activation-ID -> 200 OK
        const okRes = createMockRes();
        await editHandler(
          createMockReq({
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Device-ID": "dev_actlim_00001",
              Authorization: "Bearer REFILL-ACTLIM-1",
              "X-License-Activation-ID": "act_bound_001",
            },
            body: { action: "erase" },
            ip: "198.51.100.13",
          }),
          okRes
        );
        assert.equal(okRes.statusCode, 200);
        assert.equal(okRes.getHeader("x-license-active"), "true");
      }
    );
  });

  console.log(`\nAll ${passed} API test cases PASSED.`);
}

runTests().catch((err) => {
  console.error("\nTEST FAILED:", err);
  process.exit(1);
});
