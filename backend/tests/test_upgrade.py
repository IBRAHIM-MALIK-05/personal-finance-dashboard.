"""Upgrading a schema-1 database (text ids such as 'ayesha') to schema 2 without losing data.

The fixture was made by the first version of the app with its own code: demo data, a real account
(Zara) with typed and imported transactions and an undone import, a soft-deleted account, saved
preferences and a coach note.
"""
from datetime import date
from pathlib import Path
import sqlite3

import pytest
from sqlalchemy import create_engine, func, inspect, select, text

from app import create_app
from app import services as S
from app.database import Database
from app.database import tables as T
from app.database import upgrade_v1
from app.database.migrations import migrate

from conftest import AS_OF, BILAL, COACH

FIXTURE = Path(__file__).parent / "fixtures" / "schema1_database.sql"
COUNTED = ("workspaces", "memberships", "transactions", "rules", "budgets", "goals", "goal_contributions",
           "recurring_bills", "import_batches", "import_journal", "coach_notes", "audit_log", "preferences")


@pytest.fixture
def old_url(tmp_path):
    path = tmp_path / "schema1.db"
    con = sqlite3.connect(path)
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    con.close()
    return f"sqlite:///{path.as_posix()}"


def counts(url):
    """Rows per table.  Rules are counted as the person's own (source 'user'): start-up also adds
    any built-in rules a budget is missing, which test_upgrade_adds_the_new_built_in_rules checks."""
    with create_engine(url).connect() as c:
        return {t: c.execute(text(f"SELECT COUNT(*) FROM {t}" + (" WHERE source = 'user'" if t == "rules" else "")))
                .scalar() for t in COUNTED}


def old_ids(url, sql):
    with create_engine(url).connect() as c:
        return [r[0] for r in c.execute(text(sql))]


def test_upgrade_keeps_every_row_and_numbers_the_profiles(old_url):
    before = counts(old_url)
    zara_old = old_ids(old_url, "SELECT id FROM profiles WHERE email = 'zara@example.com'")[0]
    assert zara_old.startswith("u_")
    db = Database(old_url)

    report = migrate(db)

    assert report[0].startswith("upgraded to schema 2: 6 profiles")
    assert counts(old_url) == before
    with db.read() as c:
        people = c.execute(select(T.profiles.c.id, T.profiles.c.display_name, T.profiles.c.is_deleted)
                           .order_by(T.profiles.c.id)).all()
        assert [tuple(p) for p in people[:4]] == [(1, "Ayesha", False), (2, "Bilal Khan", False),
                                                  (3, "Sana Khan", False), (4, "Coach Sara", False)]
        assert {(p.display_name, p.is_deleted) for p in people[4:]} == {("Zara Ahmed", False), ("Gone User", True)}
        zara, gone = (c.execute(select(T.profiles.c.id).where(T.profiles.c.display_name == n)).scalar()
                      for n in ("Zara Ahmed", "Gone User"))
        assert {zara, gone} == {5, 6}
        assert c.execute(select(func.count()).select_from(T.categories)).scalar() == 16
        zara_ws = c.execute(select(T.memberships.c.workspace_id).where(T.memberships.c.profile_id == zara)).scalar()
        made_by = set(c.execute(select(T.transactions.c.created_by)
                                .where(T.transactions.c.workspace_id == zara_ws)).scalars())
        assert made_by == {zara}
        assert c.execute(select(T.coach_notes.c.coach_id)).scalars().all() == [COACH, COACH]
        assert c.execute(select(T.deleted_accounts.c.profile_id)).scalars().all() == [gone]
        assert c.execute(select(T.meta.c.value).where(T.meta.c.key == "schema_version")).scalar() == "2"
    assert not [t for t in inspect(db.engine).get_table_names() if t.startswith("v1_")]  # no leftovers
    assert migrate(db) == []  # a second start changes nothing


def test_upgraded_database_works_in_the_app(old_url):
    app = create_app({"DATABASE_URL": old_url, "AS_OF": AS_OF, "SECRET_KEY": "x", "CSRF_DISABLED": True})
    assert app.extensions["db_error"] is None
    assert any("upgraded to schema 2" in c for c in app.extensions["schema_changes"])

    zara = app.test_client()  # the real account logs in with the password it had before
    r = zara.post("/login", data={"email": "zara@example.com", "password": "correct horse 42"})
    assert r.status_code == 302 and zara.get("/transactions").status_code == 200
    assert zara.get("/settings").status_code == 200

    db = app.extensions["db"]
    with db.read() as c:
        zara_id = c.execute(select(T.profiles.c.id).where(T.profiles.c.email == "zara@example.com")).scalar()
        actor = S.make_actor(c, zara_id, None)
        undone = c.execute(select(T.import_batches.c.id).where(T.import_batches.c.status == "undone")).scalar()
    assert S.redo_import(db, actor, undone) == 1  # the saved snapshot still restores, with the new ids
    with db.read() as c:
        restored = c.execute(select(T.transactions).where(T.transactions.c.import_batch_id == undone)).first()
    assert restored.created_by == zara_id and restored.category_id == "health"

    demo = app.test_client()
    demo.post("/profiles", data={"profile_id": str(BILAL)})
    assert demo.get("/budgets").status_code == 200
    gone = app.test_client()
    assert gone.post("/login", data={"email": "gone@example.com", "password": "correct horse 42"}).status_code != 302


def test_links_to_missing_rows_are_cleared_not_kept(old_url):
    eng = create_engine(old_url)
    with eng.begin() as c:  # a refund pointing at a purchase that was deleted, an audit entry of a purged account
        c.execute(text("PRAGMA foreign_keys=OFF"))
        tid = c.execute(text("SELECT MIN(id) FROM transactions")).scalar()
        c.execute(text("UPDATE transactions SET refund_of = 999999, kind = 'refund' WHERE id = :t"), {"t": tid})
        c.execute(text("INSERT INTO audit_log (workspace_id, profile_id, at, action, detail) "
                       "VALUES (NULL, 'u_purged', '2026-11-01 10:00:00', 'account.purge', 'gone')"))
        second = c.execute(text("SELECT MIN(id) FROM transactions WHERE id > :t"), {"t": tid}).scalar()
        c.execute(text("UPDATE transactions SET refund_of = :t WHERE id = :s"), {"t": tid, "s": second})
    eng.dispose()
    db = Database(old_url)
    report = migrate(db)
    assert "cleared 1 link(s) in transactions.refund_of to rows that no longer exist" in report
    assert "left out 1 row(s) of audit_log that pointed at deleted records" in report
    with db.read() as c:
        links = dict(c.execute(select(T.transactions.c.id, T.transactions.c.refund_of)
                               .where(T.transactions.c.id.in_([tid, second]))).all())
    assert links == {tid: None, second: tid}  # the valid link survives


def test_a_failed_upgrade_puts_the_old_tables_back(old_url, monkeypatch):
    before = counts(old_url)

    def broken(self, table):
        if table.name == "transactions":
            raise ValueError("simulated failure")
        return original(self, table)
    original = upgrade_v1._Converter.rows_for
    monkeypatch.setattr(upgrade_v1._Converter, "rows_for", broken)
    db = Database(old_url)
    with pytest.raises(upgrade_v1.UpgradeFailed, match="simulated failure"):
        upgrade_v1.upgrade_v1_to_v2(db)

    assert counts(old_url) == before
    assert "ayesha" in old_ids(old_url, "SELECT id FROM profiles")  # still the old text ids
    assert not [t for t in inspect(db.engine).get_table_names() if t.startswith("v1_")]
    assert upgrade_v1.needs_upgrade(db)

    monkeypatch.setattr(upgrade_v1._Converter, "rows_for", original)  # and it can be retried
    migrate(db)
    assert counts(old_url) == before and not upgrade_v1.needs_upgrade(db)


def test_new_databases_are_not_touched(db):
    assert not upgrade_v1.needs_upgrade(db) and migrate(db) == []
    with db.read() as c:
        assert c.execute(select(func.count()).select_from(T.profiles)).scalar() == 4


def test_unknown_schema_version_is_refused(tmp_path):
    url = f"sqlite:///{(tmp_path / 'future.db').as_posix()}"
    Database(url).create_all()
    S.seed_database(Database(url), date(2026, 11, 15))
    with create_engine(url).begin() as c:
        c.execute(text("UPDATE meta SET value = '99' WHERE key = 'schema_version'"))
    app = create_app({"DATABASE_URL": url, "AS_OF": AS_OF, "SECRET_KEY": "x"})
    assert "schema 99" in app.extensions["db_error"] and "--reset" in app.extensions["db_error"]


def test_upgrade_adds_the_new_built_in_rules_and_keeps_the_old_ones(old_url):
    from app.engine.categories import SYSTEM_RULES
    with create_engine(old_url).connect() as c:
        old_system = set(c.execute(text("SELECT workspace_id, pattern FROM rules WHERE source = 'system'")).all())
    db = Database(old_url, "upgrade test")
    report = migrate(db)
    assert any("new built-in categorisation rule" in line for line in report)
    with create_engine(old_url).connect() as c:
        workspaces = [r[0] for r in c.execute(text("SELECT id FROM workspaces"))]
        system = set(c.execute(text("SELECT workspace_id, pattern FROM rules WHERE source = 'system'")).all())
    new_ids = {old: new for old, new in zip(sorted({w for w, _ in old_system}), sorted(workspaces))}
    assert {(new_ids[w], p) for w, p in old_system} <= system           # nothing removed
    assert {(w, p) for w in workspaces for p, _ in SYSTEM_RULES} <= system  # every budget has the new ones
    assert not any("built-in" in line for line in migrate(db))          # a second start adds nothing
