"""Command-line interface for Photon AI Engine 01 (`photon-bue`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from photon.engine01.config import EngineConfig
from photon.engine01.contracts import BusinessInput
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.intelligence.models import PureJsonLinearClassifier
from photon.engine01.persistence.db import DatabasePool, apply_migrations
from photon.engine01.security.prohibited import assert_no_prohibited_imports


def _load_business_input(path: Path) -> BusinessInput:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return BusinessInput(
        tenant_id=str(data["tenant_id"]),
        run_id=str(data["run_id"]),
        business_name=str(data["business_name"]),
        official_website=data.get("official_website"),
        description=data.get("description"),
        objectives=tuple(data.get("objectives", ())),
        authorized_domains=tuple(data.get("authorized_domains", ())),
        github_repos=tuple(data.get("github_repos", ())),
        authorized_documents=tuple(data.get("authorized_documents", ())),
        product_info=tuple(data.get("product_info", ())),
        customer_info=tuple(data.get("customer_info", ())),
        operational_info=tuple(data.get("operational_info", ())),
    )


async def _cmd_analyze(args: argparse.Namespace) -> int:
    biz = _load_business_input(Path(args.input))
    config = EngineConfig(
        offline_only=not args.live,
        allow_live_acquisition=args.live,
    )
    if args.dsn:
        async with DatabasePool(args.dsn) as pool:
            engine = BusinessUnderstandingEngine(config, db_pool=pool)
            result = await engine.analyze(biz)
    else:
        engine = BusinessUnderstandingEngine(config)
        result = await engine.analyze(biz)

    rendered = json.dumps(result.profile, indent=2, ensure_ascii=False, sort_keys=True)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    else:
        sys.stdout.write(rendered + "\n")
    return 0


async def _cmd_migrate(args: argparse.Namespace) -> int:
    migrations_dir = Path(args.migrations_dir)
    applied = await apply_migrations(args.dsn, migrations_dir)
    sys.stdout.write(json.dumps({"applied_migrations": applied}, indent=2) + "\n")
    return 0


def _cmd_verify_compliance(args: argparse.Namespace) -> int:
    assert_no_prohibited_imports()
    config = EngineConfig()
    models_dir = config.resources_dir / "models"
    verified = {}
    for model_file in sorted(models_dir.glob("*.json")):
        clf = PureJsonLinearClassifier.load(model_file)
        verified[clf.model_name] = {
            "version": clf.model_version,
            "sha256": clf.artifact_sha256,
            "classes": len(clf.classes),
            "vocab_size": len(clf.vocabulary),
        }
    sys.stdout.write(
        json.dumps(
            {
                "prohibited_runtime_modules": [],
                "verified_json_models": verified,
                "status": "compliant",
            },
            indent=2,
        )
        + "\n"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="photon-bue",
        description="Photon AI — Engine 01: Business Understanding Engine CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="Analyze an authorized business input JSON")
    p_analyze.add_argument("--input", required=True, help="Path to business input JSON file")
    p_analyze.add_argument("--output", help="Optional output path for versioned business profile JSON")
    p_analyze.add_argument("--dsn", help="Optional PostgreSQL app-role DSN for durable persistence")
    p_analyze.add_argument(
        "--live",
        action="store_true",
        help="Enable restricted live HTTP acquisition (disabled by default; offline-first)",
    )

    p_mig = sub.add_parser("migrate", help="Apply versioned PostgreSQL SQL migrations")
    p_mig.add_argument("--dsn", required=True, help="PostgreSQL migrator-role DSN")
    p_mig.add_argument(
        "--migrations-dir",
        default=str(Path(__file__).resolve().parents[3] / "migrations"),
        help="Directory containing versioned .sql migrations",
    )

    sub.add_parser("verify-compliance", help="Verify zero prohibited imports and model checksums")

    args = parser.parse_args(argv)
    if args.command == "analyze":
        return asyncio.run(_cmd_analyze(args))
    if args.command == "migrate":
        return asyncio.run(_cmd_migrate(args))
    if args.command == "verify-compliance":
        return _cmd_verify_compliance(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
