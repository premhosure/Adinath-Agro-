"""Administrator CLI for PostgreSQL database backup, verification, retention cleanup, and controlled recovery.

Usage examples:
  python -m app.cli.backup create --type PRE_MIGRATION --notes "Before Alembic upgrade"
  python -m app.cli.backup run-scheduled
  python -m app.cli.backup verify --id <backup-uuid>
  python -m app.cli.backup restore-verify --id <backup-uuid>
  python -m app.cli.backup restore-target --id <backup-uuid> --target-db adinath_agro_erp_restore_test --yes
  python -m app.cli.backup cleanup
  python -m app.cli.backup list
"""

import argparse
import json
import sys
import uuid

from app.db.session import SessionLocal
from app.services.backup import (
    apply_backup_retention,
    get_backup_overview,
    restore_backup_to_target_db,
    run_database_backup,
    run_scheduled_backup_if_due,
    verify_backup_integrity,
    verify_backup_restore_sandbox,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli.backup", description="Adinath Agro ERP Backup & Recovery CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create a full PostgreSQL custom-format backup")
    p_create.add_argument("--type", default="MANUAL", choices=["MANUAL", "PRE_MIGRATION", "DAILY", "WEEKLY", "MONTHLY"])
    p_create.add_argument("--notes", default=None)

    p_sched = sub.add_parser("run-scheduled", help="Execute scheduled daily/weekly/monthly backup and retention cleanup")
    p_sched.add_argument("--force", action="store_true")

    p_verify = sub.add_parser("verify", help="Verify backup checksum, encryption HMAC, and pg_restore archive TOC")
    p_verify.add_argument("--id", required=True, help="Backup UUID")

    p_rverify = sub.add_parser("restore-verify", help="Test restoration into an ephemeral DB and verify invariants")
    p_rverify.add_argument("--id", required=True, help="Backup UUID")

    p_restore = sub.add_parser("restore-target", help="Restore backup into a named target PostgreSQL database")
    p_restore.add_argument("--id", required=True, help="Backup UUID")
    p_restore.add_argument("--target-db", required=True, help="Target database name (recommended: separate DB first)")
    p_restore.add_argument("--no-recreate", action="store_true", help="Do not drop/recreate target DB before restore")
    p_restore.add_argument("--yes", action="store_true", help="Confirm target database creation/restoration")
    p_restore.add_argument("--allow-overwrite-active", action="store_true")
    p_restore.add_argument("--confirm-database", default=None)

    sub.add_parser("cleanup", help="Enforce retention policy cleanup")
    sub.add_parser("list", help="List latest backup overview and history")

    args = parser.parse_args(argv)

    with SessionLocal() as db:
        if args.command == "create":
            res = run_database_backup(db, backup_type=args.type, notes=args.notes)
            print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "run-scheduled":
            res = run_scheduled_backup_if_due(db, force=args.force)
            if res is None:
                print(json.dumps({"status": "skipped", "reason": "Scheduled tier backup already exists for today."}))
            else:
                print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "verify":
            res = verify_backup_integrity(db, backup_id=uuid.UUID(args.id))
            print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "restore-verify":
            from sqlalchemy import select
            from app.models.auth.user import User

            actor = db.scalar(select(User).order_by(User.created_at.asc()).limit(1))
            if actor is None:
                print("Error: at least one user must exist to record restore verification audit.", file=sys.stderr)
                return 2
            res = verify_backup_restore_sandbox(
                db,
                backup_id=uuid.UUID(args.id),
                confirm_sandbox_restore=True,
                current_user=actor,
            )
            print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "restore-target":
            if not args.yes:
                print(
                    f"Refusing destructive restore onto '{args.target_db}' without explicit --yes confirmation.",
                    file=sys.stderr,
                )
                return 2
            res = restore_backup_to_target_db(
                db,
                backup_id=uuid.UUID(args.id),
                target_database=args.target_db,
                recreate_target=not args.no_recreate,
                allow_overwrite_active=args.allow_overwrite_active,
                confirm_database=args.confirm_database,
            )
            print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "cleanup":
            res = apply_backup_retention(db)
            print(json.dumps(res.model_dump(mode="json"), indent=2))
            return 0

        if args.command == "list":
            ov = get_backup_overview(db)
            print(json.dumps(ov.model_dump(mode="json"), indent=2))
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
