# Adinath Agro Service ERP — Database Backup & Recovery Guide

## 1. Environment Strategy Summary

Local development, staging, and production use strictly isolated databases and storage paths (`<BACKUP_DIR>/<APP_ENV>/`), never storing credentials inside backups, logs, or Git.

| Environment | Database Target | Backup Method | Encryption at Rest | Restoration Policy |
| --- | --- | --- | --- | --- |
| **Local (`local`)** | Docker PostgreSQL 16 (`adinath_agro_postgres`, `localhost:5433/adinath_agro_erp`) | Automated `docker exec` `pg_dump -Fc` custom format + TOC `pg_restore --list` verification | Optional locally; automatic `.dump.enc` (`AES256-CTR-HMAC-SHA256`) when `BACKUP_ENCRYPTION_KEY` is set | Safe UI sandbox verification OR separate target DB via `scripts/restore-local.ps1` |
| **Staging (`staging`)** | Dedicated Supabase Staging PostgreSQL (`DIRECT_DATABASE_URL` port `5432`, `sslmode=require`) | Independent `pg_dump -Fc` over `DIRECT_DATABASE_URL` + Supabase dashboard backups | **Required** (`BACKUP_REQUIRE_ENCRYPTION=true`, `BACKUP_ENCRYPTION_KEY` in secret manager) | Restore first to an isolated staging verification database / Supabase clone; never touch Production |
| **Production (`production`)** | Dedicated Production Supabase PostgreSQL (`DIRECT_DATABASE_URL` port `5432`, `sslmode=require`) | Independent encrypted `pg_dump -Fc` off-server + Supabase managed backups/PITR (verify plan) | **Required** (`BACKUP_REQUIRE_ENCRYPTION=true`, strong 32+ char `BACKUP_ENCRYPTION_KEY`) | **Admin CLI / Infrastructure-controlled ONLY** (interactive UI restore disabled in `production`) |

---

## 2. Configuration & Retention Policy

Configure via environment variables in `backend/.env` (or secret manager in staging/production):

- `BACKUP_DIR`: Isolated root storage directory (gitignored cleanly).
- `BACKUP_ENCRYPTION_KEY`: Minimum 16-character secret (32+ recommended in staging/production).
- `BACKUP_REQUIRE_ENCRYPTION`: Set `true` in staging and production so backups fail closed if no key is configured.
- `BACKUP_SCHEDULE_ENABLED`: `true` enables the periodic FastAPI background schedule check, or use Windows Task Scheduler / Linux cron invoking `python -m app.cli.backup run-scheduled`.
- `BACKUP_RETENTION_DAILY=7` | `BACKUP_RETENTION_WEEKLY=4` | `BACKUP_RETENTION_MONTHLY=6` (`12` in prod) | `BACKUP_RETENTION_PRE_MIGRATION=10`.
- `SUPABASE_PLAN` & `SUPABASE_PITR_ENABLED`: Set explicitly according to your verified Supabase plan. **Never assume Point-in-Time Recovery (PITR) is active unless verified in Supabase Dashboard -> Database -> Backups.**
  - Supabase **Free** tier typically does **not** include automated downloadable backups or PITR (`SUPABASE_PITR_ENABLED=false`), making independent `pg_dump` backups critical.
  - Supabase **Pro** tier includes daily automated backups; **PITR** is a separate paid add-on and must be explicitly enabled and verified.

---

## 3. Local Development Backup & Restore Commands (Windows PowerShell)

### Manual or Pre-Migration Backup

```powershell
# Standard manual backup
.\scripts\backup-local.ps1 -Type MANUAL -Notes "Before testing bulk operation"

# Mandatory pre-migration backup before `alembic upgrade head`
.\scripts\backup-local.ps1 -Type PRE_MIGRATION -Notes "Before 0012 migration"
```

### Scheduled Automated Backup (Windows Task Scheduler)

Schedule daily execution (e.g., 02:00 AM) running:

```powershell
C:\Users\Prem\Desktop\AdinathAgro\backend\.venv\Scripts\python.exe -m app.cli.backup run-scheduled
```

This automatically classifies Day 1 as `MONTHLY`, Sunday as `WEEKLY`, and other days as `DAILY`, verifies SHA-256 + `pg_restore --list`, and removes expired backups outside retention limits while protecting the latest valid backup and unexpired `retain_until` records.

### Safe Restoration Into a Separate Target Database

1. List backups and copy the Backup UUID:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.cli.backup list
```

2. Restore into a separate verification database (`adinath_agro_erp_restore_test`):

```powershell
.\scripts\restore-local.ps1 -BackupId "<BACKUP_UUID>" -TargetDatabase "adinath_agro_erp_restore_test"
```

The CLI automatically checks SHA-256, verifies HMAC & decrypts (if `.dump.enc`), recreates `adinath_agro_erp_restore_test`, runs `pg_restore --exit-on-error`, and verifies:
- `alembic_version` matches active head
- Double-entry GL balance (`SUM(debit_amount) == SUM(credit_amount)` across all journals)
- Zero negative stock across `inventory_balances` and `batch_inventory_balances`
- Business record counts across `users`, `products`, `suppliers`, `customers`, `purchase_orders`, `goods_receipt_notes`, `supplier_bills`, `supplier_payments`, `sales_invoices`, `sales_deliveries`, `customer_receipts`, `expenses`, `accounts`, `journal_entries`, and `audit_logs`.

---

## 4. Staging & Production (Supabase) Procedure

1. **Always use `DIRECT_DATABASE_URL` (port `5432`, `sslmode=require`)**, never the transaction pooler port `6543`, when running `pg_dump` or `pg_restore`:

```bash
ENV_FILE=/etc/adinath/.env.staging python -m app.cli.backup create --type PRE_MIGRATION --notes "Pre-release backup"
```

2. **Staging Restore Verification:** Restore to an isolated staging restore-test database or Supabase staging branch/project first, run Alembic head & financial invariant checks (`verify_restored_database_contents`), and confirm ERP smoke checks pass before touching production.
3. **Production Recovery (Administrator Controlled Only):**
   - Stop/drain API traffic (maintenance mode) to avoid split-brain writes.
   - Take an emergency snapshot/backup of the current damaged database for forensics if readable.
   - Verify the target `.dump.enc` archive (`python -m app.cli.backup verify --id <uuid>`).
   - Restore to a fresh/staging Supabase database first to verify GL balance & row counts.
   - Cut over connection strings or perform provider-controlled Supabase PITR / restore under dual-admin sign-off, then run `alembic current` and `/api/health/db`.
