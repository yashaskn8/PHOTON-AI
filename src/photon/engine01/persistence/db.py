"""Native asyncpg connection pooling, tenant-scoped RLS transactions, and SQL migrations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg

from photon.engine01.contracts import sha256_text


async def _reset_connection(conn: asyncpg.Connection) -> None:
    """Clear tenant session variable before returning connection to pool."""
    await conn.execute("RESET photon.tenant_id")


class DatabasePool:
    """Bounded asyncpg pool enforcing transaction-local RLS tenant scoping."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        command_timeout: float = 30.0,
    ) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._command_timeout = command_timeout
        self._pool: asyncpg.Pool | None = None

    async def open(self) -> None:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(
                dsn=self._dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                command_timeout=self._command_timeout,
                reset=_reset_connection,
            )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def __aenter__(self) -> DatabasePool:
        await self.open()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    @asynccontextmanager
    async def tenant_transaction(
        self,
        tenant_id: str,
        *,
        isolation: str | None = None,
        readonly: bool = False,
    ) -> AsyncIterator[Any]:
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id must be non-empty")
        if self._pool is None:
            raise RuntimeError("DatabasePool is not open")
        async with self._pool.acquire() as conn, conn.transaction(
            isolation=isolation, readonly=readonly
        ):
            await conn.execute("SELECT set_config('photon.tenant_id', $1, true)", tenant_id)
            yield conn


async def apply_migrations(migrator_dsn: str, migrations_dir: Path) -> list[str]:
    """Apply versioned SQL migrations idempotently and verify immutable checksums."""
    sql_files = sorted(migrations_dir.glob("*.sql"))
    if not sql_files:
        raise FileNotFoundError(f"no SQL migrations found in {migrations_dir}")

    applied: list[str] = []
    conn = await asyncpg.connect(migrator_dsn)
    try:
        for path in sql_files:
            version = path.name
            sql_text = path.read_text(encoding="utf-8")
            checksum = sha256_text(sql_text)

            table_exists = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'audit' AND table_name = 'schema_migrations'
                )
                """
            )
            if table_exists:
                existing = await conn.fetchval(
                    "SELECT sha256 FROM audit.schema_migrations WHERE version = $1",
                    version,
                )
                if existing is not None:
                    if existing != checksum:
                        raise RuntimeError(
                            f"migration checksum drift for {version}: {existing} != {checksum}"
                        )
                    continue

            async with conn.transaction():
                await conn.execute(sql_text)
                await conn.execute(
                    """
                    INSERT INTO audit.schema_migrations (version, sha256)
                    VALUES ($1, $2)
                    ON CONFLICT (version) DO NOTHING
                    """,
                    version,
                    checksum,
                )
            applied.append(version)
    finally:
        await conn.close()
    return applied
