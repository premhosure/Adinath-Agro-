# Adinath Agro Service ERP — Staging & Production Deployment Runbook

## 1. Environment Isolation Matrix

| Environment | `APP_ENV` | PostgreSQL Target | Migration URI | Backup Storage |
| --- | --- | --- | --- | --- |
| **Local** | `local` | Docker PostgreSQL 16 (`localhost:5433/adinath_agro_erp`) | `localhost:5433` | `backups/local/` |
| **Staging** | `staging` | Dedicated Supabase Staging (`pooler.supabase.com:6543`, `sslmode=require`) | `DIRECT_DATABASE_URL` (`:5432`) | `/var/backups/adinath-agro-erp/staging/` |
| **Production** | `production` | Separate Dedicated Supabase Production (`pooler.supabase.com:6543`, `sslmode=require`) | `DIRECT_DATABASE_URL` (`:5432`) | `/var/backups/adinath-agro-erp/production/` |

Safeguards:
- Automated tests (`pytest`) abort if `APP_ENV=production` or if the target DB host is non-local (`tests/conftest.py`).
- FastAPI `lifespan` calls `assert_production_startup_ready()` and refuses startup in `production` if `JWT_SECRET_KEY`, `OTP_HMAC_SECRET`, `TOTP_ENCRYPTION_KEY`, `BACKUP_ENCRYPTION_KEY`, `CORS_ORIGINS`, `FRONTEND_BASE_URL`, or SSL/database isolation checks fail.
- Never reuse Staging secrets, Supabase projects, or local Docker credentials in Production.

---

## 2. Secret Generation & Security Configuration

Inject all secrets via your platform Secret Manager (never commit `.env.staging`, `.env.production`, `.dump`, or private keys to Git).

Generate four independent 64-character secrets per environment:

```bash
python3 -c "import secrets; print('JWT_SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('OTP_HMAC_SECRET=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('TOTP_ENCRYPTION_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('BACKUP_ENCRYPTION_KEY=' + secrets.token_urlsafe(48))"
```

Mandatory Production Settings:
- `DEBUG=false`, `EXPOSE_API_DOCS=false` (disables `/docs`, `/redoc`, `/openapi.json`), `LOG_FORMAT=json`.
- `CORS_ORIGINS="https://<your-erp-domain>"` and `FRONTEND_BASE_URL="https://<your-erp-domain>"` (HTTPS only, never `*`, never `localhost`).
- `TRUST_PROXY_HEADERS=true` when behind Nginx / Cloudflare / Cloud Run / Render, combined with Uvicorn `--proxy-headers` so IP-based OTP rate limits work per client instead of sharing `127.0.0.1`.
- Token lifetime & lockout defaults: `ACCESS_TOKEN_EXPIRE_MINUTES=15`, `REFRESH_TOKEN_EXPIRE_DAYS=7`, `INACTIVITY_TIMEOUT_MINUTES=30`, `MAX_FAILED_LOGIN_ATTEMPTS=5`, `ACCOUNT_LOCKOUT_MINUTES=15`.
- Note on client session tokens: Authentication uses short-lived Bearer JWTs plus rotating SHA-256 hashed opaque refresh tokens (no persistent cookies); `/api/auth/*` and `/api/account/*` responses carry `Cache-Control: no-store`.

---

## 3. Email & Indian SMS Provider Setup

Neither Email nor SMS falls back to fake/mock delivery; unconfigured providers intentionally fail closed (`HTTP 503`).

### Email (`EMAIL_PROVIDER`)
Supported options in `backend/app/services/messaging.py`:
- **`smtp`**: `SMTP_HOST`, `SMTP_PORT` (`587`), `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS=true`, `EMAIL_FROM_ADDRESS`.
- **`resend`** / **`sendgrid`**: `EMAIL_API_KEY`, `EMAIL_FROM_ADDRESS`, optional `EMAIL_API_URL`.
- **`webhook`**: custom HTTPS mailer `EMAIL_API_URL`, optional bearer `EMAIL_API_KEY`.

### Mobile SMS OTP for India (`SMS_PROVIDER`)
Supported Indian DLT gateways:
- **`msg91`**: `SMS_API_KEY` (authkey), `SMS_SENDER_ID`, `SMS_TEMPLATE_ID` (DLT approved OTP template), optional `SMS_ENTITY_ID`.
- **`fast2sms`**: `SMS_API_KEY`, `SMS_SENDER_ID`, `SMS_TEMPLATE_ID` (DLT route when template ID is provided).
- **`twilio`**: `SMS_ACCOUNT_SID`, `SMS_API_KEY` (Auth Token), `SMS_FROM_NUMBER`.
- **`webhook`**: custom DLT SMS gateway `SMS_API_URL`, optional `SMS_API_KEY`, `SMS_SENDER_ID`, `SMS_TEMPLATE_ID`, `SMS_ENTITY_ID`.

Verify live provider configuration via `GET /api/auth/providers/status` and test Forgot Password + Employee Invite flows against staging recipients before opening Production to users.

---

## 4. Shop Profile, GST & Financial Year Checklist (Before Live Billing)

Before issuing live customer invoices or filing preparation returns:
1. Open **Settings -> Business Profile** (`PUT /api/billing/shop-settings`) as Owner and verify:
   - Exact legal shop name, address, phone, and email for A4 invoices.
   - 15-character Indian `gstin` and matching 2-digit Indian `state_code` (e.g. Karnataka `29`, Maharashtra `27`). **Note:** Current local development DB contains `gstin=None` and `state_code='59'` (invalid Indian GST state code), which would classify intra-state transactions as IGST until updated with the owner's verified GST registration details.
   - Approved `invoice_prefix` and starting `next_invoice_number`.
2. Open **Settings -> Fiscal Year & Accounting Periods** and create/activate the current Indian financial year (`01 April` – `31 March`, e.g., `FY 2026-27`), confirming monthly periods start `OPEN`.
3. Verify Chart of Accounts GST control accounts (`1310`/`1320`/`1330` Input CGST/SGST/IGST, `2310`/`2320`/`2330` Output CGST/SGST/IGST) with a sample transaction and Trial Balance / Balance Sheet check.

---

## 5. Controlled Release & Database Migration Workflow

### Step A — Pre-Flight & Staging Release
1. Populate Staging secret manager from `backend/.env.staging.example`.
2. Validate Staging configuration before booting:
   ```bash
   ENV_FILE=.env.staging python -m app.cli.readiness --with-db --strict
   ```
3. Take an encrypted pre-migration backup using `DIRECT_DATABASE_URL` (`:5432`, never pooler `:6543`):
   ```bash
   ENV_FILE=.env.staging python -m app.cli.backup create --type PRE_MIGRATION --notes "Before release"
   ```
4. Run Alembic migrations via `DIRECT_DATABASE_URL`:
   ```bash
   ENV_FILE=.env.staging alembic upgrade head && alembic current && alembic check
   ```
5. Build production frontend assets (`frontend/.env.staging.example` / `.env.production.example`):
   ```bash
   cd frontend && npm ci && npm test && npm run build
   ```
6. Deploy FastAPI (`backend/Dockerfile`) + Nginx (`deploy/nginx/adinath-agro-erp.conf.example`), then verify:
   - `GET /api/health` -> `200 {"status": "ok"}`
   - `GET /api/health/db` -> `200 {"database": "connected"}`
   - `GET /api/health/ready` -> `200 {"status": "ready", "migrations_at_head": true}`
   - Owner login, TOTP, password reset OTP, invoice print, GRN, expense, and GST compliance reports.

### Step B — Production Release
1. Repeat pre-migration backup (`--type PRE_MIGRATION`), run `python -m app.cli.readiness --with-db --strict`, and confirm Supabase backup/PITR plan status in Supabase Dashboard (never assume PITR without checking the active plan).
2. Run `alembic upgrade head` against Production `DIRECT_DATABASE_URL` (`:5432`). Never reset or drop existing Production tables.
3. Roll out new containers + built `frontend/dist`, verify `/api/health/ready`, and review **Settings -> Backup & Recovery** + **Audit Logs**.

---

## 6. Controlled Rollback Procedure

If a release causes functional or database errors:
1. Drain / stop new API traffic (put Nginx maintenance response or point upstream back to previous backend container image + previous `frontend/dist`).
2. Take an emergency forensic backup before any schema downgrade:
   ```bash
   ENV_FILE=.env.production python -m app.cli.backup create --type MANUAL --notes "Pre-rollback forensic backup"
   ```
3. If the release introduced a schema migration that must be undone, first verify whether `alembic downgrade <prev_rev>` is safe for newly written rows, OR restore the verified pre-migration encrypted `.dump.enc` into an **isolated verification database** first (`python -m app.cli.backup restore-target --id <uuid> --target-db adinath_prod_verify --yes`), check `alembic_version` and GL `DR == CR`, and only then perform administrator cutover under dual-admin sign-off.
4. Re-verify `/api/health/ready`, Owner login, Trial Balance, and Balance Sheet equality.
