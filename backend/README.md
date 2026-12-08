# Adinath Agro Service ERP — Backend

FastAPI backend foundation for Adinath Agro Service ERP.

## Project Structure

```text
backend/
├── .env.example            # Local Docker sample environment configuration
├── .env.staging.example    # Supabase Staging sample template
├── .env.production.example # Supabase Production sample template
├── .gitignore              # Git exclusions for .venv, secrets, and caches
├── README.md
├── alembic.ini             # Alembic configuration
├── pytest.ini              # Pytest configuration
├── requirements.txt        # Pinned Python dependencies
├── alembic/                # Database migration environment and scripts
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
├── app/
│   ├── main.py             # FastAPI application entry point
│   ├── api/
│   │   ├── router.py       # Central API router (/api)
│   │   └── routes/         # Route modules (health.py, etc.)
│   ├── core/
│   │   └── config.py       # Pydantic Settings configuration (local/staging/prod)
│   ├── db/
│   │   ├── base.py         # SQLAlchemy 2.x DeclarativeBase & naming conventions
│   │   └── session.py      # SQLAlchemy Engine, SessionLocal, get_db, health check
│   ├── models/             # SQLAlchemy ORM models registry
│   ├── schemas/            # Pydantic request/response schemas
│   └── services/           # Business logic layer
└── tests/                  # Pytest test suite (local DB only)
```

## Environment Architecture

The backend maintains three strictly isolated environments with separate credentials and databases:

| Environment | `APP_ENV` | Database Target | Purpose |
| --- | --- | --- | --- |
| **Local** | `local` | Docker Desktop PostgreSQL (`docker-compose.yml`, host port `5433`) | Local development and automated Pytest runs |
| **Staging** | `staging` | Dedicated Supabase PostgreSQL project (`sslmode=require`) | Pre-production integration & migration verification |
| **Production** | `production` | Separate dedicated Supabase PostgreSQL project (`sslmode=require`) | Live production hosting (never Docker Desktop) |

- Docker Desktop is used **strictly** for local development and testing.
- All three environments share the same FastAPI, SQLAlchemy 2.x (`psycopg` v3), and Alembic setup via environment variables (`DATABASE_URL`, optional `DIRECT_DATABASE_URL` for Alembic migrations over Supabase direct connections, `POSTGRES_SSLMODE`, and `DB_PREPARED_STATEMENTS`).
- Automated tests include a guard in `tests/conftest.py` preventing execution when `APP_ENV=production` or when targeting any non-local database host.

## Prerequisites

- Python 3.12
- Existing virtual environment at `backend/.venv`
- Docker Desktop (for local PostgreSQL via root `docker-compose.yml`)

## Setup & Running Locally

All commands below assume your working directory is `backend/`.

### 1. Activate the Virtual Environment

**Windows (PowerShell):**

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
```

**Windows (Command Prompt):**

```cmd
cd backend
.venv\Scripts\activate.bat
```

**macOS / Linux:**

```bash
cd backend
source .venv/bin/activate
```

### 2. Install Dependencies (if needed)

The virtual environment at `backend/.venv` already includes the dependencies listed in `requirements.txt`. To sync dependencies in a fresh environment:

```bash
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and update values for your environment (do not commit `.env`):

**PowerShell:**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**

```bash
cp .env.example .env
```

Configuration is loaded via Pydantic Settings (`app/core/config.py`, optionally overridden with `ENV_FILE`):

- `APP_NAME`, `APP_VERSION`, `APP_ENV` (`local` | `staging` | `production`), `DEBUG`, `API_PREFIX`
- `CORS_ORIGINS` (comma-separated URLs or JSON list)
- `POSTGRES_HOST`, `POSTGRES_PORT` (defaults to `5433` on host to avoid colliding with existing local `5432` instances), `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_SSLMODE`
- `DATABASE_URL` (full PostgreSQL URI; `postgres://` and `postgresql://` are normalized to `postgresql+psycopg://`, with `sslmode=require` applied automatically for remote staging/production hosts)
- `DIRECT_DATABASE_URL` (optional direct/session URI for Alembic migrations when `DATABASE_URL` uses a PgBouncer pooler such as Supabase `:6543`)
- `SQLALCHEMY_ECHO`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE`, `DB_PREPARED_STATEMENTS`

### 4. Start Local PostgreSQL (Docker Desktop)

From the project root (`AdinathAgro/`), start the PostgreSQL container defined in `../docker-compose.yml`:

```powershell
docker compose --env-file backend/.env up -d
```

Check container readiness:

```powershell
docker compose ps
```

### 5. Start the FastAPI Development Server

```bash
uvicorn app.main:app --reload
```

Available endpoints:

- Health check: `GET http://127.0.0.1:8000/api/health`
- Database health check: `GET http://127.0.0.1:8000/api/health/db`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`

## Running Tests

Ensure the Docker PostgreSQL container is running (`docker compose --env-file backend/.env up -d` from project root), then run Pytest from `backend/` using the virtual environment:

```powershell
.\.venv\Scripts\pytest.exe -v
```

(Or `pytest -v` when the virtual environment is activated.)

## Database & Migrations

SQLAlchemy 2.x (`app/db/base.py`, `app/db/session.py`) and Alembic (`alembic.ini`, `alembic/env.py`) both load database settings from `app/core/config.py` (`backend/.env` / environment variables) and connect to PostgreSQL using the `psycopg` v3 driver.

Verify Alembic database connectivity, revision history, and schema sync against local Docker PostgreSQL:

```powershell
.\.venv\Scripts\alembic.exe current
.\.venv\Scripts\alembic.exe history
.\.venv\Scripts\alembic.exe check
.\.venv\Scripts\alembic.exe upgrade head
```

For Staging or Production Supabase migrations, supply the target environment variables (or `ENV_FILE`) and run `alembic upgrade head` against that environment's `DIRECT_DATABASE_URL` (never from local tests).

Once ERP models are added:

1. Import new SQLAlchemy models in `app/models/__init__.py` so `Base.metadata` discovers them.
2. Generate migrations:
   ```bash
   alembic revision --autogenerate -m "initial schema"
   ```
3. Apply migrations:
   ```bash
   alembic upgrade head
   ```
