"""Shared pytest fixtures, including isolated native PostgreSQL cluster lifecycle (zero Docker)."""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from photon.engine01.persistence.db import apply_migrations

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "migrations"


def _find_pg_bin_dir() -> Path | None:
    """Locate native PostgreSQL binaries (Windows Program Files, Linux /usr/lib/postgresql, or PATH)."""
    candidates: list[Path] = []
    if os.environ.get("PG_BIN_DIR"):
        candidates.append(Path(os.environ["PG_BIN_DIR"]))
    for ver in ("18", "17", "16", "15"):
        candidates.append(Path(rf"C:\Program Files\PostgreSQL\{ver}\bin"))
        candidates.append(Path(f"/usr/lib/postgresql/{ver}/bin"))
    for path in candidates:
        if (path / "initdb.exe").exists() or (path / "initdb").exists():
            return path
    found = shutil.which("initdb")
    return Path(found).parent if found else None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class NativePostgresEnv:
    host: str
    port: int
    database: str
    migrator_dsn: str
    app_dsn: str
    pg_bin_dir: Path


@pytest.fixture(scope="session")
def native_postgres() -> Iterator[NativePostgresEnv]:
    """Start a disposable native PostgreSQL cluster (no Docker), apply migrations, tear down after tests."""
    # Support pre-configured external native PG (e.g. GitHub Actions runner service)
    if os.environ.get("PHOTON_PG_MIGRATOR_DSN") and os.environ.get("PHOTON_PG_APP_DSN"):
        migrator_dsn = os.environ["PHOTON_PG_MIGRATOR_DSN"]
        app_dsn = os.environ["PHOTON_PG_APP_DSN"]
        asyncio.run(apply_migrations(migrator_dsn, MIGRATIONS_DIR))
        pg_bin = _find_pg_bin_dir() or Path(".")
        yield NativePostgresEnv(
            host=os.environ.get("PHOTON_PG_HOST", "127.0.0.1"),
            port=int(os.environ.get("PHOTON_PG_PORT", "5432")),
            database=os.environ.get("PHOTON_PG_DB", "photon_test"),
            migrator_dsn=migrator_dsn,
            app_dsn=app_dsn,
            pg_bin_dir=pg_bin,
        )
        return

    pg_bin = _find_pg_bin_dir()
    if pg_bin is None:
        pytest.skip("Native PostgreSQL binaries (initdb/pg_ctl) not installed")
    assert pg_bin is not None

    ext = ".exe" if os.name == "nt" else ""
    initdb = str(pg_bin / f"initdb{ext}")
    pg_ctl = str(pg_bin / f"pg_ctl{ext}")
    createdb = str(pg_bin / f"createdb{ext}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="photon_pg_"))
    data_dir = tmp_dir / "data"
    log_file = tmp_dir / "postgres.log"
    port = _pick_free_port()
    db_name = "photon_bue_test"

    try:
        subprocess.run(
            [
                initdb,
                "-D",
                str(data_dir),
                "-U",
                "photon_migrator",
                "--auth=trust",
                "--encoding=UTF8",
                "--no-locale",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        pg_opts = f"-h 127.0.0.1 -p {port}"
        if os.name != "nt":
            pg_opts += f" -k {tmp_dir}"
        popen_kwargs: dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run(
            [pg_ctl, "-D", str(data_dir), "-l", str(log_file), "-o", pg_opts, "start", "-w"],
            check=True,
            timeout=30,
            **popen_kwargs,  # type: ignore[arg-type]
        )
        subprocess.run(
            [createdb, "-h", "127.0.0.1", "-p", str(port), "-U", "photon_migrator", db_name],
            check=True,
            capture_output=True,
            text=True,
        )
        migrator_dsn = f"postgresql://photon_migrator@127.0.0.1:{port}/{db_name}"
        app_dsn = f"postgresql://photon_app@127.0.0.1:{port}/{db_name}"
        asyncio.run(apply_migrations(migrator_dsn, MIGRATIONS_DIR))
        yield NativePostgresEnv(
            host="127.0.0.1",
            port=port,
            database=db_name,
            migrator_dsn=migrator_dsn,
            app_dsn=app_dsn,
            pg_bin_dir=pg_bin,
        )
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data_dir), "stop", "-m", "immediate"],
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmp_dir, ignore_errors=True)
