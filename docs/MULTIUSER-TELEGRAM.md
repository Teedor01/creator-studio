# Multi-user, bring-your-own-key, Telegram Mini App

## How it works

- Every person has their own **user** (internal id, Telegram id, created time), **encrypted Crynux credential**, creations, jobs, uploads, prompts and settings. Every user-owned row carries an explicit `user_id`, and every query filters on it. Someone else's record behaves exactly like one that does not exist (404), so ids reveal nothing.
- **Credential = API key + project Base URL.** The Base URL embeds a per-project endpoint token, so both are needed and both are stored together, encrypted as one blob. Nothing falls back to any other key: a user without a working credential is refused (`not_configured`, HTTP 503; `credential_invalid`, HTTP 409 after Crynux rejected the key).
- **Encryption:** AES-256-GCM, key derived (HKDF-SHA256) from `API_KEY_ENCRYPTION_SECRET`, fresh random nonce each time, ciphertext bound to the owning user id (a blob copied onto another row fails to decrypt). The key is decrypted only inside `CredentialService.client_for(user_id)`, immediately before a Crynux call, and is re-resolved at every job step, so replacing or removing a key takes effect immediately for running jobs.
- **Base URL allow-list (SSRF control):** users supply a URL the server will call, so it must be https, on a host in `CRYNUX_ALLOWED_HOSTS`, shaped `/api/<token>/v1`, with no credentials, port, query or fragment.

## Sign-in

Telegram Mini App `initData` is validated server-side per Telegram's documented procedure (HMAC-SHA256 with `WebAppData` and the bot token, `auth_date` freshness, duplicate/malformed field rejection). The user identity comes only from signed data. A random opaque session token goes in an `HttpOnly`, `Secure` (always in production, `__Host-` prefixed), `SameSite=Lax` cookie; the database stores only its SHA-256. State-changing requests need an `X-CSRF-Token` header (per-session HMAC, held in memory by the page) and an allowed `Origin`. Logout revokes the session server side.

Development sign-in (`POST /api/auth/dev`) exists only when `APP_ENV` is not `production`; in production the route is absent and the app refuses to start if `DEV_AUTH_ENABLED=true`.

**Telegram Web (iframe) note.** Mini Apps opened in Telegram's web clients run in an iframe, where `SameSite=Lax` cookies are not sent. If you need those clients, set `SESSION_COOKIE_SAMESITE=none` (forces `Secure`). Mobile and desktop clients work with the default.

## Entry points

| URL | Purpose |
|---|---|
| `/` | web app (development sign-in locally; "open from Telegram" in production) |
| `/miniapp.html` | Telegram Mini App. Same pages and components; adds Telegram SDK init, theme, viewport, MainButton and BackButton. **Set this as `TELEGRAM_MINI_APP_URL`.** |

## Bot

Commands: `/start /help /studio /setkey /changekey /removekey /history`. The bot never accepts keys: `/setkey` and `/changekey` point to the Mini App, and a message that looks like a pasted secret is deleted. `/removekey` asks for confirmation. Job notifications (started, completed with the image or video, failed) are queued in a database outbox (unique per job and event, retried with backoff, never blocking a job, sent only to the job's owner). Users can switch them off with the `telegram_notifications` setting.

One-time registration, after deployment and with the environment configured:

    python -m app.telegram.setup https://your-domain.example

(registers the webhook with your secret, the command list, and the Mini App menu button). Create the bot first with @BotFather and set its Mini App URL there as well if you want a launch button on the profile.

## Environment variables

See `.env.example`. You must provide for production: `APP_ENV=production`, `APP_SECRET`, `API_KEY_ENCRYPTION_SECRET` (32+ chars each, different), `TELEGRAM_BOT_TOKEN`, `TELEGRAM_MINI_APP_URL`, `TELEGRAM_WEBHOOK_SECRET`, `CORS_ORIGINS` (your HTTPS origin), `DATA_DIR` on persistent storage. Optional: `OWNER_TELEGRAM_ID`, `SESSION_COOKIE_SAMESITE`.

## Upgrading an existing single-user installation

On first start the database is migrated automatically and **non-destructively**: a consistent backup (`studio.db.pre-multiuser-<timestamp>.bak`) is written, everything runs in one transaction (all or nothing), and all existing records are assigned to one *legacy owner*. They are **not** visible to new users. Locally you reach them by running the app in development (you are signed in as that owner). In production they are reachable only by the Telegram account whose numeric id you put in `OWNER_TELEGRAM_ID`. Existing media files keep their paths. In-place upgrade is SQLite-only.

## Deployment requirements (minimum)

- **Persistent disk** for `DATA_DIR` (SQLite database, uploads, generated media). Ephemeral hosting storage will lose history and media on every restart.
- **Exactly one backend process.** Jobs are tracked in-process and the database is SQLite; do not run multiple workers or replicas. Submission is additionally guarded by an atomic claim so a paid request is made at most once, and jobs interrupted mid-submission are never resent automatically.
- **HTTPS** with a valid certificate (Telegram requires it for Mini Apps and webhooks). Terminate TLS at a proxy that forwards `Host`.
- `/api/health` (liveness) and `/api/health/ready` (database and storage) for health checks. Shutdown is graceful: running jobs are saved and resume on the next start.
- Back up `DATA_DIR`, and keep `API_KEY_ENCRYPTION_SECRET` safe separately: without it stored keys are unreadable (users reconnect). Keep `.env`, database files, uploads and media out of Git (the supplied `.gitignore` does).

## What is not covered

Crynux documents no cancel or balance API, so "Cancel" stops tracking only (the task may still run and be billed) and credits cannot be shown. Rate limiting is in-process and per user for key submissions only. Real Crynux generation with a real key and the live Telegram Bot API have not been exercised by the automated tests.
