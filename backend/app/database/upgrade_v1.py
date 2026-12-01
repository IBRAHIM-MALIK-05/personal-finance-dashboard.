"""Upgrade a schema-1 database (text ids such as 'ayesha', 'u_3f9a…') to schema 2, keeping every row.

What changes:

* profile ids become numbers.  The demo personas get the fixed ids the demo data uses
  (ayesha 1, bilal 2, sana 3, coach_sara 4); real accounts are numbered from 5 in sign-up order.
  Every column that pointed at a profile is rewritten, including the transaction snapshots
  stored in ``import_journal.before_json`` (used by "restore an undone import").
* categories become a lookup table with numeric ids (see ``engine/categories.py``).
* all other ids (workspaces, transactions, bills ...) keep their numbers, so nothing else moves.
* links that point at a row that no longer exists are cleared (optional links) or the row is
  left out (required links: only audit entries of accounts that were permanently deleted).
  The returned report says how many.

How it stays safe: the old tables are first renamed to ``v1_<name>``, the new tables are created
and filled in one transaction, row counts are checked, and only then are the ``v1_`` tables
dropped.  If anything fails, the new tables are dropped and the old ones renamed back with all
their data (their CHECK constraints on MySQL / extra indexes on SQLite, removed to free the names
for the new tables, are not recreated; the app enforces the same rules).
Only this app's own tables are touched.
"""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import MetaData, String, inspect, insert, select, text, update

from ..engine.categories import CATEGORIES
from .connection import Database
from .tables import SCHEMA_VERSION, metadata

BACKUP = "v1_"
DEMO_IDS = {"ayesha": 1, "bilal": 2, "sana": 3, "coach_sara": 4}

#: Columns that hold a profile id, per table.
PROFILE_REFS = {
    "deleted_accounts": ["profile_id"], "memberships": ["profile_id"],
    "sharing_grants": ["coach_id", "granted_by"], "preferences": ["profile_id"],
    "import_batches": ["profile_id"], "transactions": ["created_by"], "scenarios": ["created_by"],
    "import_drafts": ["profile_id"], "coach_notes": ["coach_id"], "audit_log": ["profile_id"],
}
JSON_COLUMNS = {"raw_row", "source_mapping", "summary_json", "adjustments_json", "settings_json", "before_json"}
PREF_CHOICES = {"lens": ("summary", "standard", "detailed"), "theme": ("system", "light", "dark", "contrast"),
                "reduced_motion": ("system", "on", "off"), "horizon": (30, 60, 90)}


class UpgradeFailed(RuntimeError):
    """The upgrade was rolled back; the database is as it was before."""


def needs_upgrade(db: Database) -> bool:
    """True for a schema-1 database: profiles.id is text."""
    insp = inspect(db.engine)
    if "profiles" not in insp.get_table_names():
        return False
    id_col = next((c for c in insp.get_columns("profiles") if c["name"] == "id"), None)
    return id_col is not None and isinstance(id_col["type"], String)


# ----------------------------------------------------------------- DDL steps --

def _app_tables(insp, prefix: str = "") -> list[str]:
    have = set(insp.get_table_names())
    return [prefix + t.name for t in metadata.sorted_tables if prefix + t.name in have]


def _set_fk_checks(conn, db: Database, on: bool) -> None:
    if db.is_mysql:
        conn.exec_driver_sql(f"SET FOREIGN_KEY_CHECKS = {int(on)}")


def _move_old_tables_aside(db: Database) -> list[str]:
    """Rename the old tables to v1_*, freeing every name the new schema needs."""
    insp = inspect(db.engine)
    names = _app_tables(insp)
    with db.engine.begin() as conn:
        if db.is_mysql:
            if "deleted_accounts" in insp.get_view_names():  # very old versions had a view here
                conn.exec_driver_sql("DROP VIEW deleted_accounts")
            # CHECK constraint names are unique per schema in MySQL; the new tables reuse them.
            for table, check in conn.exec_driver_sql(
                    "SELECT TABLE_NAME, CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND CONSTRAINT_TYPE = 'CHECK'").all():
                if table in names:
                    conn.exec_driver_sql(f"ALTER TABLE `{table}` DROP CHECK `{check}`")
            conn.exec_driver_sql("RENAME TABLE " + ", ".join(f"`{n}` TO `{BACKUP}{n}`" for n in names))
        else:
            # SQLite index names are global; drop the old explicit ones (data is untouched).
            for name in names:
                for index in insp.get_indexes(name):
                    conn.exec_driver_sql(f'DROP INDEX IF EXISTS "{index["name"]}"')
            for name in names:
                conn.exec_driver_sql(f'ALTER TABLE "{name}" RENAME TO "{BACKUP}{name}"')
    return names


def _drop_tables(db: Database, names: list[str]) -> None:
    """Drop the given tables, children first."""
    with db.engine.begin() as conn:
        _set_fk_checks(conn, db, False)
        try:
            for name in names:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {_quote(db, name)}")
        finally:
            _set_fk_checks(conn, db, True)


def _quote(db: Database, name: str) -> str:
    return f"`{name}`" if db.is_mysql else f'"{name}"'


def _put_old_tables_back(db: Database, names: list[str]) -> None:
    db.engine.dispose()  # fresh connections: none may hold the half-built schema open
    _drop_tables(db, [t.name for t in reversed(metadata.sorted_tables)])
    db.engine.dispose()
    with db.engine.begin() as conn:
        for name in names:
            conn.exec_driver_sql(f"ALTER TABLE {_quote(db, BACKUP + name)} RENAME TO {_quote(db, name)}")


# ------------------------------------------------------------- data mapping --

def _json(value, nullable: bool, fix=None):
    """Valid JSON text for a JSON column.  Text that isn't JSON is kept as a JSON string."""
    if value is None or value == "":
        return None if nullable else "{}"
    try:
        doc = json.loads(value)
    except (TypeError, ValueError):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(fix(doc) if fix else doc, ensure_ascii=False, default=str)


def _profile_ids(rows: list[dict]) -> dict[str, int]:
    """Old text id -> new number.  Demo personas keep their fixed numbers."""
    mapping = {r["id"]: DEMO_IDS[r["id"]] for r in rows if r["id"] in DEMO_IDS}
    others = sorted((r for r in rows if r["id"] not in DEMO_IDS),
                    key=lambda r: (not r.get("is_demo"), r.get("created_at") or datetime.min, r["id"]))
    next_id = max(DEMO_IDS.values()) + 1
    for r in others:
        mapping[r["id"]] = next_id
        next_id += 1
    return mapping


class _Converter:
    def __init__(self, old: dict[str, list[dict]]):
        self.old = old
        self.pmap = _profile_ids(old.get("profiles", []))
        self.ids: dict[str, set] = {}       # ids already written per table (for link checks)
        self.deferred: list[tuple] = []     # self-references set after all rows exist
        self.cleared: dict[str, int] = {}   # "transactions.refund_of" -> how many links were cleared
        self.skipped: dict[str, int] = {}   # table -> rows left out

    def _count(self, bucket: dict, key: str) -> None:
        bucket[key] = bucket.get(key, 0) + 1

    def rows_for(self, table) -> list[dict]:
        name = table.name
        if name == "categories":
            return [{"id": c.number, "code": c.id, "name": c.name, "grp": c.group} for c in CATEGORIES.values()]
        if name == "deleted_accounts" and not self.old.get(name):
            # Older versions only marked deleted accounts in profiles: list them here.
            self.old[name] = [{"profile_id": p["id"], "workspace_id": None, "name": p["display_name"],
                               "email": p.get("deleted_email"), "deleted_at": p["deleted_at"]}
                              for p in self.old.get("profiles", []) if p.get("deleted_at")]
        if name == "meta":
            rows = [{"key": r["key"], "value": str(r["value"])[:255]}
                    for r in self.old.get(name, []) if r["key"] != "schema_version"]
            return rows + [{"key": "schema_version", "value": SCHEMA_VERSION}]

        out, seen_budgets = [], set()
        for old in sorted(self.old.get(name, []), key=lambda r: r.get("id") or 0):
            row = self._convert(table, dict(old))
            if row is None:
                self._count(self.skipped, name)
                continue
            if name == "budgets":  # a budget per category per workspace
                key = (row["workspace_id"], row["category_id"])
                if key in seen_budgets:
                    self._count(self.skipped, name)
                    continue
                seen_budgets.add(key)
            out.append(row)
        return out

    def _convert(self, table, row: dict) -> dict | None:
        name = table.name
        if name == "profiles":
            row["id"] = self.pmap[row["id"]]
            if row.get("role") not in ("owner", "manager", "coach"):
                row["role"] = "owner"
            row["is_deleted"] = bool(row.get("is_deleted") or row.get("deleted_at"))
            row["blurb"] = row.get("blurb") or ""
        for col in PROFILE_REFS.get(name, []):
            if col in row:
                row[col] = self.pmap.get(row[col])  # unknown (e.g. 'seed', or purged) -> None
        if name == "preferences":
            for col, choices in PREF_CHOICES.items():
                if row.get(col) not in choices:
                    row.pop(col, None)  # back to the column default
            row.setdefault("lens", "standard")
        if name == "recurring_bills" and row.get("tolerance_pct") is not None:
            row["tolerance_pct"] = max(0, min(100, int(row["tolerance_pct"])))
        if name == "import_journal":
            row["table_name"] = "transactions"

        for column in table.columns:
            col = column.name
            if col.endswith("category_id") and col in row and row[col] not in CATEGORIES:
                row[col] = "uncategorised"
            if col in JSON_COLUMNS and col in row:
                fix = self._fix_snapshot if col == "before_json" else None
                row[col] = _json(row[col], column.nullable, fix)
            for fk in column.foreign_keys:
                target = fk.column.table.name
                if target == "categories" or row.get(col) is None:
                    continue
                if target == name:  # e.g. transactions.refund_of: linked after all rows exist
                    self.deferred.append((table, row["id"], col, row[col]))
                    row[col] = None
                elif row[col] not in self.ids.get(target, set()):
                    if not column.nullable:
                        return None
                    self._count(self.cleared, f"{name}.{col}")
                    row[col] = None
            if row.get(col) is None and not column.nullable:
                if column.server_default is not None or column.autoincrement is True:
                    row.pop(col, None)  # let the database fill it in
                elif col.endswith("_id") or col in ("coach_id", "profile_id"):
                    return None
        if name == "transactions" and row.get("recurring_id") is None:
            row["occurrence_date"] = None  # only meaningful for a bill payment
        keep = {c.name for c in table.columns}
        return {k: v for k, v in row.items() if k in keep}

    def _fix_snapshot(self, doc):
        """A transaction saved as JSON when an import was undone: rewrite its profile id."""
        if isinstance(doc, dict) and "created_by" in doc:
            doc["created_by"] = self.pmap.get(doc["created_by"])
        return doc

    def remember(self, table, rows: list[dict]) -> None:
        pk = list(table.primary_key.columns)
        if len(pk) == 1:
            self.ids[table.name] = {r[pk[0].name] for r in rows if pk[0].name in r}


# --------------------------------------------------------------------- run --

def upgrade_v1_to_v2(db: Database) -> list[str]:
    """Convert the database in place.  Returns a short report (one line per change)."""
    names = _move_old_tables_aside(db)
    try:
        old_meta = MetaData()
        old_meta.reflect(db.engine, only=[BACKUP + n for n in names])
        with db.engine.connect() as conn:
            old = {n: [dict(r._mapping) for r in conn.execute(select(old_meta.tables[BACKUP + n]))] for n in names}

        metadata.create_all(db.engine)
        conv = _Converter(old)
        written: dict[str, int] = {}
        with db.engine.begin() as conn:
            for table in metadata.sorted_tables:
                rows = conv.rows_for(table)
                if rows:
                    for row in rows:  # one at a time: rows may leave out different defaulted columns
                        conn.execute(insert(table).values(**row))
                conv.remember(table, rows)
                written[table.name] = len(rows)
            for table, row_id, col, target in conv.deferred:
                if row_id in conv.ids[table.name] and target in conv.ids[table.name]:
                    conn.execute(update(table).where(table.c.id == row_id).values({col: target}))
                else:
                    conv.cleared[f"{table.name}.{col}"] = conv.cleared.get(f"{table.name}.{col}", 0) + 1
            for table in metadata.sorted_tables:  # the database agrees with what was written
                found = conn.execute(text(f"SELECT COUNT(*) FROM {_quote(db, table.name)}")).scalar()
                if found != written[table.name]:
                    raise UpgradeFailed(f"{table.name}: wrote {written[table.name]} rows, found {found}")
    except Exception as exc:
        _put_old_tables_back(db, names)
        raise UpgradeFailed(f"Upgrade to schema {SCHEMA_VERSION} failed and was undone; "
                            f"the old tables and data are back in place. {type(exc).__name__}: {exc}") from exc

    _drop_tables(db, [BACKUP + t.name for t in reversed(metadata.sorted_tables) if t.name in names])

    real = sum(1 for k in conv.pmap if k not in DEMO_IDS)
    report = [f"upgraded to schema {SCHEMA_VERSION}: {len(conv.pmap)} profiles now have numeric ids "
              f"({real} real account(s)), {written.get('transactions', 0)} transactions kept"]
    report += [f"cleared {n} link(s) in {k} to rows that no longer exist" for k, n in sorted(conv.cleared.items())]
    report += [f"left out {n} row(s) of {k} that pointed at deleted records" for k, n in sorted(conv.skipped.items())]
    return report
