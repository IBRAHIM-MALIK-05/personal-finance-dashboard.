"""Keep an existing database up to date when the app starts.

1. ``upgrade_v1``        converts a schema-1 database (text ids such as 'ayesha') to schema 2,
   keeping all data; ``check_version`` then refuses any schema it can't convert.
2. ``upgrade_schema``    adds missing tables and optional columns, never touching existing data.
   A new column must be optional (NULL) or have a server default; anything else needs a
   new ``SCHEMA_VERSION`` and is reported instead of guessed.
3. ``install_admin_sql`` (MySQL only) creates the views and stored procedures in
   ``account_admin.sql`` (next to this file) that administrators use in MySQL Workbench.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import insert, inspect, select, text

from ..config import SQL_DIR
from .connection import Database
from ..engine.categories import SYSTEM_RULES
from .tables import SCHEMA_VERSION, meta, metadata, rules, workspaces
from .upgrade_v1 import needs_upgrade, upgrade_v1_to_v2

ADMIN_SQL = SQL_DIR / "account_admin.sql"


class OutdatedSchema(RuntimeError):
    """The database was created by an incompatible older version of the app."""


def stored_version(db: Database) -> str | None:
    with db.engine.connect() as c:
        return c.execute(select(meta.c.value).where(meta.c.key == "schema_version")).scalar()


def check_version(db: Database) -> None:
    found = stored_version(db)
    if found != SCHEMA_VERSION:
        raise OutdatedSchema(
            f"The database was made by a different version of the app (schema {found}, "
            f"this version needs {SCHEMA_VERSION}). Rebuild it with `python run.py --reset` "
            "(only this app's tables are rebuilt; real accounts in it would be lost)."
        )


def _column_ddl(db: Database, column) -> str:
    ddl = f"{column.name} {column.type.compile(dialect=db.engine.dialect)}"
    if column.server_default is not None:
        default = column.server_default.arg
        ddl += f" DEFAULT {getattr(default, 'text', None) or repr(str(default))}"
    return ddl + (" NULL" if column.nullable else " NOT NULL")


def upgrade_schema(db: Database) -> list[str]:
    """Add what newer versions of ``tables.py`` define.
    Returns e.g. ``["table coach_notes", "profiles.deleted_email"]``."""
    before = set(inspect(db.engine).get_table_names())
    metadata.create_all(db.engine)  # creates missing tables only
    existing = inspect(db.engine)
    added: list[str] = [f"table {t.name}" for t in metadata.sorted_tables if t.name not in before]
    with db.engine.begin() as conn:
        for table in metadata.sorted_tables:
            have = {c["name"] for c in existing.get_columns(table.name)}
            for column in table.columns:
                if column.name in have:
                    continue
                if not column.nullable and column.server_default is None:
                    raise RuntimeError(f"{table.name}.{column.name} is new, required and has no default; "
                                       "rebuild with `python run.py --reset` or migrate by hand.")
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {_column_ddl(db, column)}"))
                added.append(f"{table.name}.{column.name}")
    return added


def split_sql_script(script: str) -> list[str]:
    """Split a MySQL script into statements, honouring ``DELIMITER`` lines the way
    MySQL Workbench does (needed for stored procedures, whose bodies contain ``;``)."""
    statements, current, delimiter = [], [], ";"
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("DELIMITER "):
            delimiter = stripped.split(None, 1)[1]
            continue
        if not current and (not stripped or stripped.startswith("--")):
            continue  # comments between statements
        current.append(line)
        if stripped.endswith(delimiter):
            statement = "\n".join(current).rstrip()[: -len(delimiter)].strip()
            if statement:
                statements.append(statement)
            current = []
    if "".join(current).strip():
        statements.append("\n".join(current).strip())
    return statements


def install_admin_sql(db: Database) -> int:
    """Create or replace the admin views and procedures (MySQL only).  Returns how many statements ran."""
    if not db.is_mysql:
        return 0
    statements = split_sql_script(ADMIN_SQL.read_text(encoding="utf-8"))
    with db.engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)
    return len(statements)


def sync_system_rules(db: Database) -> int:
    """Give every budget the built-in rules added since it was created (new merchants such as
    Zong or Foodpanda).  Only *missing* system rules are added: nothing is changed or removed,
    user rules always win anyway, and already-categorised transactions are left as they are.
    Returns how many rules were added."""
    with db.engine.begin() as conn:
        have = {(r.workspace_id, r.pattern) for r in conn.execute(
            select(rules.c.workspace_id, rules.c.pattern).where(rules.c.source == "system"))}
        ts = datetime.now().replace(microsecond=0)
        missing = [{"workspace_id": ws, "pattern": p, "category_id": c, "priority": 0, "source": "system",
                    "created_at": ts}
                   for ws in conn.execute(select(workspaces.c.id)).scalars()
                   for p, c in SYSTEM_RULES if (ws, p) not in have]
        if missing:
            conn.execute(insert(rules), missing)
    return len(missing)


def migrate(db: Database) -> list[str]:
    """Everything an existing database needs at start-up.  Returns what changed."""
    changes = upgrade_v1_to_v2(db) if needs_upgrade(db) else []
    check_version(db)
    changes += [f"added {c}" for c in upgrade_schema(db)]
    added = sync_system_rules(db)
    if added:
        changes.append(f"added {added} new built-in categorisation rule(s) to existing budgets")
    try:
        install_admin_sql(db)
    except Exception as exc:  # the app works without the admin tools; say why they're missing
        changes.append(f"admin views/procedures not installed ({type(exc).__name__}: {exc})")
    return changes
