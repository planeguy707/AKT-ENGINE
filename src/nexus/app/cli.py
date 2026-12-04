import argparse
import sys

from nexus import __version__
from nexus.core.config import load_config
from nexus.core.errors import NexusError
from nexus.storage.database import Database


def _config_check() -> int:
    config = load_config()
    print(f"config OK  fingerprint={config.fingerprint()[:16]}")
    print(f"  execution_mode = {config.execution_mode}")
    print(f"  data_dir       = {config.data_dir}")
    print(f"  api            = {config.api.host}:{config.api.port}")
    print(f"  x.mode         = {config.intelligence.x.mode}")
    return 0


def _db_upgrade() -> int:
    db = Database.sqlite(load_config().db_path)
    try:
        db.migrate()
    finally:
        db.close()
    print("database is at the latest migration")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexus", description="NEXUS paper-trading research")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version", help="print version")
    sub.add_parser("config", help="configuration").add_subparsers(
        dest="action", required=True
    ).add_parser("check", help="validate configuration")
    sub.add_parser("db", help="database").add_subparsers(dest="action", required=True).add_parser(
        "upgrade", help="apply migrations"
    )
    sub.add_parser("backend", help="run the backend (same as nexus-backend)")
    args = parser.parse_args(argv)

    try:
        if args.command == "version":
            print(__version__)
            return 0
        if args.command == "config":
            return _config_check()
        if args.command == "db":
            return _db_upgrade()
        from nexus.app.backend_main import main as backend_main

        return backend_main()
    except NexusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
