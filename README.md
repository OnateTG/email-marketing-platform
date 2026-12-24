# Doven Marketing

A personal, permission-based email marketing application. It is separate from the Doven lead-discovery/cold-outreach product. The application is intended for audiences that have opted in; it is not a cold-email sender.

## Current milestone: automated email journeys and workflow orchestration (Milestone 7)

- Background campaign delivery through Redis Queue (RQ) and Redis, in batches of up to 100 recipients per job.
- Gmail API and custom SMTP provider adapters, including token refresh and reconnect handling.
- Per-recipient delivery records with provider message IDs, attempt counts, account assignment and errors.
- Sending-pool account rotation using configured weights.
- Per-account rolling hourly and 24-hour limits. When account-specific limits are blank, conservative defaults apply: 20/hour and 100/24-hours. Override with `DEFAULT_ACCOUNT_HOURLY_LIMIT` and `DEFAULT_ACCOUNT_DAILY_LIMIT`.
- Consent and global suppression are rechecked immediately before each provider submission.
- Personalization supports `{{first_name}}`, `{{last_name}}`, `{{email}}`, and keys in a contact's custom attributes.
- HTML and text unsubscribe links plus RFC 8058 `List-Unsubscribe` / `List-Unsubscribe-Post` headers. The public unsubscribe POST updates the contact and creates a global suppression.
- Campaign pause/resume, progress counters, recipient inspection and manual resolution of uncertain provider outcomes.
- The eligible recipient list is snapshotted once when delivery starts. A campaign-level Redis lock prevents two workers from processing the same campaign concurrently. A claimed recipient interrupted by a worker restart is marked `unknown` and the campaign pauses rather than risking a duplicate send.
- Scheduled campaigns use RQ's scheduler. The worker must run with `--with-scheduler`. Worker jobs retry infrastructure failures, but provider-ambiguous message submissions are not automatically retried.

**Delivery semantics:** `sent` means the provider accepted the message, not that it reached the recipient's inbox. SMTP/Gmail timeouts and other ambiguous provider outcomes become `unknown`; the worker will not blindly retry them. Check the provider's sent folder/logs, then mark the recipient sent or explicitly authorize a retry. A manual retry can duplicate a message if the provider actually accepted the earlier submission.

## Milestone 6: delivery analytics and reputation management

- Immutable `delivery_events` ledger with idempotent provider event ingestion. Provider adapters can post batches to `POST /api/v1/analytics/events/provider`; configure `PROVIDER_WEBHOOK_TOKEN` to require the `X-Provider-Webhook-Token` header.
- Accepted event types: `delivery`/`delivered`, `hard_bounce`/`bounce`, `soft_bounce`, `complaint`/`spam_complaint`, `open` and `click`. Events can identify a recipient by internal `recipient_id`, provider message ID, or email address. Use stable provider event IDs to make retries idempotent.
- Hard bounces and complaints create global suppression records and suppress the contact. Soft bounces are recorded and are not retried by default; `SOFT_BOUNCE_RETRY_LIMIT` enables a small, explicit retry allowance.
- Signed per-recipient open pixels and click redirects are inserted into outgoing HTML. Click redirects accept only absolute HTTP(S) destinations. Open/click tracking can be affected by image blocking, privacy proxies and automated link scanners; treat it as directional engagement data, not proof a human read or clicked.
- Campaign reports at `GET /api/v1/analytics/campaigns/{campaign_id}` and aggregate data at `/api/v1/analytics/overview` include delivery, bounce, complaint, open and click rates. Rates are based on events received; delivery rates require provider delivery notifications.
- Account reputation at `GET /api/v1/analytics/accounts/reputation` scores provider feedback and reports effective limits. Accounts exceeding configurable bounce/complaint thresholds are automatically throttled to 25% of their configured/default throughput during account selection.
- The Analytics screen displays campaign performance and account reputation/protection status.

Provider webhooks are generic ingestion endpoints, not automatic integrations with every provider. Configure each provider to map its event payload to the documented schema and deliver it to the endpoint. `delivery` is a provider-reported delivery event, not an inbox-placement guarantee.

## Milestone 1: application foundation

- FastAPI backend with versioned `/api/v1` routes and generated OpenAPI documentation.
- React + TypeScript + Vite frontend.
- SQLAlchemy data layer with SQLite for lightweight local testing and PostgreSQL for normal operation.
- Environment-based configuration, CORS, health endpoint and Docker Compose services for PostgreSQL and Redis.
- Fernet encryption for stored provider credentials and signed tokens for OAuth state and unsubscribe links.

## Milestone 2: sending accounts and pools

- Gmail OAuth connection using the Gmail API `gmail.send` scope and encrypted OAuth credentials.
- Custom SMTP account verification and credential storage, with SSL, STARTTLS and unauthenticated relay modes (authentication is never sent over plaintext SMTP). Leave SMTP username blank for an unauthenticated relay.
- Sending-account enable/disable and removal controls.
- Sending pools with account membership, enablement and per-account weights.
- Per-account hourly and rolling 24-hour caps used by the delivery engine.

## Milestone 3: audiences and subscribers

- Create and delete reusable audiences; one contact can belong to multiple audiences.
- Import UTF-8 CSV files (up to 10 MB) with email, first name, last name, consent source and subscription status columns.
- Search and filter contacts, view audience counts, and update subscription status.
- A subscription status of `subscribed` requires a recorded consent source. Globally suppressed addresses cannot be re-subscribed.
- Unsubscribes from the contact manager and CSV imports create global suppression records.

## Milestone 4: campaign builder

- Create and edit campaign drafts with audience, sending pool, subject, preview text, sender name, reply-to, HTML and plain-text bodies.
- Validate recipient eligibility, connected accounts, active pool state and unsubscribe signing configuration before scheduling.
- Supports scheduled timestamps and basic contact-field personalization. The editor uses HTML/plain-text fields rather than a drag-and-drop designer.

## Run locally

1. Copy `backend/.env.example` to `backend/.env`.
2. Generate and set `CREDENTIAL_ENCRYPTION_KEY` and `APP_SECRET_KEY` as described in the env file. Set `APP_PUBLIC_URL` to a URL reachable by recipients; `http://localhost:8000` is only suitable for local testing.
3. Add Google OAuth web-client credentials and the exact redirect URI shown in `.env` if connecting Gmail.
4. Start PostgreSQL and Redis: `docker compose up -d` (run from the project root).
5. Backend API, from `backend/`:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   set -a; source .env; set +a
   uvicorn app.main:app --reload
   ```
6. Campaign worker, in a second terminal from `backend/` with the same virtualenv and environment:
   ```bash
   set -a; source .env; set +a
   rq worker campaigns --url "$REDIS_URL" --with-scheduler
   ```
7. Frontend, from `frontend/`: `npm install && npm run dev`.

API: http://localhost:8000/docs  
Frontend: http://localhost:5173

## Milestone 5.1 completion fixes

- SMTP account creation now correctly supports unauthenticated relays when the username is blank; authenticated plaintext SMTP remains blocked.
- Gmail reconnects preserve an existing refresh token when Google omits a replacement token, and refuse to save a connection that has no usable refresh token.
- SMTP security modes are validated at the API boundary.

## Verification

- Backend automated tests: 23 passed (Milestones 6 and 7, including provider events, suppression, tracking, automation enrolment, step delivery and completion).
- Python source compilation: passed.
- FastAPI OpenAPI generation: passed (47 API paths, including 12 automation paths).
- Full frontend dependency installation and Vite production build were not verified: `npm install` timed out in this environment. Run `npm install && npm run build` from `frontend/` before deployment.
- Live Gmail and SMTP provider sends were not performed; provider integrations are covered by local/mocked tests only.

## Important operating rules and current limitations

- Use only permission-based marketing lists. Confirm that the consent source represents genuine opt-in.
- Unsubscribes are globally suppressed. The delivery worker checks suppression immediately before every send.
- Provider event ingestion is implemented as a generic webhook contract; provider-specific webhook registration, signature verification and payload mapping must be configured separately.
- The app's hourly/daily caps are conservative local guardrails, not a statement of Gmail or SMTP provider quotas. Follow each provider's current terms and sending limits.
- Open/click tracking is approximate and can be distorted by privacy proxies and automated scanners. Provider delivery feedback is not the same as inbox placement.
- If a recipient is `unknown`, inspect provider records before resolving. Never choose retry just to clear the warning.
- Gmail OAuth tokens and SMTP credentials are encrypted at rest. Never expose secrets in API responses or logs.
- `APP_PUBLIC_URL` must be reachable by recipients for unsubscribe links to work.
- The local app uses `create_all` plus small compatibility migrations. Use Alembic migrations, HTTPS, authentication, backups and operational monitoring before production deployment.

## Milestone 7: automated email journeys and workflow orchestration

- Create and manage multi-step automations with draft, active and paused states.
- Each step references a dedicated saved campaign draft as its message template. A campaign can be assigned to only one automation step; this prevents duplicate campaign-recipient keys and protects templates from being edited or separately scheduled while in use.
- Configure step order and a delay in minutes. The first step's delay is measured from enrolment; later steps' delays are measured from successful completion of the preceding step.
- Enrol contacts manually with `POST /api/v1/automations/{automation_id}/enroll`, or trigger enrolment with `POST /api/v1/automations/events` using a configured event name and contact ID. Optional `trigger_config` supports a simple contact-attribute equality condition (`{"attribute":"plan","equals":"pro"}`).
- Automation jobs use the existing RQ worker and sending adapters, account pools, throughput limits, unsubscribe headers, tracking, and suppression checks. Each message is sent individually, and the worker schedules the next due step.
- Contacts must be subscribed at enrolment and are rechecked before every step. Unsubscribed/suppressed contacts are stopped. Optional `stop_on_engagement` stops an enrollment after a recorded open or click event.
- Pause/resume automations, stop individual enrollments, inspect enrollment progress, and resolve uncertain provider outcomes. `unknown` outcomes require an explicit operator decision (`assume_sent` or `retry`) and are never blindly resent.
- API routes are under `/api/v1/automations`; see generated OpenAPI docs for request schemas.

**Trigger integration note:** Event-based enrolment is an explicit event-ingestion contract. Your form, checkout or CRM integration must call the event endpoint when the named event occurs; CSV import does not silently fire external business events. Open/click-based stop conditions use the directional engagement signals described in Milestone 6.

**Operational note:** Run the same RQ worker command documented above. Automation scheduling is durable through RQ/Redis, but it is not real-time; actual execution depends on worker availability and the configured Redis scheduler.


## Milestone 8 — Deliverability intelligence

- Recipient-domain feedback aggregation (`GET /api/v1/intelligence/domains`).
- Per-account 30-day sending guidance with suggested conservative pacing (`GET /api/v1/intelligence/sending-guidance`).
- Campaign preflight checks for subject/content, audience eligibility, active sending pool and connected accounts (`GET /api/v1/intelligence/campaigns/{campaign_id}/preflight`).
- Frontend Deliverability workspace for domain health and account guidance.

These are advisory signals, not inbox-placement guarantees. Recommendations require sufficient provider event coverage; low-volume domain rates are volatile. Preflight does not send messages or modify campaign state.

## Milestone 9 — Performance Reporting

Milestone 9 adds a dedicated Reports workspace and reporting endpoints:

- Date-filtered campaign performance totals and rates.
- Daily delivery, bounce, complaint, open and click event trends.
- Side-by-side comparison of 2–10 campaigns for a selected period.
- CSV export of campaign performance.
- Automation enrollment lifecycle totals and configured journey-step summaries.

Reporting uses recorded provider and tracking events; it does not claim inbox placement or downstream sales attribution. Open/click activity can be inflated by privacy proxies and automated scanners. Campaign comparison and trend reporting are descriptive and do not change campaign delivery behavior.


## Milestone 10 — Production readiness and operations

### Security configuration

- Set `APP_ENV=production` to enable production configuration checks, trusted-host validation, HSTS, and disable interactive API documentation.
- Production requires `APP_SECRET_KEY` (32+ characters), `ADMIN_PASSWORD_HASH`, `SESSION_COOKIE_SECURE=true`, `CREDENTIAL_ENCRYPTION_KEY`, and PostgreSQL (`DATABASE_URL`). Generate keys with:
  - `python -c "import secrets; print(secrets.token_urlsafe(48))"`
  - `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- Use the single-owner login and signed HTTP-only session cookie. Keep the password hash and signing/encryption keys server-side. Do not expose the API directly to the internet; put HTTPS and preferably a VPN or authenticated edge gateway in front of the frontend.
- Set `FRONTEND_ORIGIN` to the exact HTTPS origin and `TRUSTED_HOSTS` to the comma-separated public API hostnames. Set `APP_PUBLIC_URL` to the public HTTPS API URL so unsubscribe links work.
- Keep `.env` out of source control and backups that are accessible to untrusted users. Back up the encryption key separately: losing it makes stored provider credentials unrecoverable.

### Deployment with Docker Compose

1. Extract the project and copy `.env.example` to `.env` at the project root.
2. Generate the owner password hash with `python backend/scripts/hash_password.py`. Paste the complete output into `.env` with **single quotes** around it because Compose expands `$` in unquoted values, for example `ADMIN_PASSWORD_HASH='pbkdf2_sha256$600000$...'`.
3. Set strong unique values for `APP_SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, and `POSTGRES_PASSWORD`. Add the Google OAuth client ID and secret if Gmail integration is required.
4. Set `APP_ENV=production` and `SESSION_COOKIE_SECURE=true`. Replace `yourdomain.com` in `TRUSTED_HOSTS` with your hostname while retaining both `127.0.0.1` and `localhost`, e.g. `TRUSTED_HOSTS=yourdomain.com,127.0.0.1,localhost`. Set both `FRONTEND_ORIGIN` and `APP_PUBLIC_URL` to `https://yourdomain.com`. Set `GOOGLE_REDIRECT_URI=https://yourdomain.com/api/v1/accounts/gmail/callback` and register that exact URI in the Google Cloud OAuth client.
5. Provide your own HTTPS reverse proxy (for example, Caddy, Nginx, or a managed load balancer) in front of the frontend container. The Compose frontend is bound only to `127.0.0.1:8080`; terminate TLS at your reverse proxy and forward requests to that address. Do not expose the API container directly to the internet.
6. From the project root, run `docker compose up -d --build`.
7. Check `https://yourdomain.com/api/v1/health/ready` for database and Redis readiness, then inspect `docker compose logs -f api worker frontend` if needed.

The API health check uses `127.0.0.1`, so that address and `localhost` must remain in `TRUSTED_HOSTS` alongside the public hostname. Compose reads `.env` values; quote the password hash because it contains `$` characters. The Nginx frontend accepts CSV uploads up to 12 MB; the API enforces a 10 MB CSV content limit. Back up PostgreSQL regularly and keep `APP_SECRET_KEY` and `CREDENTIAL_ENCRYPTION_KEY` backed up separately and securely.

Before emailing real recipients, send test messages only to addresses you control. Verify that unsubscribe works directly and is not click-tracked, and confirm SPF, DKIM, and DMARC are correctly published and aligned for the sending domain. Use only genuine permission-based opt-in contacts.

### Schema migrations

Production startup no longer calls `create_all`. Run `cd backend && alembic upgrade head` as part of deployment. Development retains automatic table creation for the local starter. The initial migration establishes the current schema for new deployments; future model changes must be represented by explicit Alembic revisions and reviewed before deployment.

### Operational safety

- Every response includes an `X-Request-ID` (or echoes a supplied request ID) for log correlation.
- Security response headers include `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy`; production adds HSTS.
- Worker jobs retain their campaign/automation Redis locks and delivery idempotency behavior. Run one or more dedicated RQ workers against the `campaigns` queue.
- Keep provider credentials encrypted and never log raw OAuth/SMTP secrets. Restrict database, Redis, `.env`, and backup access to the application operator.

### Production checklist / known boundaries

Milestone 10 established production configuration checks, migrations, persistent Compose services, and dependency readiness. Milestone 11 replaces the earlier API-key-only access arrangement with owner login, session cookies, and CSRF checks. This remains a single-owner application, not a multi-user identity/roles system. A managed TLS reverse proxy is still an operator responsibility. Verify live Gmail/SMTP delivery, OAuth redirect configuration, DNS/SPF/DKIM/DMARC, provider webhook mapping, unsubscribe reachability, and restore procedures in the target environment before sending real campaigns.

## Milestone 11 — Single-user production hardening

### Owner login

The browser now authenticates with an HTTP-only signed session cookie. Mutating API requests also require a matching CSRF cookie/header pair. The former Nginx `X-API-Key` injection is removed: a shared API key injected by the public frontend is not user authentication.

Generate a password hash without putting the plaintext password in shell history:

```bash
python backend/scripts/hash_password.py
```

Copy the printed `ADMIN_PASSWORD_HASH` value into the project-root `.env`. In production, set `SESSION_COOKIE_SECURE=true`, keep `APP_SECRET_KEY` stable, and serve the app only over HTTPS. Use a long unique owner password. `ADMIN_PASSWORD_HASH` is a PBKDF2-SHA256 hash; the plaintext password is not stored.

Login endpoints are `/api/v1/auth/login`, `/api/v1/auth/me`, and `/api/v1/auth/logout`. OAuth Gmail initiation now requires an authenticated owner session; the signed OAuth state is bound to that session and expires after ten minutes. The callback uses a SameSite=Lax session cookie so Google's top-level redirect can return the session binding.

### Worker monitoring

`/api/v1/health/workers` reports RQ worker heartbeats separately from API/DB/Redis readiness. A worker is considered healthy only when its heartbeat is no older than 120 seconds. This endpoint is operational visibility, not a guarantee that every queued job will finish.

### Templates, settings and dashboard

Templates now have authenticated CRUD endpoints and a workspace. Settings displays safe configuration status only; secrets are never returned. Overview statistics are loaded from persisted campaign, contact, automation and delivery records.

### Database backup and restore

Run `scripts/backup.sh` from the project root after setting `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. It creates a compressed `pg_dump` under `backups/`. Restore with `scripts/restore.sh backups/your-file.dump`; restore requires typing `RESTORE` because it replaces database contents. Test restores regularly. Back up `CREDENTIAL_ENCRYPTION_KEY` and `APP_SECRET_KEY` separately in a secure secrets vault: losing the encryption key makes stored provider credentials unrecoverable.

### Deployment notes

Compose reads `.env` from the project root. `backend/.env` is for direct local backend development. Do not expose the API or frontend publicly without an HTTPS reverse proxy and an additional network perimeter such as VPN or an authenticated access gateway. The owner login is the application authentication boundary; do not rely on the old API key mechanism.

## Release 11.2 — patch release (fixes on top of 11.1)

**Operator-visible changes**
- New `INTEGRATION_EVENT_TOKEN` in `.env`. The automation event endpoint now uses this dedicated token (503 if unset, 401 if wrong); the provider webhook token is no longer accepted there.
- `python backend/scripts/hash_password.py` now prints `ADMIN_PASSWORD_HASH='...'` in single quotes. Keep the quotes: Docker Compose otherwise expands `$` inside the hash and login can never succeed.
- The worker runs with `--worker-ttl 60` and has a Docker healthcheck (heartbeat ≤ 120 s), so `/api/v1/health/workers` no longer reports an idle worker as unhealthy.
- nginx re-resolves the API address at request time (no stale DNS after an API restart). Login throttling moved from nginx into the API: 5 failed attempts per client per 15 minutes (plus a global backstop of 40), returning 429; it uses Redis and fails open if Redis is down. `TRUSTED_PROXY_HOPS` (default 2) says how many proxies sit in front of the API so a forged `X-Forwarded-For` cannot dodge the limit. The frontend container no longer receives the full `.env`.
- `DATABASE_URL` may be given as `postgres://` or `postgresql://` (as Render supplies it); it is converted for the psycopg 3 driver automatically.
- Logout revokes the session server-side (Redis), and changing the admin password invalidates all existing sessions.

**Fixes**
- Saving a draft campaign with no audience/pool no longer returns 500; unknown audience/pool ids return 422.
- Deleting an audience or pool used by a campaign, or an account with send history, returns 409 instead of 500.
- Editing a scheduled campaign no longer shifts its time by your UTC offset on every save.
- Audience view shows a **Suppressed** count and filter.
- CSV report export neutralises spreadsheet formulas (`= + - @`).
- Delayed automation steps are de-duplicated, so a retry cannot multiply a journey.
- Alembic baseline `0001` is now a frozen snapshot (no longer reads live models), verified on PostgreSQL for fresh install, re-run, downgrade and legacy upgrade.
- CSV import uses batched lookups: 40,000 rows import in about 11 s (was ~15 s per 4,000).

**Verified:** 54 backend tests, frontend build, Alembic on PostgreSQL 16, a 32-check end-to-end run (real PostgreSQL, Redis, RQ worker, SMTP server), the nginx config (`nginx -t` and live proxying with the environment substitution the Docker image performs), and a production-mode boot with a Render-style `postgres://` URL.
**Not verified / not included:** the Docker images and `render.yaml` were never run on Docker/Render themselves (the Blueprint is written from Render's documented schema; Render will flag anything it dislikes); Gmail OAuth was not tested against Google; there is still no bounce/complaint ingestion, test-send, or multi-user support.


## Deploying on Render

`render.yaml` is a Blueprint for the four pieces Render needs. Compose and `scripts/backup.sh` are for self-hosting and are not used there.

| Render resource | Purpose |
|---|---|
| `doven-web` (web service) | nginx: serves the React app and proxies `/api/` to the API over the private network. **This is the only public URL.** |
| `doven-api` (private service) | FastAPI. Runs `alembic upgrade head` on each deploy. |
| `doven-worker` (background worker) | RQ worker + scheduler. Without it nothing is ever sent. |
| `doven-db` / `doven-redis` | Managed PostgreSQL and Key Value (set to `noeviction` so queued jobs are never dropped). |

**Steps**
1. Push the project to GitHub/GitLab, then Render → New → Blueprint → select the repo. Keep every resource in one region.
2. Fill the prompted values on **both** `doven-api` and `doven-worker` (they must match):
   - `APP_SECRET_KEY`: 48+ random characters. `CREDENTIAL_ENCRYPTION_KEY`: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`.
   - `ADMIN_PASSWORD_HASH`: output of `python backend/scripts/hash_password.py`, pasted **without** the single quotes (the quotes are only for `.env` files; the Render dashboard does not expand `$`).
   - `APP_PUBLIC_URL` and `FRONTEND_ORIGIN`: the public URL of `doven-web` (your custom domain once attached), e.g. `https://mail.example.com`. Unsubscribe and tracking links in sent emails use this, so set your final domain **before** sending.
   - `TRUSTED_HOSTS`: that domain (comma-separate extras, e.g. the `*.onrender.com` name). The API rejects other `Host` headers.
   - `GOOGLE_CLIENT_ID/SECRET` and `GOOGLE_REDIRECT_URI=https://<your-domain>/api/v1/accounts/gmail/callback` (add the same URI in Google Cloud Console). `INTEGRATION_EVENT_TOKEN` / `PROVIDER_WEBHOOK_TOKEN`: long random strings, or blank to disable.
3. Deploy, open the URL, and log in. Check **Settings** (all configuration items should be green) and `/api/v1/health/workers` (a worker should be listed as healthy).

**Notes**
- Always-on paid instances are needed for the API and worker; free instances sleep, which stops scheduled sends and breaks unsubscribe/tracking links.
- Back up with Render's managed Postgres backups, not `scripts/backup.sh`. Keep `CREDENTIAL_ENCRYPTION_KEY` and `APP_SECRET_KEY` in a password manager: losing the encryption key makes stored mail-account credentials unrecoverable.
- Plan names in `render.yaml` (`starter`, `basic-256mb`) reflect Render's tiers as I know them; Render will tell you if one needs changing.
- Sending limits still apply: Gmail/SMTP daily caps are enforced per account by the app, and a new Gmail account should be warmed up slowly.


## Deploying free on Render (no Blueprint, no payment method)

Blueprints and background workers need a paid Render account, so this route puts everything in **one free web service** built from `Dockerfile.free`: the React app, the API and the background worker run in the same container (`free/start.sh`). Use external free services for the database, because Render's free Postgres is deleted after 30 days.

**Limits you must accept (Render's published free-tier rules)**
- **SMTP does not work.** Render blocks outbound ports 25, 465 and 587 on free instances. Use **Gmail (OAuth)** sending accounts only; those go over HTTPS.
- The service sleeps after 15 minutes without traffic. A sleeping service sends nothing and its scheduler is off. Waking takes about a minute. Fix: create a free monitor at uptimerobot.com that requests `https://<your-service>.onrender.com/api/v1/health` every 5 minutes. One always-on service uses about 744 of the 750 free hours per month, so run no other free web service in the same workspace.
- Free Key Value (Redis) is in-memory and is emptied when it restarts. On every boot the app re-queues scheduled/queued/sending campaigns and active automations from the database if Redis was wiped.
- Free instances have 512 MB RAM, one instance, no disk. Everything important lives in Postgres.

**Steps**
1. **Database:** create a free Postgres at neon.tech (or supabase.com). Copy the **direct, non-pooled** connection string (it ends with `?sslmode=require`).
2. **Redis:** Render dashboard, New, Key Value, Free. Copy its **Internal** URL. Create it in the region you will use for the web service.
3. **Web service:** New, Web Service, connect the repo, then: Language **Docker**, **Dockerfile Path** `./Dockerfile.free`, same region as Redis, instance type **Free**. Name it something unique; your URL will be `https://<name>.onrender.com`.
4. **Environment variables** (Advanced, or Environment tab):

| Key | Value |
|---|---|
| `APP_ENV` | `production` |
| `SESSION_COOKIE_SECURE` | `true` |
| `ENABLE_DOCS` | `false` |
| `DATABASE_URL` | the Neon/Supabase string from step 1 |
| `REDIS_URL` | the Internal URL from step 2 |
| `APP_SECRET_KEY` | 48+ random characters |
| `CREDENTIAL_ENCRYPTION_KEY` | Fernet key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` |
| `ADMIN_PASSWORD_HASH` | output of `python backend/scripts/hash_password.py`, pasted **without** the single quotes |
| `APP_PUBLIC_URL` and `FRONTEND_ORIGIN` | `https://<name>.onrender.com` (or your custom domain) |
| `TRUSTED_HOSTS` | `<name>.onrender.com` (and your custom domain, comma separated) |
| `TRUSTED_PROXY_HOPS` | `1` (Render's load balancer is the only proxy here) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | from Google Cloud Console |
| `GOOGLE_REDIRECT_URI` | `https://<name>.onrender.com/api/v1/accounts/gmail/callback` (add it in Google Cloud Console too) |
| `INTEGRATION_EVENT_TOKEN`, `PROVIDER_WEBHOOK_TOKEN` | random strings, or leave unset |

5. Deploy (the first deploy fails if the variables are not all set; add them and redeploy). Then open the URL, log in, check **Settings**, and open `/api/v1/health/workers` to confirm a worker is listed.
6. Set up the UptimeRobot monitor described above.

Google tip: if your OAuth consent screen is in **Testing** mode, Google expires Gmail refresh tokens after 7 days. Publish the app (**In production**) for personal use; Google will show an "unverified app" warning that you can click through.


### Public homepage and sign-in address
`/` is now a public landing page (`frontend/public/home.html`, needed for Google OAuth branding review); the dashboard and login live at **`/app`**. `/privacy.html` is public too. After connecting Gmail the user returns to `/app`. Edit the text of both pages in `frontend/public/`.
