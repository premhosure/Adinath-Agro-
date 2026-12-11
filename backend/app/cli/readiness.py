"""Administrator CLI to verify Staging and Production deployment readiness without leaking secrets.

Usage examples:
  python -m app.cli.readiness
  python -m app.cli.readiness --with-db
  ENV_FILE=.env.production python -m app.cli.readiness --with-db --strict
"""

import argparse
import json
import sys

from app.core.config import Settings, get_settings
from app.core.readiness import evaluate_deployment_readiness
from app.db.session import SessionLocal, create_db_engine
from sqlalchemy.orm import Session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli.readiness", description="Adinath Agro ERP Deployment Readiness Check")
    parser.add_argument("--env-file", default=None, help="Optional .env file path to validate")
    parser.add_argument("--with-db", action="store_true", help="Also verify PostgreSQL connectivity, Alembic head, and Shop/GST state")
    parser.add_argument("--strict", action="store_true", help="Return exit code 1 if any blockers exist (and require email/sms if production)")
    args = parser.parse_args(argv)

    settings = Settings(_env_file=args.env_file) if args.env_file else get_settings()

    if args.with_db:
        if args.env_file:
            engine = create_db_engine(settings)
            try:
                with Session(bind=engine) as db:
                    report = evaluate_deployment_readiness(settings, db=db)
            finally:
                engine.dispose()
        else:
            with SessionLocal() as db:
                report = evaluate_deployment_readiness(settings, db=db)
    else:
        report = evaluate_deployment_readiness(settings, db=None)

    print(json.dumps(report.to_dict(), indent=2, default=str))
    if args.strict and not report.ready_for_deployment:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
