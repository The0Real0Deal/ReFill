# Security Policy

## Architecture & Secret Handling

- **Zero secrets in client code or repository:** All sensitive credentials (`GEMINI_API_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `IP_HASH_SALT`, `SESSION_SIGNING_SECRET`, `POSTHOG_API_KEY`) live exclusively in server-side Vercel environment variables and are never committed to Git or bundled into Windows executables.
- **Reproducible CI builds & Code Signing:** Official Windows releases (`ReFill.exe` and `ReFill_Setup.exe`) are built strictly on GitHub-hosted `windows-latest` runners via `.github/workflows/release-and-sign.yml` and submitted to SignPath.io for code signing.
- **Update Integrity:** Auto-updates verify `SHA-256` digests from `Ver.json` over HTTPS before replacing binaries.

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 2.0.x   | Yes       |
| < 2.0   | No        |

## Reporting a Vulnerability

If you discover a security vulnerability, please report it privately via email to **levi12619@gmail.com** instead of opening a public issue. Include steps to reproduce and any relevant details; we will acknowledge receipt and address confirmed issues promptly.
