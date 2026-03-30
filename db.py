"""PostgreSQL connection pool — tenant-isolated queries only."""
import contextlib
from typing import Any, Generator

import psycopg2
import psycopg2.pool
from psycopg2.extras import RealDictCursor

from config import settings

_pool: psycopg2.pool.ThreadedConnectionPool | None = None


def _make_dsn() -> dict:
    dsn = dict(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        connect_timeout=10,
        options="-c statement_timeout=30000",
    )
    if settings.db_password:
        dsn["password"] = settings.db_password
    return dsn


def init_pool() -> None:
    global _pool
    _pool = psycopg2.pool.ThreadedConnectionPool(2, 20, **_make_dsn())


def close_pool() -> None:
    if _pool:
        _pool.closeall()


@contextlib.contextmanager
def get_conn() -> Generator[psycopg2.extensions.connection, None, None]:
    assert _pool, "DB pool not initialised — call init_pool() at startup"
    conn = _pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


def fetch_all(sql: str, params: tuple | dict, tenant_id: str) -> list[dict]:
    """Run a SELECT with tenant_id injected as first param."""
    if isinstance(params, tuple):
        bound = (tenant_id, *params)
    else:
        params["tenant_id"] = tenant_id
        bound = params

    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, bound)
            return [dict(r) for r in cur.fetchall()]


def fetch_one(sql: str, params: tuple | dict, tenant_id: str) -> dict | None:
    rows = fetch_all(sql, params, tenant_id)
    return rows[0] if rows else None


def execute(sql: str, params: tuple, tenant_id: str | None = None) -> int:
    """Execute INSERT/UPDATE/DELETE. Returns rowcount."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount
