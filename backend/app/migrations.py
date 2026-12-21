from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from .db import Base
from .models import new_id, utcnow

log = logging.getLogger("studio.migrations")
LATEST = 2
OWNED_TABLES = ["generations", "media", "uploads", "prompts", "experiments"]   # parents before children
NEW_TABLES = ["users", "user_credentials", "sessions", "user_settings", "notifications"]


class MigrationError(RuntimeError):
    pass


def _sqlite_path(engine: Engine) -> Path | None:
    if engine.dialect.name != "sqlite":
        return None
    db = engine.url.database
    return Path(db) if db and db != ":memory:" else None


def backup_sqlite(engine: Engine, label: str) -> Path | None:
    path = _sqlite_path(engine)
    if not path or not path.exists():
        return None
    dest = path.with_name(f"{path.name}.{label}-{datetime.now().strftime('%Y%m%d%H%M%S')}.bak")
    src = sqlite3.connect(str(path))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


def current_version(engine: Engine) -> int:
    insp = inspect(engine)
    names = set(insp.get_table_names())
    if "schema_migrations" in names:
        with engine.connect() as con:
            return int(con.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar() or 0)
    if "generations" in names:
        return 2 if "users" in names else 1        # pre-versioning databases
    return 0


def _stamp(con, version: int, note: str) -> None:
    con.execute(text("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, note TEXT)"))
    con.execute(text("INSERT OR REPLACE INTO schema_migrations (version, applied_at, note) VALUES (:v, :t, :n)"),
                {"v": version, "t": utcnow().isoformat(), "n": note})


def migrate(engine: Engine) -> list[str]:
    """Bring the database to the latest schema. Returns human readable notes about what was done."""
    notes: list[str] = []
    version = current_version(engine)
    if version == 0:
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            _stamp(con, LATEST, "fresh database")
        return ["created a new database"]
    if version == 1:
        notes += _v1_to_v2(engine)
        version = 2
    if version >= 2:
        Base.metadata.create_all(engine)            # adds tables introduced later; never alters existing ones
        with engine.begin() as con:
            if "schema_migrations" not in set(inspect(engine).get_table_names()):
                _stamp(con, LATEST, "stamped")
    return notes


def _columns(con, table: str) -> list[str]:
    return [r[1] for r in con.execute(text(f'PRAGMA table_info("{table}")')).fetchall()]


def _v1_to_v2(engine: Engine) -> list[str]:
    if engine.dialect.name != "sqlite":
        raise MigrationError("Upgrading an existing single-user database in place is only supported for SQLite. "
                             "Start with an empty database, or migrate the data manually.")
    backup = backup_sqlite(engine, "pre-multiuser")
    notes = [f"backup written to {backup}" if backup else "no backup (in-memory database)"]
    owner_id = new_id()
    con = engine.connect().execution_options(isolation_level="AUTOCOMMIT")   # explicit BEGIN/COMMIT below
    try:
        con.exec_driver_sql("PRAGMA foreign_keys=OFF")
        con.exec_driver_sql("PRAGMA legacy_alter_table=ON")
        con.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            for name in NEW_TABLES:
                Base.metadata.tables[name].create(con, checkfirst=True)
            con.execute(text("INSERT INTO users (id, provider, display_name, created_at) VALUES (:i, 'legacy', 'Local owner', :t)"),
                        {"i": owner_id, "t": utcnow()})
            existing = {r[0] for r in con.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
            todo = [t for t in OWNED_TABLES if t in existing]
            for t in todo:
                con.exec_driver_sql(f'ALTER TABLE "{t}" RENAME TO "{t}__legacy"')
                for (idx,) in con.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=:t AND sql IS NOT NULL"), {"t": f"{t}__legacy"}).fetchall():
                    con.exec_driver_sql(f'DROP INDEX IF EXISTS "{idx}"')
            for t in todo:
                Base.metadata.tables[t].create(con, checkfirst=False)
            counts: dict[str, int] = {}
            for t in todo:
                legacy_cols = set(_columns(con, f"{t}__legacy"))
                new_cols = [c for c in _columns(con, t) if c in legacy_cols]
                cols = ", ".join(f'"{c}"' for c in new_cols)
                con.execute(text(f'INSERT INTO "{t}" ({cols}, "user_id") SELECT {cols}, :uid FROM "{t}__legacy"'), {"uid": owner_id})
                counts[t] = con.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar() or 0
                old = con.execute(text(f'SELECT COUNT(*) FROM "{t}__legacy"')).scalar() or 0
                if counts[t] != old:
                    raise MigrationError(f"row count mismatch while copying {t}: {old} -> {counts[t]}")
            if "app_settings" in existing:        # global settings become the legacy owner's settings
                con.execute(text("INSERT INTO user_settings (user_id, key, value) SELECT :uid, key, value FROM app_settings"), {"uid": owner_id})
            for t in reversed(todo):
                con.exec_driver_sql(f'DROP TABLE "{t}__legacy"')
            bad = con.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if bad:
                raise MigrationError(f"foreign key check failed after migration ({len(bad)} violations)")
            _stamp(con, 2, "multi-user: ownership columns, legacy owner")
            con.exec_driver_sql("COMMIT")
        except BaseException as exc:
            con.exec_driver_sql("ROLLBACK")
            raise MigrationError(f"Database migration failed and was rolled back; your data is unchanged. "
                                 f"{'Backup: ' + str(backup) + '. ' if backup else ''}Cause: {type(exc).__name__}: {exc}") from exc
        notes.append("assigned existing records to the legacy owner: " + ", ".join(f"{t}={n}" for t, n in counts.items()))
    finally:
        try:
            con.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
            con.exec_driver_sql("PRAGMA foreign_keys=ON")
        finally:
            con.close()
    return notes
