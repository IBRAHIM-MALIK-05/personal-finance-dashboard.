"""Database schema: every table, defined once with SQLAlchemy Core.

The app creates these tables itself; MySQL Workbench shows them under the app's schema.

Type rules (MySQL in brackets; the tests run the same schema on SQLite):

* Every id is a whole number that the database hands out: ``INT UNSIGNED AUTO_INCREMENT``.
  References to it use the same type and a real FOREIGN KEY.
* Money is whole paisa (1 rupee = 100 paisa) in ``BIGINT``: exact, no rounding errors.
  Signed: money in is positive, money out is negative.
* A column with a fixed list of values is an ``ENUM`` (role, kind, cadence, status ...).
* JSON documents (raw CSV rows, import settings, undo snapshots) are ``JSON``.
* Yes/no flags are ``BOOLEAN`` (MySQL stores TINYINT(1)); calendar dates are ``DATE``.
* Categories are a small lookup table with a ``TINYINT UNSIGNED`` id.  Python code keeps
  using the readable code (``"groceries"``); :class:`CategoryRef` converts at the database edge.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Enum, ForeignKey, Index,
    Integer, MetaData, SmallInteger, String, Table, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.types import TypeDecorator

from ..engine.categories import CATEGORIES, CODE_BY_NUMBER

#: Bump when a change cannot be applied to an existing database by adding columns.
#: The app then refuses to start on an older database and explains how to rebuild it.
SCHEMA_VERSION = "2"

metadata = MetaData()

# ---------------------------------------------------------------------- types --

ID = Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")          # ids and references
COUNT = Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")       # counters, versions
SMALL = SmallInteger().with_variant(mysql.SMALLINT(unsigned=True), "mysql")
PERCENT = SmallInteger().with_variant(mysql.TINYINT(unsigned=True), "mysql")
MONEY = BigInteger()                                                        # signed paisa
LONG_TEXT = Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


class JSONText(Text):
    """A JSON column (MySQL validates it).  Python reads and writes the JSON text itself."""


@compiles(JSONText, "mysql")
def _json_on_mysql(type_, compiler, **kw):  # pragma: no cover - DDL only
    return "JSON"


class CategoryRef(TypeDecorator):
    """A reference to ``categories.id`` (TINYINT UNSIGNED).  Python sees the category code."""

    impl = SmallInteger
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            return dialect.type_descriptor(mysql.TINYINT(unsigned=True))
        return dialect.type_descriptor(SmallInteger())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        try:
            return CATEGORIES[value].number
        except KeyError:
            raise ValueError(f"Unknown category: {value!r}") from None

    def process_result_value(self, value, dialect):
        return None if value is None else CODE_BY_NUMBER[value]


def enum(name: str, *values: str) -> Enum:
    """MySQL ENUM; on SQLite a VARCHAR with a CHECK constraint."""
    return Enum(*values, name=name, native_enum=True, create_constraint=True)


def ref(table_col: str, *, ondelete: str | None = "CASCADE", nullable: bool = False, **kw) -> Column:
    """A foreign-key column with the same type as the id it points to."""
    name = kw.pop("name")
    return Column(name, ID, ForeignKey(table_col, ondelete=ondelete), nullable=nullable, **kw)


def created_at(name: str = "created_at") -> Column:
    return Column(name, DateTime, nullable=False, server_default=func.now())


ROLE = enum("profile_role", "owner", "manager", "coach")
TXN_KIND = enum("txn_kind", "normal", "refund", "transfer")
CADENCE = enum("cadence", "weekly", "monthly", "quarterly", "yearly")

# --------------------------------------------------------------------- people --

profiles = Table(
    "profiles", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    Column("display_name", String(80), nullable=False),
    Column("role", ROLE, nullable=False),
    Column("blurb", String(200), nullable=False, server_default=""),
    # Real accounts log in with email + password; demo personas have neither.
    Column("email", String(254), nullable=True, unique=True),
    Column("password_hash", String(255), nullable=True),
    Column("is_demo", Boolean, nullable=False, server_default=text("0")),
    created_at(),
    # Soft delete.  is_deleted: 0 = active, 1 = deleted by its owner.  The account can't log in,
    # but every record is kept; the email moves to deleted_email so the address can sign up again.
    # Restore / permanent delete happen in the database: see account_admin.sql in this folder.
    Column("is_deleted", Boolean, nullable=False, server_default=text("0")),
    Column("deleted_at", DateTime, nullable=True),
    Column("deleted_email", String(254), nullable=True),
)

workspaces = Table(
    "workspaces", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    Column("name", String(80), nullable=False),
    Column("kind", enum("workspace_kind", "personal", "household"), nullable=False),
    Column("currency", String(3).with_variant(mysql.CHAR(3), "mysql"), nullable=False, server_default="PKR"),
    Column("opening_balance", MONEY, nullable=False),
    Column("opening_date", Date, nullable=False),
    Column("is_demo", Boolean, nullable=False, server_default=text("0")),  # demo budgets can be reset
    created_at(),
    Column("is_deleted", Boolean, nullable=False, server_default=text("0")),  # 1 = owner deleted it
    Column("deleted_at", DateTime, nullable=True),
)

# One row per soft-deleted account: the place to check which accounts are deleted.
# Written in the same transaction that sets profiles.is_deleted = 1; the row is removed when the
# account is restored or permanently purged (see account_admin.sql in this folder).
deleted_accounts = Table(
    "deleted_accounts", metadata,
    Column("profile_id", ID, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
    ref("workspaces.id", name="workspace_id", nullable=True),
    Column("name", String(80), nullable=False),
    Column("email", String(254), nullable=True),
    Column("deleted_at", DateTime, nullable=False),
)

memberships = Table(
    "memberships", metadata,
    Column("profile_id", ID, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
    Column("workspace_id", ID, ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    Column("permission", enum("permission", "edit", "view"), nullable=False),
)

sharing_grants = Table(
    "sharing_grants", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    ref("profiles.id", name="coach_id"),
    Column("scope", enum("share_scope", "summary", "full"), nullable=False),
    ref("profiles.id", name="granted_by", ondelete="SET NULL", nullable=True),
    Column("granted_at", DateTime, nullable=False),
    Column("revoked_at", DateTime, nullable=True),
)

preferences = Table(
    "preferences", metadata,
    Column("profile_id", ID, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
    Column("lens", enum("lens", "summary", "standard", "detailed"), nullable=False),
    Column("theme", enum("theme", "system", "light", "dark", "contrast"), nullable=False, server_default="system"),
    Column("reduced_motion", enum("reduced_motion", "system", "on", "off"), nullable=False, server_default="system"),
    Column("horizon", SMALL, nullable=False, server_default=text("30")),
    CheckConstraint("horizon IN (30, 60, 90)", name="ck_pref_horizon"),
)

# ---------------------------------------------------------------- categories --

categories = Table(
    "categories", metadata,
    Column("id", PERCENT, primary_key=True, autoincrement=False),   # TINYINT UNSIGNED
    Column("code", String(32), nullable=False, unique=True),        # e.g. groceries
    Column("name", String(60), nullable=False),
    Column("grp", enum("category_group", "income", "expense", "transfer"), nullable=False),
)


def category_ref(name: str = "category_id", nullable: bool = False) -> Column:
    return Column(name, CategoryRef(), ForeignKey("categories.id"), nullable=nullable)


rules = Table(
    "rules", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    Column("pattern", String(80), nullable=False),
    category_ref(),
    Column("priority", SmallInteger, nullable=False, server_default=text("0")),
    Column("source", enum("rule_source", "system", "user"), nullable=False),
    created_at(),
)

# ------------------------------------------------------------------- the money --

recurring_bills = Table(
    "recurring_bills", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    Column("name", String(80), nullable=False),
    Column("payee", String(80), nullable=False),
    category_ref(),
    Column("amount", MONEY, nullable=False),
    Column("cadence", CADENCE, nullable=False),
    Column("anchor_date", Date, nullable=False),
    Column("tolerance_pct", PERCENT, nullable=False, server_default=text("10")),
    Column("end_date", Date, nullable=True),
    Column("active", Boolean, nullable=False, server_default=text("1")),
    created_at(),
    Column("version", COUNT, nullable=False, server_default=text("1")),
    CheckConstraint("amount <> 0", name="ck_bill_amount"),
    CheckConstraint("tolerance_pct <= 100", name="ck_bill_tolerance"),
)

import_batches = Table(
    "import_batches", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    ref("profiles.id", name="profile_id", ondelete="SET NULL", nullable=True),  # who imported
    Column("file_name", String(200), nullable=False),
    Column("imported_at", DateTime, nullable=False),
    Column("row_count", COUNT, nullable=False),
    Column("skipped_count", COUNT, nullable=False),
    Column("status", enum("import_status", "committed", "partial", "undone"), nullable=False),
    Column("undone_at", DateTime, nullable=True),
    Column("summary_json", JSONText, nullable=False),
)

transactions = Table(
    "transactions", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    Column("posted_on", Date, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("payee", String(80), nullable=False),
    Column("description", String(160), nullable=False, server_default=""),
    category_ref(),
    Column("category_source", enum("category_source", "rule", "user", "import"), nullable=False,
           server_default="rule"),
    Column("kind", TXN_KIND, nullable=False, server_default="normal"),
    ref("recurring_bills.id", name="recurring_id", ondelete="SET NULL", nullable=True),
    Column("occurrence_date", Date, nullable=True),
    ref("transactions.id", name="refund_of", ondelete="SET NULL", nullable=True),
    ref("import_batches.id", name="import_batch_id", ondelete="SET NULL", nullable=True),
    Column("raw_row", JSONText, nullable=True),          # the original CSV row
    Column("source_mapping", JSONText, nullable=True),   # which CSV column became which field
    Column("note", String(600), nullable=False, server_default=""),
    ref("profiles.id", name="created_by", ondelete="SET NULL", nullable=True),
    created_at(),
    Column("updated_at", DateTime, nullable=False, server_default=func.now()),
    Column("version", COUNT, nullable=False, server_default=text("1")),
    CheckConstraint("amount <> 0", name="ck_txn_amount"),
    # SQLite would otherwise reuse the id of a deleted row; an undone import restores rows by id.
    sqlite_autoincrement=True,
)
Index("ix_txn_ws_date", transactions.c.workspace_id, transactions.c.posted_on)

budgets = Table(
    "budgets", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    category_ref(),
    Column("monthly_limit", MONEY, nullable=False),
    Column("version", COUNT, nullable=False, server_default=text("1")),
    UniqueConstraint("workspace_id", "category_id", name="uq_budget_ws_cat"),
    CheckConstraint("monthly_limit > 0", name="ck_budget_limit"),
)

goals = Table(
    "goals", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    Column("name", String(80), nullable=False),
    Column("target", MONEY, nullable=False),
    Column("deadline", Date, nullable=False),
    Column("monthly_plan", MONEY, nullable=False, server_default=text("0")),
    Column("created_on", Date, nullable=False),
    Column("version", COUNT, nullable=False, server_default=text("1")),
    CheckConstraint("target > 0", name="ck_goal_target"),
    CheckConstraint("monthly_plan >= 0", name="ck_goal_plan"),
)

goal_contributions = Table(
    "goal_contributions", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("goals.id", name="goal_id"),
    Column("on_date", Date, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("note", String(200), nullable=False, server_default=""),
    # Set when the person also recorded a real transfer to savings.
    ref("transactions.id", name="transfer_txn_id", ondelete="SET NULL", nullable=True),
    CheckConstraint("amount > 0", name="ck_contribution_amount"),
)

scenarios = Table(
    "scenarios", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    Column("name", String(80), nullable=False),
    Column("adjustments_json", JSONText, nullable=False),
    ref("profiles.id", name="created_by", ondelete="SET NULL", nullable=True),
    created_at(),
)

# -------------------------------------------------------------------- imports --

import_drafts = Table(
    "import_drafts", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    ref("profiles.id", name="profile_id"),
    Column("file_name", String(200), nullable=False),
    Column("content", LONG_TEXT, nullable=False),        # the uploaded CSV text
    Column("settings_json", JSONText, nullable=False),
    created_at(),
)

import_journal = Table(
    "import_journal", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("import_batches.id", name="batch_id"),
    Column("table_name", enum("journal_table", "transactions"), nullable=False),
    Column("record_id", ID, nullable=False),   # no foreign key: the row may have been undone
    Column("op", enum("journal_op", "insert", "delete", "restore"), nullable=False),
    Column("before_json", JSONText, nullable=True),
    Column("after_version", COUNT, nullable=True),
    Column("at", DateTime, nullable=False),
)

# ----------------------------------------------------------------- the rest --

coach_notes = Table(
    "coach_notes", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id"),
    ref("profiles.id", name="coach_id"),
    Column("target", String(40), nullable=False),   # e.g. budget:groceries
    Column("text", String(600), nullable=False),
    created_at(),
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    ref("workspaces.id", name="workspace_id", nullable=True),
    ref("profiles.id", name="profile_id"),
    Column("at", DateTime, nullable=False),
    Column("action", String(40), nullable=False),   # e.g. transaction.add
    Column("detail", String(300), nullable=False),
)
Index("ix_audit_ws", audit_log.c.workspace_id, audit_log.c.id)

meta = Table(
    "meta", metadata,
    Column("key", String(40), primary_key=True),
    Column("value", String(255), nullable=False),
)
