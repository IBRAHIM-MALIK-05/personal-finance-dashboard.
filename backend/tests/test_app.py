"""The application end to end on a throw-away SQLite database: services, pages, roles,
accounts, soft delete, and the independent acceptance cases from the handbook.
"""
from copy import deepcopy
from datetime import date
import re
from pathlib import Path

from sqlalchemy import func, select
import pytest

from app import create_app
from app import services as S
from app.database import StorageError
from app.database import tables as T
from app.engine import importer as I
from app.engine.budgets import spend_in
from app.engine.dates import DateParseError, parse_flexible
from app.engine.forecast import AssumptionSet, build_forecast, variable_assumptions
from app.engine.importer import ImportFatal, Settings, analyse, read_csv
from app.engine.models import Adjustment, RecurringBill, Txn
from app.engine.money import AmountError, parse_amount
from app.engine.recurring import occurrences
from app.engine.scenarios import run

from conftest import AS_OF, AYESHA, BILAL, COACH, SANA, actor, login


# ================================================================================================
# Service layer against a real database (SQLite here; see test_mysql.py
# ================================================================================================


CSV = ("Date,Description,Amount\n"
       "2026-11-10,Mega Mart - POS,2500\n"
       "2026-11-11,QuickBite Delivery,900\n"
       "2026-11-12,REFUND - Mega Mart,-500\n")


def txn_count(db, ws):
    with db.read() as c:
        return c.execute(select(func.count()).select_from(T.transactions)
                         .where(T.transactions.c.workspace_id == ws)).scalar_one()


def import_csv(db, a, text=CSV):
    draft = S.create_draft(db, a, "test.csv", text.encode())
    with db.read() as c:
        d = S.get_draft(c, a, draft)
    s = I.Settings.from_json(d["settings_json"])
    s.sign = "positive_is_out"
    S.save_draft_settings(db, a, draft, s)
    return S.commit_draft(db, a, draft, AS_OF)


def test_seed_has_enough_synthetic_records(db):
    assert txn_count(db, 1) + txn_count(db, 2) >= 600


def test_data_survives_a_new_app_instance(app, tmp_path):
    from app import create_app
    url = app.extensions["db"].url
    a = actor(app.extensions["db"], BILAL)
    S.set_budget(app.extensions["db"], a, "education", "9000", None)
    again = create_app({"DATABASE_URL": url, "AS_OF": AS_OF, "SECRET_KEY": "t", "CSRF_DISABLED": True})
    with again.extensions["db"].read() as c:
        row = c.execute(select(T.budgets).where(T.budgets.c.category_id == "education",
                                                T.budgets.c.workspace_id == 2)).first()
    assert row.monthly_limit == 900000


def test_import_commit_is_atomic_and_journaled(db):
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    batch = import_csv(db, a)
    assert txn_count(db, 2) == before + 3
    with db.read() as c:
        j = c.execute(select(T.import_journal).where(T.import_journal.c.batch_id == batch)).all()
        refund = c.execute(select(T.transactions).where(T.transactions.c.import_batch_id == batch,
                                                        T.transactions.c.kind == "refund")).first()
    assert len(j) == 3 and {x.op for x in j} == {"insert"}
    assert refund.amount == 50000 and refund.refund_of is not None and refund.raw_row


def test_commit_is_refused_while_rows_are_unresolved(db):
    a = actor(db, BILAL)
    draft = S.create_draft(db, a, "bad.csv", b"Date,Description,Amount\n31/02/2026,Bad,100\n2026-11-01,Ok,50\n")
    with db.read() as c:
        d = S.get_draft(c, a, draft)
    s = I.Settings.from_json(d["settings_json"])
    s.sign = "positive_is_out"
    S.save_draft_settings(db, a, draft, s)
    before = txn_count(db, 2)
    with pytest.raises(S.ImportBlocked):
        S.commit_draft(db, a, draft, AS_OF)
    assert txn_count(db, 2) == before


def test_whole_import_undo_and_redo(db):
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    batch = import_csv(db, a)
    res = S.undo_import(db, a, batch, "full")
    assert res == {"removed": 3, "kept": 0, "status": "undone", "already_gone": 0}
    assert txn_count(db, 2) == before
    assert S.redo_import(db, a, batch) == 3
    assert txn_count(db, 2) == before + 3


def test_undo_after_later_edit_is_explicit_partial_or_full(db):
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    batch = import_csv(db, a)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.import_batch_id == batch)).first()
    S.recategorise(db, a, t.id, "dining", t.version, apply_to_similar=False)
    with db.read() as c:
        p = S.undo_preview(c, a, batch)
    assert len(p.edited) == 1 and len(p.unchanged) == 2 and p.needs_choice
    res = S.undo_import(db, a, batch, "keep_edited")
    assert res["status"] == "partial" and res["kept"] == 1
    assert txn_count(db, 2) == before + 1
    with db.read() as c:
        assert S.get_batch(c, a, batch)["status"] == "partial"


def test_version_conflict_detected_for_two_editors(db):
    bilal, sana = actor(db, BILAL), actor(db, SANA)
    with db.read() as c:
        b = c.execute(select(T.budgets).where(T.budgets.c.workspace_id == 2,
                                              T.budgets.c.category_id == "dining")).first()
    S.set_budget(db, sana, "dining", "16000", b.version)          # Sana saves first
    with pytest.raises(S.EditConflict) as e:
        S.set_budget(db, bilal, "dining", "14000", b.version)     # Bilal used the old version
    assert e.value.current["monthly_limit"] == 1600000


def test_recategorise_similar_creates_rule_and_spares_manual_choices(db):
    a = actor(db, AYESHA)
    with db.read() as c:
        cafe = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1,
                                                      T.transactions.c.payee == "Book Bazaar Cafe")).all()
    first, second = cafe[0], cafe[1]
    S.recategorise(db, a, second.id, "shopping", second.version, False)   # manual choice
    n = S.recategorise(db, a, first.id, "dining", first.version, True)
    assert n == len(cafe) - 1  # every other one except the manual choice
    with db.read() as c:
        cats = {r.id: (r.category_id, r.category_source) for r in c.execute(
            select(T.transactions).where(T.transactions.c.payee == "Book Bazaar Cafe"))}
        rule = c.execute(select(T.rules).where(T.rules.c.workspace_id == 1, T.rules.c.source == "user")).first()
    assert cats[second.id] == ("shopping", "user")
    assert rule.pattern == "book bazaar cafe" and rule.category_id == "dining"


def test_coach_permissions_follow_consent(db):
    bilal = actor(db, BILAL)
    coach = actor(db, COACH)
    assert coach.workspace_id == 2 and coach.scope == "summary"
    assert not coach.can("view_details") and not coach.can("edit")
    with db.read() as c, pytest.raises(S.Forbidden):
        S.list_transactions(c, coach)
    with pytest.raises(S.Forbidden):
        S.set_budget(db, coach, "dining", "1", None)
    S.set_sharing(db, bilal, "full")
    assert actor(db, COACH).can("view_details")
    S.set_sharing(db, bilal, None)
    assert actor(db, COACH) is None   # revoked: no workspace at all


def test_owner_cannot_reach_other_workspace(db):
    a = actor(db, AYESHA, workspace_id=2)   # tries to open the household
    assert a.workspace_id == 1                # falls back to her own


def test_storage_failure_saves_nothing(db):
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    S.set_meta(db, "simulate_storage_failure", "1")
    with pytest.raises(StorageError):
        S.add_transaction(db, a, {"posted_on": "2026-11-14", "amount": "500", "payee": "Test", "direction": "out"}, AS_OF)
    with pytest.raises(StorageError):
        import_csv(db, a)
    S.set_meta(db, "simulate_storage_failure", "0")
    assert txn_count(db, 2) == before


def test_clear_workspace_shows_empty_state_without_touching_others(db):
    a = actor(db, AYESHA)
    other = txn_count(db, 2)
    S.clear_workspace(db, a)
    assert txn_count(db, 1) == 0 and txn_count(db, 2) == other


# ================================================================================================
# End-to-end through the Flask test client: journeys, roles, CSRF, states.
# ================================================================================================


PAGES = ["/", "/budgets", "/bills", "/goals", "/forecast", "/forecast?horizon=90", "/whatif",
         "/export", "/history", "/settings", "/help"]


@pytest.mark.parametrize("profile", [AYESHA, BILAL, SANA, COACH])
@pytest.mark.parametrize("lens", ["summary", "standard", "detailed"])
def test_every_page_renders_for_every_role_and_lens(client, profile, lens):
    login(client, profile)
    client.post("/prefs", data={"lens": lens, "next": "/"})
    for url in PAGES:
        r = client.get(url)
        assert r.status_code == 200, url
        assert b'lang="en"' in r.data and b"skip-link" in r.data


def test_switch_profile_page_lists_profiles_when_already_signed_in(client):
    login(client, BILAL)
    page = client.get("/profiles").get_data(as_text=True)
    assert f'name="profile_id" value="{AYESHA}"' in page and f'value="{COACH}"' in page


def test_unauthenticated_requests_go_to_profiles(client):
    assert client.get("/").status_code == 302


def test_coach_is_read_only(client):
    login(client, COACH)
    assert client.get("/transactions").status_code == 403
    assert client.get("/import").status_code == 403
    r = client.post("/budgets", data={"category_id": "dining", "monthly_limit": "1"})
    assert r.status_code == 403


def test_csrf_blocks_forged_posts(tmp_path):
    app = create_app({"DATABASE_URL": f"sqlite:///{(tmp_path / 'c.db').as_posix()}", "AS_OF": AS_OF,
                      "SECRET_KEY": "x"})
    c = app.test_client()
    c.get("/profiles")
    assert c.post("/profiles", data={"profile_id": str(BILAL)}).status_code == 400
    page = c.get("/profiles").get_data(as_text=True)
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    assert c.post("/profiles", data={"profile_id": str(BILAL), "_csrf": token}).status_code == 302


def test_core_journey_correct_category_then_explain(client):
    login(client, AYESHA)
    r = client.get("/transactions?q=book+bazaar+cafe")
    tid = int(re.search(rb'id="t-(\d+)"', r.data).group(1))
    ver = re.search(rb'name="version" value="(\d+)"', r.data).group(1).decode()
    r = client.post(f"/transactions/{tid}/category", data={"category_id": "dining", "version": ver})
    assert b"Change the category" in r.data  # asks about similar transactions first
    r = client.post(f"/transactions/{tid}/category",
                    data={"category_id": "dining", "version": ver, "apply": "similar"}, follow_redirects=True)
    assert b"future ones will use this category" in r.data
    dash = client.get("/").data
    assert b"How is this worked out?" in dash and b"Formula:" in dash


def test_import_journey_with_messy_sample_then_undo(client):
    login(client, BILAL)
    r = client.post("/import", data={"sample": "1"})
    draft = int(re.search(r"/import/(\d+)/map", r.headers["Location"]).group(1))
    r = client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                                  "col_category": "3", "sign": "positive_is_out", "date_order": "DMY"})
    assert r.headers["Location"].endswith(f"/import/{draft}/review")
    page = client.get(f"/import/{draft}/review?filter=all").data
    assert b"Not ready to import yet" in page
    client.post(f"/import/{draft}/bulk", data={"action": "skip_errors"})
    client.post(f"/import/{draft}/bulk", data={"action": "skip_exact_duplicates"})
    client.post(f"/import/{draft}/bulk", data={"action": "keep_in_file_duplicates"})
    page = client.get(f"/import/{draft}/review?filter=needs_decision").get_data(as_text=True)
    for row in set(re.findall(r'id="row-(\d+)"', page)):
        client.post(f"/import/{draft}/row/{row}", data={"action": "skip"})
    r = client.post(f"/import/{draft}/commit")
    assert r.status_code == 302 and "/import/batch/" in r.headers["Location"]
    batch_page = client.get(r.headers["Location"]).data
    assert b"transactions imported" in batch_page and b"Skipped rows" in batch_page
    bid = int(r.headers["Location"].split("/")[-1].split("?")[0])
    assert b"Undo the import" in client.get(f"/import/batch/{bid}/undo").data
    r = client.post(f"/import/batch/{bid}/undo", data={"mode": "full"}, follow_redirects=True)
    assert b"Import undone" in r.data


def test_bad_upload_shows_recovery_message(client):
    login(client, BILAL)
    from io import BytesIO
    r = client.post("/import", data={"file": (BytesIO("x".encode("utf-16")), "bank.csv")},
                    content_type="multipart/form-data")
    assert r.status_code == 422 and b"CSV UTF-8" in r.data


def test_invalid_manual_entry_keeps_input_and_explains(client):
    login(client, AYESHA)
    r = client.post("/transactions/new", data={"posted_on": "2026-11-14", "amount": "abc", "payee": "Chai",
                                               "direction": "out"})
    assert r.status_code == 400 and b"Please fix" in r.data and b'value="Chai"' in r.data


def test_storage_failure_page(client):
    login(client, BILAL)
    client.post("/settings/storage", data={"simulate": "1"})
    r = client.post("/budgets", data={"category_id": "dining", "monthly_limit": "15000"})
    assert r.status_code == 503 and b"was not saved" in r.data
    client.post("/settings/storage", data={"simulate": "0"})


def test_empty_state(client):
    login(client, AYESHA)
    client.post("/settings/clear", data={"confirm": "CLEAR"})
    dash = client.get("/").data
    assert b"Get started" in dash and b"Add your transactions" in dash and b"0 of 4 done" in dash
    assert b"Nothing to forecast yet" in client.get("/forecast").data


def test_what_if_journey(client):
    login(client, BILAL)
    client.post("/whatif/load/1")
    page = client.get("/whatif").data
    assert b"Difference on" in page and b"What-if (dotted)" in page
    client.post("/whatif/save", data={"name": "Copy"})
    assert b"Copy" in client.get("/whatif").data


def test_export_csv_is_formula_safe(client):
    login(client, BILAL)
    client.post("/transactions/new", data={"posted_on": "2026-11-14", "amount": "10", "payee": "=cmd|' /C calc'!A0",
                                           "direction": "out"})
    r = client.post("/export", data={"kind": "transactions"})
    assert r.mimetype == "text/csv" and b"'=cmd" in r.data
    assert r.data.startswith("﻿".encode())  # UTF-8 byte-order mark for Excel


def test_export_page_says_the_date_range_is_for_transactions_only(client):
    login(client, BILAL)
    page = client.get("/export").get_data(as_text=True)
    assert "Transaction date range (optional)" in page
    assert "apply only to the transaction export" in page and "always cover the last six months" in page


# ================================================================================================
# Real accounts: sign up, log in / out, privacy between accounts and from the demo.
# ================================================================================================


PASSWORD = "correct horse 42"


def signup(client, name="Zara Ahmed", email="zara@example.com", password=PASSWORD, **extra):
    data = {"name": name, "email": email, "password": password, "confirm_password": password,
            "opening_balance": "25,000", "opening_date": AS_OF.isoformat(), **extra}
    return client.post("/signup", data=data)


def add_txn(client, payee, amount="500"):
    return client.post("/transactions/new", data={"posted_on": AS_OF.isoformat(), "amount": amount,
                                                  "payee": payee, "direction": "out"})


def test_signup_creates_a_private_empty_budget(client, db):
    r = signup(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    page = client.get("/").get_data(as_text=True)
    assert "Zara’s budget" in page and "Get started" in page and "0 of 4 done" in page
    assert "Rs 25,000" in page  # starting balance is today's balance
    assert "Log out" in page and "Switch profile" not in page
    with db.read() as conn:
        row = conn.execute(select(T.profiles).where(T.profiles.c.email == "zara@example.com")).first()
    assert row.password_hash and PASSWORD not in row.password_hash and not row.is_demo


def test_new_budget_categorises_automatically(client):
    signup(client)
    add_txn(client, "Mega Mart")
    assert "Groceries" in client.get("/transactions").get_data(as_text=True)


def test_signup_validation_keeps_input_but_never_the_password(client):
    r = signup(client, name="", email="not-an-email", password="short")
    page = r.get_data(as_text=True)
    assert r.status_code == 400
    assert "Enter your name." in page and "valid email" in page and "at least 8 characters" in page
    assert 'value="not-an-email"' in page and "short" not in page.split("<form", 1)[1].split("</form>")[0].replace(
        "8 characters", "")
    r = client.post("/signup", data={"name": "Zara", "email": "z@example.com", "password": PASSWORD,
                                     "confirm_password": "something else"})
    assert r.status_code == 400 and "don’t match" in r.get_data(as_text=True)


def test_duplicate_email_is_rejected(client, app):
    signup(client)
    other = app.test_client()
    r = signup(other, name="Someone Else", email="ZARA@example.com ")
    assert r.status_code == 400 and "already exists" in r.get_data(as_text=True)


def test_login_and_logout(client, app):
    signup(client)
    client.post("/logout")
    assert client.get("/").status_code == 302  # back to the log-in page
    r = client.post("/login", data={"email": "zara@example.com", "password": "wrong password"})
    assert r.status_code == 401 and "don’t match" in r.get_data(as_text=True)
    r = client.post("/login", data={"email": " Zara@Example.com", "password": PASSWORD})
    assert r.status_code == 302
    assert "Zara’s budget" in client.get("/").get_data(as_text=True)


def test_accounts_cannot_see_each_other(client, app):
    signup(client)
    add_txn(client, "Private Payee One")
    other = app.test_client()
    signup(other, name="Omar", email="omar@example.com")
    page = other.get("/transactions").get_data(as_text=True)
    assert "Private Payee One" not in page and "0 in this budget" in page


def test_real_accounts_are_not_reachable_through_the_demo(client, app, db):
    signup(client)
    with db.read() as conn:
        zara_id = conn.execute(select(T.profiles.c.id).where(T.profiles.c.email == "zara@example.com")).scalar()
    visitor = app.test_client()
    assert "Zara" not in visitor.get("/profiles").get_data(as_text=True)
    r = visitor.post("/profiles", data={"profile_id": str(zara_id)})
    assert r.status_code == 302 and visitor.get("/").status_code == 302  # refused, still signed out
    login(visitor, COACH)
    assert "Zara" not in visitor.get("/coach").get_data(as_text=True)


def test_real_accounts_cannot_share_with_the_demo_coach(client):
    signup(client)
    assert "Sharing with a financial coach" not in client.get("/settings").get_data(as_text=True)
    assert client.post("/settings/sharing", data={"scope": "full"}).status_code == 403


def test_demo_reset_keeps_real_accounts(client, app):
    signup(client)
    add_txn(client, "Kept After Reset")
    demo = app.test_client()
    login(demo, BILAL)
    assert demo.post("/settings/reset", data={"confirm": "RESET"}).status_code == 302
    assert "Kept After Reset" in client.get("/transactions").get_data(as_text=True)
    assert client.post("/settings/reset", data={"confirm": "RESET"}).status_code == 403  # not for real budgets


def test_storage_failure_test_only_affects_one_browser(client, app):
    signup(client)
    demo = app.test_client()
    login(demo, BILAL)
    demo.post("/settings/storage", data={"simulate": "1"})
    assert add_txn(demo, "Fails").status_code == 503
    assert add_txn(client, "Still Saves").status_code == 302


def test_budget_details_can_be_corrected(client):
    signup(client)
    r = client.post("/settings/budget", data={"name": "Home money", "opening_balance": "40000",
                                              "opening_date": AS_OF.isoformat()})
    assert r.status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "Home money" in page and "Rs 40,000" in page
    r = client.post("/settings/budget", data={"name": "", "opening_balance": "abc", "opening_date": "2099-01-01"})
    assert r.status_code == 400


def delete(client, password=PASSWORD, confirm="DELETE"):
    return client.post("/settings/account/delete", data={"password": password, "confirm": confirm})


def test_delete_account_needs_password_and_confirmation(client):
    signup(client)
    r = delete(client, password="wrong password", confirm="delete please")
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "password is not right" in page and "Type DELETE" in page
    assert client.get("/").status_code == 200  # still signed in, nothing changed


def test_delete_account_is_soft(client, app, db):
    signup(client)
    add_txn(client, "Kept For Records")
    r = delete(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
    assert client.get("/").status_code == 302  # logged out
    with db.read() as conn:
        p = conn.execute(select(T.profiles).where(T.profiles.c.deleted_email == "zara@example.com")).first()
        ws = conn.execute(select(T.workspaces).join(T.memberships, T.memberships.c.workspace_id == T.workspaces.c.id)
                          .where(T.memberships.c.profile_id == p.id)).first()
        payees = [r.payee for r in conn.execute(select(T.transactions.c.payee).where(T.transactions.c.workspace_id == ws.id))]
    assert p.is_deleted and p.deleted_at is not None and p.email is None and p.password_hash  # kept, login removed
    assert ws.is_deleted and ws.deleted_at is not None and "Kept For Records" in payees  # data kept
    with db.read() as conn:
        listed = conn.execute(select(T.deleted_accounts).where(T.deleted_accounts.c.profile_id == p.id)).first()
    assert listed.email == "zara@example.com" and listed.workspace_id == ws.id and listed.name == "Zara Ahmed"
    r = client.post("/login", data={"email": "zara@example.com", "password": PASSWORD})
    assert r.status_code == 401  # can't log in any more


def test_deleted_email_can_sign_up_again_with_an_empty_budget(client, app):
    signup(client)
    add_txn(client, "Old Life")
    delete(client)
    fresh = app.test_client()
    assert signup(fresh).status_code == 302
    assert "Old Life" not in fresh.get("/transactions").get_data(as_text=True)


def test_deleting_signs_out_other_browsers(client, app):
    signup(client)
    other = app.test_client()
    other.post("/login", data={"email": "zara@example.com", "password": PASSWORD})
    assert other.get("/").status_code == 200
    delete(client)
    r = other.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_demo_profiles_cannot_be_deleted(client):
    login(client, BILAL)
    assert "Delete account" not in client.get("/settings").get_data(as_text=True)
    assert delete(client, password="", confirm="DELETE").status_code == 403


def test_upgrade_adds_new_optional_columns_without_losing_data(app, db):
    from sqlalchemy import inspect, text

    from app.database.migrations import upgrade_schema
    with db.engine.begin() as c:  # simulate a database from before this column existed
        c.execute(text("ALTER TABLE profiles DROP COLUMN deleted_email"))
    added = upgrade_schema(db)
    assert added == ["profiles.deleted_email"]
    assert "deleted_email" in {c["name"] for c in inspect(db.engine).get_columns("profiles")}
    with db.read() as c:
        assert c.execute(select(func.count()).select_from(T.profiles)).scalar_one() == 4  # data kept
    assert upgrade_schema(db) == []  # running again changes nothing


def test_ids_are_numbers_and_categories_are_a_lookup_table(db):
    with db.read() as c:
        assert sorted(c.execute(select(T.profiles.c.id)).scalars()) == [AYESHA, BILAL, SANA, COACH] == [1, 2, 3, 4]
        number = c.execute(select(T.categories.c.id).where(T.categories.c.code == "groceries")).scalar()
        stored = c.exec_driver_sql("SELECT category_id FROM budgets WHERE category_id = ?", (number,)).first()
        code = c.execute(select(T.budgets.c.category_id).where(T.budgets.c.category_id == "groceries")).scalar()
    assert isinstance(number, int) and stored is not None and code == "groceries"


def test_admin_sql_script_splits_into_whole_statements():
    """The Workbench script (with DELIMITER) is also what the app installs, so it must parse cleanly."""
    from app.database.migrations import ADMIN_SQL, split_sql_script
    statements = split_sql_script(ADMIN_SQL.read_text(encoding="utf-8"))
    creates = [s.split("(")[0].split()[-1] for s in statements if s.startswith("CREATE PROCEDURE")]
    views = [s.split()[4] for s in statements if s.startswith("CREATE OR REPLACE VIEW")]
    assert views == ["accounts_overview", "deleted_account_transactions"]  # deleted_accounts is a real table
    assert creates == ["restore_account", "purge_account", "purge_deleted_accounts"]
    assert all(s.rstrip().endswith("END") for s in statements if s.startswith("CREATE PROCEDURE"))
    assert not any(s.startswith(("DELIMITER", "USE")) for s in statements)


# ================================================================================================
# Independent acceptance cases from the handbook and architecture agreements.
# ================================================================================================


AS_OF = date(2026, 11, 15)


NO_SPENDING = AssumptionSet([], 3, [], False)


@pytest.mark.parametrize("text,expected", [
    ("0.01", 1), ("Rs. 1,200.50", 120050), ("1,20,000", 12000000),
    ("(850)", -85000), ("۱۲۳٫۴۵", 12345),
])
def test_money_preserves_minor_units(text, expected):
    assert parse_amount(text) == expected


@pytest.mark.parametrize("text", ["NaN", "inf", "1e6", "1.001", "100000001", "1,2,3", "1 2", "--10", "-10-"])
def test_invalid_money_is_not_silently_reinterpreted(text):
    with pytest.raises(AmountError):
        parse_amount(text)


def test_ambiguous_date_requires_a_choice():
    result = parse_flexible("03/04/2026")
    assert result.value is None
    assert set(result.candidates) == {date(2026, 4, 3), date(2026, 3, 4)}
    assert parse_flexible("03/04/2026", "DMY").value == date(2026, 4, 3)


def test_impossible_date_has_a_recoverable_error():
    with pytest.raises(DateParseError):
        parse_flexible("31/02/2026")


def test_month_end_schedule_does_not_drift_after_february():
    bill = RecurringBill(1, "Rent", "Landlord", "housing", -100000, "monthly", date(2024, 1, 31))
    assert occurrences(bill, date(2024, 1, 1), date(2024, 3, 31)) == [
        date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31),
    ]


def test_refund_offsets_expense_and_transfers_are_excluded():
    txns = [
        Txn(1, AS_OF, -100000, "Shop", category_id="shopping"),
        Txn(2, AS_OF, 25000, "Shop", category_id="shopping", kind="refund"),
        Txn(3, AS_OF, -500000, "Savings", category_id="shopping", kind="transfer"),
    ]
    assert spend_in(txns, "shopping", AS_OF, AS_OF) == 75000


def test_opening_balance_and_forecast_cutoff_exclude_other_periods():
    txns = [
        Txn(1, date(2026, 10, 31), -90000, "Before opening"),
        Txn(2, AS_OF, -20000, "Posted"),
        Txn(3, date(2026, 11, 16), -70000, "Future"),
    ]
    result = build_forecast(opening_balance=100000, opening_date=date(2026, 11, 1),
                            txns=txns, bills=[], as_of=AS_OF, assumptions=NO_SPENDING)
    assert result.balance_now.value == 80000
    assert result.history[-1] == (AS_OF, 80000)


@pytest.mark.parametrize("linked,expected_events", [(True, 0), (False, 1)])
def test_only_confirmed_payment_suppresses_recurring_forecast(linked, expected_events):
    due = date(2026, 11, 16)
    bill = RecurringBill(1, "Phone", "Provider", "phone_internet", -10000, "monthly", due)
    payment = Txn(1, AS_OF, -10000, "Provider", category_id="phone_internet",
                  recurring_id=1 if linked else None, occurrence_date=due if linked else None)
    result = build_forecast(opening_balance=100000, opening_date=date(2026, 11, 1),
                            txns=[payment], bills=[bill], as_of=AS_OF,
                            horizon_days=2, assumptions=NO_SPENDING)
    assert len(result.events) == expected_events
    assert result.closing.value == 90000 - expected_events * 10000


def test_sparse_history_is_labelled_limited():
    result = variable_assumptions([Txn(1, AS_OF, -10000, "Food", category_id="dining")], [], AS_OF)
    assert result.limited
    assert result.months_available == 0


def test_user_total_spending_assumption_replaces_history_instead_of_adding_to_it():
    txns = [Txn(1, AS_OF, -10000, "Food", category_id="dining")]
    result = variable_assumptions(txns, [], AS_OF, overrides={"__total__": 100000})
    assert result.total("base") == 100000
    assert result.total("low") == result.total("high") == 100000
    assert not result.limited


def test_what_if_changes_future_without_mutating_inputs():
    bill = RecurringBill(1, "Rent", "Landlord", "housing", -100000, "monthly", date(2026, 11, 20))
    txns = [Txn(1, AS_OF, 500000, "Salary", category_id="salary")]
    original = deepcopy((bill, txns, NO_SPENDING))
    common = dict(opening_balance=0, opening_date=date(2026, 11, 1), txns=txns,
                  bills=[bill], as_of=AS_OF, horizon_days=10, assumptions=NO_SPENDING)
    baseline = build_forecast(**common)
    alternative = run(**common, adjustments=[Adjustment("cancel_bill", bill_id=1)])
    assert alternative.closing.value - baseline.closing.value == 100000
    assert alternative.balance_now.value == baseline.balance_now.value
    assert (bill, txns, NO_SPENDING) == original


def test_negative_source_refund_becomes_cash_in_under_declared_convention():
    original = Txn(1, date(2026, 11, 1), -100000, "Shop", category_id="shopping")
    result = analyse("date,payee,description,amount\n2026-11-02,Shop,Refund,-250\n",
                     Settings(sign="positive_is_out"), [original], [], AS_OF)
    assert result.can_commit
    row = result.to_import[0]
    assert (row.amount, row.kind, row.category_id) == (25000, "refund", "shopping")


def test_duplicate_candidates_need_explicit_decisions_and_can_be_legitimate():
    csv = "date,payee,amount\n2026-11-01,Cafe,-500\n2026-11-01,Cafe,-500\n"
    unresolved = analyse(csv, Settings(sign="negative_is_out"), [], [], AS_OF)
    assert not unresolved.can_commit
    accepted = analyse(csv, Settings(sign="negative_is_out", decisions={3: "import"}), [], [], AS_OF)
    assert accepted.can_commit
    assert len(accepted.to_import) == 2


def test_import_confirmation_cannot_bypass_unresolved_date():
    csv = "date,payee,amount\n03/04/2026,Cafe,-500\n"
    result = analyse(csv, Settings(sign="negative_is_out", decisions={2: "import"}), [], [], AS_OF)
    assert not result.can_commit, "Import must remain blocked until the ambiguous date is actually resolved"
    assert not result.to_import


def test_bad_rows_must_be_explicitly_skipped_before_partial_import():
    csv = "date,payee,amount\n2026-11-01,Cafe,-500\n2026-11-02,Shop,banana\n"
    assert not analyse(csv, Settings(sign="negative_is_out"), [], [], AS_OF).can_commit
    result = analyse(csv, Settings(sign="negative_is_out", decisions={3: "skip"}), [], [], AS_OF)
    assert result.can_commit
    assert result.counts["skipped"] == 1
    assert len(result.to_import) == 1


def test_error_row_numbers_preserve_blank_lines_in_original_file():
    csv = "date,payee,amount\n\n2026-11-01,Cafe,banana\n"
    result = analyse(csv, Settings(sign="negative_is_out"), [], [], AS_OF)
    assert result.rows[0].row_no == 3


def test_unclosed_csv_quote_is_rejected():
    with pytest.raises(ImportFatal):
        read_csv('date,payee,amount\n2026-11-01,"Cafe,-500\n')


@pytest.fixture
def service_db():
    """SQLite exercises service contracts only; it does not verify MySQL locks."""
    from app.database import Database
    from app.services import seed_database

    db = Database("sqlite:///:memory:", "explicit SQLite service test")
    seed_database(db, AS_OF)
    yield db
    db.engine.dispose()


def owner(db):
    from app.services import make_actor

    with db.read() as conn:
        return make_actor(conn, AYESHA, 1)


def ready_draft(db, actor):
    from app import services as service

    draft_id = service.create_draft(db, actor, "test.csv",
                                  b"date,payee,amount\n2026-11-10,Unique acceptance merchant,-123.45\n")
    service.save_draft_settings(db, actor, draft_id, Settings(sign="negative_is_out"))
    return draft_id


def test_import_failure_rolls_back_records_batch_and_journal(service_db, monkeypatch):
    from sqlalchemy import func, select
    from app import services as service
    from app.database import tables

    actor = owner(service_db)
    draft_id = ready_draft(service_db, actor)
    checked_tables = (tables.transactions, tables.import_batches, tables.import_journal)
    with service_db.read() as conn:
        before = [conn.scalar(select(func.count()).select_from(t)) for t in checked_tables]

    def fail_audit(*args, **kwargs):
        raise RuntimeError("simulated failure after import writes")

    monkeypatch.setattr(service.csv_files, "audit", fail_audit)  # where commit_draft looks it up
    with pytest.raises(RuntimeError, match="simulated failure"):
        service.commit_draft(service_db, actor, draft_id, AS_OF)
    with service_db.read() as conn:
        assert [conn.scalar(select(func.count()).select_from(t)) for t in checked_tables] == before
        assert service.get_draft(conn, actor, draft_id)["id"] == draft_id


def test_import_undo_preserves_unrelated_later_work(service_db):
    from app import services as service

    actor = owner(service_db)
    batch_id = service.commit_draft(service_db, actor, ready_draft(service_db, actor), AS_OF)
    later_id = service.add_transaction(service_db, actor, {
        "posted_on": AS_OF.isoformat(), "amount": "250", "direction": "out",
        "payee": "Unrelated later purchase", "category_id": "shopping",
    }, AS_OF)
    result = service.undo_import(service_db, actor, batch_id, "full")
    assert result["removed"] == 1
    assert result["status"] == "undone"
    with service_db.read() as conn:
        assert service.get_txn_row(conn, actor, later_id)["amount"] == -25000
        assert service.list_transactions(conn, actor, batch=batch_id).total == 0


def test_edited_import_is_preserved_by_explicit_partial_undo(service_db):
    from app import services as service

    actor = owner(service_db)
    batch_id = service.commit_draft(service_db, actor, ready_draft(service_db, actor), AS_OF)
    with service_db.read() as conn:
        imported = service.list_transactions(conn, actor, batch=batch_id).rows[0]
    service.update_transaction(service_db, actor, imported["id"], {
        "posted_on": "2026-11-10", "amount": "125", "direction": "out",
        "payee": "Corrected purchase", "category_id": "shopping",
    }, imported["version"], AS_OF)
    with service_db.read() as conn:
        assert service.undo_preview(conn, actor, batch_id).needs_choice
    result = service.undo_import(service_db, actor, batch_id, "keep_edited")
    assert result["status"] == "partial"
    assert result["kept"] == 1
    with service_db.read() as conn:
        assert service.get_txn_row(conn, actor, imported["id"])["amount"] == -12500


def test_coach_cannot_edit_or_import(service_db):
    from app import services as service

    with service_db.read() as conn:
        coach = service.make_actor(conn, COACH, 2)
    assert coach is not None
    with pytest.raises(service.Forbidden):
        service.add_transaction(service_db, coach, {}, AS_OF)
    with pytest.raises(service.Forbidden):
        service.create_draft(service_db, coach, "test.csv", b"date,payee,amount\n2026-11-01,Cafe,-500\n")


def test_workspace_cannot_read_another_workspaces_record(service_db):
    from app import services as service

    actor = owner(service_db)
    with service_db.read() as conn:
        household = service.make_actor(conn, BILAL, 2)
        other_id = service.list_transactions(conn, household).rows[0]["id"]
        with pytest.raises(service.NotFound):
            service.get_txn_row(conn, actor, other_id)


def test_edit_to_transfer_updates_ledger_kind(service_db):
    from app import services as service

    actor = owner(service_db)
    form = {"posted_on": AS_OF.isoformat(), "amount": "500", "direction": "out",
            "payee": "Savings allocation", "category_id": "shopping"}
    txn_id = service.add_transaction(service_db, actor, form, AS_OF)
    service.update_transaction(service_db, actor, txn_id,
                               {**form, "category_id": "savings_transfer"}, 1, AS_OF)
    with service_db.read() as conn:
        assert service.get_txn_row(conn, actor, txn_id)["kind"] == "transfer"


def test_payee_validation_respects_mysql_column_limit():
    from app.engine.validation import validate_transaction

    result = validate_transaction({"posted_on": AS_OF.isoformat(), "amount": "500",
                                   "direction": "out", "payee": "A" * 100,
                                   "category_id": "shopping"}, AS_OF)
    assert not result.ok or len(result.values["payee"]) <= 80


def test_default_auto_category_allows_adding_a_transaction(service_db):
    from app import services as service
    from app.engine.categories import CATEGORIES

    actor = owner(service_db)
    txn_id = service.add_transaction(service_db, actor, {
        "posted_on": AS_OF.isoformat(), "amount": "500", "direction": "out",
        "payee": "Cafe", "category_id": "auto",
    }, AS_OF)
    with service_db.read() as conn:
        row = service.get_txn_row(conn, actor, txn_id)
        assert row["category_id"] in CATEGORIES
        assert row["amount"] == -50000


def test_summary_only_coach_cannot_read_transaction_details_through_activity(service_db):
    from app import services as service

    with service_db.read() as conn:
        manager = service.make_actor(conn, BILAL, 2)
    service.set_sharing(service_db, manager, "summary")
    service.add_transaction(service_db, manager, {
        "posted_on": AS_OF.isoformat(), "amount": "123.45", "direction": "out",
        "payee": "PrivateTransactionMarker", "category_id": "shopping",
    }, AS_OF)
    with service_db.read() as conn:
        coach = service.make_actor(conn, COACH, 2)
        assert coach.scope == "summary"
        try:
            activity = service.audit_entries(conn, coach)
        except service.Forbidden:
            return
    assert "PrivateTransactionMarker" not in str(activity)


# ================================================================================================
# Decimal amounts survive editing (regression: edit forms used to drop the paisa)
# ================================================================================================

def _input_value(page, field_id):
    return re.search(rf'id="{field_id}"[^>]*\svalue="([^"]*)"', page, re.S).group(1)


def test_recurring_amount_with_paisa_survives_an_unchanged_edit(client, db):
    login(client, BILAL)
    form = {"name": "Water bill", "payee": "Water Board", "amount": "99.99", "direction": "out",
            "cadence": "monthly", "anchor_date": AS_OF.isoformat(), "category_id": "utilities", "tolerance_pct": "10"}
    assert client.post("/bills/new", data=form).status_code == 302
    with db.read() as c:
        bill = c.execute(select(T.recurring_bills).where(T.recurring_bills.c.name == "Water bill")).first()
    assert bill.amount == -9999

    page = client.get(f"/bills/{bill.id}/edit").get_data(as_text=True)
    shown = _input_value(page, "f-amount")
    assert shown == "99.99"

    r = client.post(f"/bills/{bill.id}/edit", data={**form, "amount": shown, "version": bill.version})
    assert r.status_code == 302
    with db.read() as c:
        assert c.execute(select(T.recurring_bills.c.amount).where(T.recurring_bills.c.id == bill.id)).scalar() == -9999


def test_budget_limit_with_paisa_survives_an_unchanged_update(client, db):
    login(client, BILAL)
    assert client.post("/budgets", data={"category_id": "groceries", "monthly_limit": "100.50"}).status_code == 302

    page = client.get("/budgets").get_data(as_text=True)
    shown = _input_value(page, "lim-groceries")
    assert shown == "100.50"

    with db.read() as c:
        budget = c.execute(select(T.budgets).where(T.budgets.c.category_id == "groceries",
                                                   T.budgets.c.workspace_id == 2)).first()
    r = client.post("/budgets", data={"category_id": "groceries", "monthly_limit": shown, "version": budget.version})
    assert r.status_code == 302
    with db.read() as c:
        assert c.execute(select(T.budgets.c.monthly_limit).where(T.budgets.c.id == budget.id)).scalar() == 10050


# ================================================================================================
# Bills, goals, scenarios and coach notes through the web layer
# ================================================================================================

def _bill_named(db, name):
    with db.read() as c:
        return c.execute(select(T.recurring_bills).where(T.recurring_bills.c.name == name)).first()


def _goal_named(db, name):
    with db.read() as c:
        return c.execute(select(T.goals).where(T.goals.c.name == name)).first()


def _txn(db, txn_id):
    with db.read() as c:
        return c.execute(select(T.transactions).where(T.transactions.c.id == txn_id)).first()


def _contributions(db, goal_id):
    with db.read() as c:
        return c.execute(select(T.goal_contributions).where(T.goal_contributions.c.goal_id == goal_id)).all()


def test_bill_toggle_confirm_and_delete_journey(client, db):
    login(client, BILAL)
    due = AS_OF.replace(day=10)
    r = client.post("/bills/new", data={"name": "Internet plan", "payee": "FiberNet", "amount": "2500",
                                        "direction": "out", "cadence": "monthly", "anchor_date": due.isoformat(),
                                        "category_id": "phone_internet", "tolerance_pct": "0"})
    assert r.status_code == 302
    bill = _bill_named(db, "Internet plan")
    assert bill.active

    r = client.post(f"/bills/{bill.id}/toggle", data={"active": "0", "version": bill.version}, follow_redirects=True)
    assert "Paused. It is no longer in the forecast." in r.get_data(as_text=True)
    assert not _bill_named(db, "Internet plan").active
    r = client.post(f"/bills/{bill.id}/toggle", data={"active": "1", "version": bill.version + 1},
                    follow_redirects=True)
    assert "Resumed. It is back in the forecast." in r.get_data(as_text=True)
    assert _bill_named(db, "Internet plan").active

    client.post("/transactions/new", data={"posted_on": due.isoformat(), "amount": "2500", "payee": "FiberNet",
                                           "direction": "out", "category_id": "phone_internet"})
    with db.read() as c:
        payment = c.execute(select(T.transactions).where(T.transactions.c.payee == "FiberNet")).first()
    r = client.post(f"/bills/{bill.id}/confirm", data={"occurrence": due.isoformat(), "txn_id": payment.id,
                                                        "version": payment.version})
    assert r.status_code == 302 and r.headers["Location"].endswith("/bills#suggested")
    linked = _txn(db, payment.id)
    assert linked.recurring_id == bill.id and linked.occurrence_date == due

    r = client.post(f"/bills/{bill.id}/delete", follow_redirects=True)
    assert "Past payments are kept as normal transactions." in r.get_data(as_text=True)
    assert _bill_named(db, "Internet plan") is None
    kept = _txn(db, payment.id)  # the historical payment survives, unlinked
    assert kept is not None and kept.amount == -250000
    assert kept.recurring_id is None and kept.occurrence_date is None


def test_bill_confirm_rejects_invalid_occurrence(client, db):
    login(client, BILAL)
    with db.read() as c:
        bill = c.execute(select(T.recurring_bills).where(T.recurring_bills.c.workspace_id == 2)).first()
        txn = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 2,
                                                     T.transactions.c.recurring_id.is_(None))).first()
    for bad in ("not-a-date", "2026-13-45", ""):
        r = client.post(f"/bills/{bill.id}/confirm", data={"occurrence": bad, "txn_id": txn.id,
                                                            "version": txn.version}, follow_redirects=True)
        assert r.status_code == 200
        assert "That bill date was not valid. Nothing was changed." in r.get_data(as_text=True)
    after = _txn(db, txn.id)
    assert after.recurring_id is None and after.occurrence_date is None and after.version == txn.version


def test_goal_add_contribute_and_delete_journey(client, db):
    login(client, BILAL)
    deadline = date(2027, 11, 15)
    r = client.post("/goals/new", data={"name": "Gaming console", "target": "150000", "monthly_plan": "10000",
                                        "deadline": deadline.isoformat()})
    assert r.status_code == 302
    goal = _goal_named(db, "Gaming console")
    assert goal.target == 15_000_000 and goal.monthly_plan == 1_000_000 and goal.deadline == deadline

    with db.read() as c:
        txns_before = c.execute(select(func.count()).select_from(T.transactions)).scalar_one()
    r = client.post(f"/goals/{goal.id}/contribute", data={"amount": "5000"}, follow_redirects=True)
    assert "Your balance is unchanged (allocation only)." in r.get_data(as_text=True)
    [contribution] = _contributions(db, goal.id)
    assert contribution.amount == 500_000 and contribution.transfer_txn_id is None
    with db.read() as c:
        assert c.execute(select(func.count()).select_from(T.transactions)).scalar_one() == txns_before

    r = client.post(f"/goals/{goal.id}/delete", follow_redirects=True)
    assert "Goal deleted." in r.get_data(as_text=True)
    assert _goal_named(db, "Gaming console") is None and _contributions(db, goal.id) == []


def test_goal_transfer_is_preserved_after_goal_deletion(client, db):
    login(client, BILAL)
    client.post("/goals/new", data={"name": "Holiday", "target": "80000", "deadline": "2027-06-30"})
    goal = _goal_named(db, "Holiday")
    r = client.post(f"/goals/{goal.id}/contribute", data={"amount": "2000", "record_transfer": "1"},
                    follow_redirects=True)
    assert "A transfer to savings was added to your transactions." in r.get_data(as_text=True)
    [contribution] = _contributions(db, goal.id)
    transfer = _txn(db, contribution.transfer_txn_id)
    assert transfer.amount == -200_000 and transfer.kind == "transfer"
    assert transfer.category_id == "savings_transfer" and transfer.posted_on == AS_OF
    assert transfer.description == "Transfer to savings: Holiday"

    client.post(f"/goals/{goal.id}/delete")
    assert _goal_named(db, "Holiday") is None
    kept = _txn(db, transfer.id)  # money that really moved stays in the ledger
    assert kept is not None and kept.amount == -200_000 and kept.kind == "transfer"


def test_scenario_delete_is_workspace_scoped(client, app, db):
    with db.read() as c:
        scenario_id = c.execute(select(T.scenarios.c.id).where(T.scenarios.c.workspace_id == 2)).scalar()

    outsider = app.test_client()
    login(outsider, AYESHA)  # can edit her own budget only, not the household one
    outsider.post(f"/whatif/delete/{scenario_id}")
    with db.read() as c:
        assert c.execute(select(T.scenarios).where(T.scenarios.c.id == scenario_id)).first() is not None

    login(client, BILAL)
    r = client.post(f"/whatif/delete/{scenario_id}", follow_redirects=True)
    assert "Saved scenario deleted." in r.get_data(as_text=True)
    with db.read() as c:
        assert c.execute(select(T.scenarios).where(T.scenarios.c.id == scenario_id)).first() is None


def test_coach_note_becomes_visible_to_household(client, app, db):
    login(client, COACH)
    r = client.post("/notes", data={"target": "budget:groceries", "text": "Try a weekly grocery cap.",
                                    "next": "/budgets"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/budgets")
    with db.read() as c:
        note = c.execute(select(T.coach_notes).where(T.coach_notes.c.text == "Try a weekly grocery cap.")).first()
    assert note.workspace_id == 2 and note.coach_id == COACH and note.target == "budget:groceries"

    household = app.test_client()
    login(household, BILAL)
    page = household.get("/budgets").get_data(as_text=True)
    assert "Note from Coach Sara" in page and "Try a weekly grocery cap." in page


# ================================================================================================
# Regression tests for the bug-fix round, and the flows around them
# ================================================================================================

from datetime import timedelta  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402

from app.engine.budgets import monthly_totals  # noqa: E402
from app.engine.forecast import is_variable_spend  # noqa: E402

EARLY = "2026-10-01"  # an opening date before the CSV rows used below


def _me(db, email="zara@example.com"):
    with db.read() as c:
        pid = c.execute(select(T.profiles.c.id).where(T.profiles.c.email == email)).scalar()
    return actor(db, pid)


def _flashes(client):
    with client.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]


def _snapshot_txns(db, a):
    with db.read() as c:
        return S.load_snapshot(c, a).txns


def _txn_by_payee(db, a, payee):
    with db.read() as c:
        return c.execute(select(T.transactions).where(T.transactions.c.workspace_id == a.workspace_id,
                                                      T.transactions.c.payee == payee)).first()


# -------------------------------------------------------------------------------- 1. settings --

@pytest.mark.parametrize("typed, paisa", [
    ("1500000", 150_000_000), ("123456.78", 12_345_678), ("0", 0), ("-500", -50_000),
])
def test_starting_balance_round_trips_through_the_settings_form(client, db, typed, paisa):
    """Bug 1: Rs 15 lakh was shown as 1.5e+06 and the form could then never be saved."""
    signup(client, opening_balance=typed)
    a = _me(db)
    with db.read() as c:
        assert S.budget_details(c, a)["opening_balance"] == paisa
    shown = _input_value(client.get("/settings").get_data(as_text=True), "f-opening_balance")
    assert "e+" not in shown and parse_amount(shown) == paisa
    r = client.post("/settings/budget", data={"name": "Renamed budget", "opening_balance": shown,
                                              "opening_date": AS_OF.isoformat()})
    assert r.status_code == 302
    with db.read() as c:
        details = S.budget_details(c, a)
    assert details["name"] == "Renamed budget" and details["opening_balance"] == paisa


def test_blank_starting_balance_counts_as_zero(client, db):
    signup(client, opening_balance="   ")
    with db.read() as c:
        assert S.budget_details(c, _me(db))["opening_balance"] == 0


def test_preferences_save_and_ignore_unknown_values(client, db):
    login(client, AYESHA)
    r = client.post("/prefs", data={"theme": "dark", "reduced_motion": "on", "horizon": "60",
                                    "next": "/forecast"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/forecast")
    with db.read() as c:
        prefs = S.get_prefs(c, AYESHA, "owner")
    assert (prefs["theme"], prefs["reduced_motion"], prefs["horizon"]) == ("dark", "on", 60)
    client.post("/prefs", data={"theme": "neon", "reduced_motion": "maybe", "horizon": "45"})
    client.post("/prefs", data={"horizon": "abc"})
    with db.read() as c:
        prefs = S.get_prefs(c, AYESHA, "owner")
    assert (prefs["theme"], prefs["reduced_motion"], prefs["horizon"]) == ("dark", "on", 60)
    assert 'data-theme="dark"' in client.get("/").get_data(as_text=True)
    # an outside "next" address is never followed
    r = client.post("/prefs", data={"theme": "light", "next": "https://evil.example/"})
    assert "evil.example" not in r.headers["Location"]


def test_clear_and_reset_need_the_exact_confirmation_word(client, db):
    login(client, BILAL)
    before = txn_count(db, 2)
    client.post("/settings/clear", data={"confirm": "clear"})
    assert "Type CLEAR to confirm. Nothing was changed." in _flashes(client)
    client.post("/settings/reset", data={"confirm": "reset please"})
    assert "Type RESET to confirm. Nothing was changed." in _flashes(client)
    assert txn_count(db, 2) == before


def test_real_accounts_cannot_use_the_demo_reset(client):
    signup(client)
    assert client.post("/settings/reset", data={"confirm": "RESET"}).status_code == 403


def test_deleting_an_account_twice_records_it_once(client, db):
    signup(client)
    a = _me(db)
    S.delete_account(db, a, PASSWORD, "DELETE")
    with pytest.raises(S.ValidationFailed):
        S.delete_account(db, a, PASSWORD, "DELETE")  # e.g. a second browser tab, same stale session
    with db.read() as c:
        rows = c.execute(select(T.deleted_accounts).where(T.deleted_accounts.c.profile_id == a.profile_id)).all()
    assert len(rows) == 1


def test_blank_goal_monthly_plan_counts_as_zero(client, db):
    login(client, AYESHA)
    r = client.post("/goals/new", data={"name": "Blank plan goal", "target": "5000", "monthly_plan": "   ",
                                        "deadline": "2027-12-31"})
    assert r.status_code == 302
    assert _goal_named(db, "Blank plan goal").monthly_plan == 0


# -------------------------------------------------------------------------- 2. transactions --

def _recategorise(client, db, txn_id, category, apply=None):
    data = {"category_id": category, "version": _txn(db, txn_id).version}
    if apply:
        data["apply"] = apply
    return client.post(f"/transactions/{txn_id}/category", data=data)


def test_recategorising_updates_kind_and_the_totals(client, db):
    """Bug 2: the category changed but kind stayed, so totals kept ignoring (or counting) it."""
    login(client, AYESHA)
    a = actor(db, AYESHA)
    add_txn(client, "Unique Kind Payee", "1000")
    t = _txn_by_payee(db, a, "Unique Kind Payee")
    category, month = t.category_id, (AS_OF.replace(day=1), AS_OF)
    spent_before = spend_in(_snapshot_txns(db, a), category, *month)

    assert _recategorise(client, db, t.id, "savings_transfer").status_code == 302
    assert _txn(db, t.id).kind == "transfer"
    txns = _snapshot_txns(db, a)
    assert spend_in(txns, category, *month) == spent_before - 100000
    assert not is_variable_spend(next(x for x in txns if x.id == t.id))

    _recategorise(client, db, t.id, "shopping")              # back to spending: counted again
    assert _txn(db, t.id).kind == "normal"
    txns = _snapshot_txns(db, a)
    assert spend_in(txns, "shopping", *month) >= 100000
    this_month = monthly_totals(txns, AS_OF)[-1]
    assert is_variable_spend(next(x for x in txns if x.id == t.id))

    # money in, filed under a spending category, is a refund; moved to income it is income
    client.post("/transactions/new", data={"posted_on": AS_OF.isoformat(), "amount": "700",
                                           "payee": "Unique Refund Payee", "direction": "in",
                                           "category_id": "shopping"})
    r = _txn_by_payee(db, a, "Unique Refund Payee")
    assert r.kind == "refund"
    _recategorise(client, db, r.id, "other_income")
    assert _txn(db, r.id).kind == "normal"
    after = monthly_totals(_snapshot_txns(db, a), AS_OF)[-1]
    assert after["income"] == this_month["income"] + 70000


def test_recategorising_similar_sets_each_kind_from_its_own_amount(db):
    a = actor(db, AYESHA)
    S.add_transaction(db, a, {"posted_on": AS_OF.isoformat(), "amount": "800", "payee": "Twin Payee",
                              "direction": "out", "category_id": "auto"}, AS_OF)
    S.add_transaction(db, a, {"posted_on": AS_OF.isoformat(), "amount": "300", "payee": "Twin Payee",
                              "direction": "in", "category_id": "auto"}, AS_OF)
    with db.read() as c:
        out_t, in_t = c.execute(select(T.transactions).where(T.transactions.c.payee == "Twin Payee")
                                .order_by(T.transactions.c.amount)).all()
    assert S.recategorise(db, a, out_t.id, "savings_transfer", out_t.version, True) == 2
    assert _txn(db, out_t.id).kind == _txn(db, in_t.id).kind == "transfer"
    S.recategorise(db, a, out_t.id, "shopping", _txn(db, out_t.id).version, True)
    assert _txn(db, out_t.id).kind == "normal" and _txn(db, in_t.id).kind == "refund"


def test_payees_without_a_name_never_create_a_match_everything_rule(client, db):
    """Bug 2: 'POS 4471' normalises to '' and the empty rule matched every such payee."""
    login(client, AYESHA)
    a = actor(db, AYESHA)
    add_txn(client, "POS 4471", "200")
    add_txn(client, "POS 9182", "300")
    first, second = _txn_by_payee(db, a, "POS 4471"), _txn_by_payee(db, a, "POS 9182")
    with db.read() as c:
        assert S.similar_transactions(c, a, dict(first._mapping)) == []
    # nothing is similar, so it saves straight away (no "change the others too?" question)
    r = _recategorise(client, db, first.id, "dining")
    assert r.status_code == 302
    assert S.recategorise(db, a, first.id, "shopping", _txn(db, first.id).version, True) == 1
    with db.read() as c:
        assert c.execute(select(T.rules).where(T.rules.c.pattern == "")).first() is None
    assert _txn(db, second.id).category_id == second.category_id


def test_invalid_category_is_refused_before_the_confirmation_step(client, db):
    login(client, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.payee == "Book Bazaar Cafe")).first()
    r = client.post(f"/transactions/{t.id}/category", data={"category_id": "not_a_category", "version": t.version})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "Choose a category from the list" in page
    assert "other" not in page.lower() or "Change them too" not in page
    assert _txn(db, t.id).category_id == t.category_id and _txn(db, t.id).version == t.version


def test_transaction_filters_and_page_bounds(client, db):
    login(client, BILAL)
    b = actor(db, BILAL)
    batch = import_csv(db, b)
    with db.read() as c:
        all_rows = S.list_transactions(c, b, per_page=1).total
        by_q = S.list_transactions(c, b, q="foodpanda")
        by_cat = S.list_transactions(c, b, category="groceries")
        by_month = S.list_transactions(c, b, month="2026-11")
        by_batch = S.list_transactions(c, b, batch=batch)
        bad_month = S.list_transactions(c, b, month="2026-13", per_page=1)
        last = S.list_transactions(c, b, page=10_000)
        first = S.list_transactions(c, b, page=-3)
    assert by_q.total >= 1 and all("foodpanda" in (r["payee"] + r["description"]).lower() for r in by_q.rows)
    assert by_cat.total and all(r["category_id"] == "groceries" for r in by_cat.rows)
    assert by_month.total and all(r["posted_on"].strftime("%Y-%m") == "2026-11" for r in by_month.rows)
    assert by_batch.total == 3
    assert bad_month.total == all_rows                       # an impossible month is ignored
    assert last.page == -(-all_rows // 25) and last.rows
    assert first.page == 1
    for query in ("?q=foodpanda", "?category=groceries", "?month=2026-11", f"?batch={batch}",
                  "?page=99999", "?page=-1", "?page=abc", "?month=junk&category=junk"):
        assert client.get("/transactions" + query).status_code == 200, query


def test_stale_transaction_edit_and_delete_are_conflicts(client, db):
    login(client, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1)).first()
    form = {"posted_on": t.posted_on.isoformat(), "amount": "123", "direction": "out", "payee": "Edited",
            "category_id": "dining", "version": t.version}
    assert client.post(f"/transactions/{t.id}/edit", data=form).status_code == 302
    r = client.post(f"/transactions/{t.id}/edit", data={**form, "payee": "Stale"})  # old version
    assert r.status_code == 409
    r = client.post(f"/transactions/{t.id}/delete", data={"version": t.version})
    assert r.status_code == 409
    assert _txn(db, t.id).payee == "Edited"


# ---------------------------------------------------------------------------- 3. CSV import --

SPLIT_CSV = ("Date,Description,Debit,Credit\n"
             "2026-11-01,Mega Mart weekly shop,2500,\n"
             "2026-11-02,Salary payroll,,90000\n"
             "2026-11-03,Broken amount row,abc,\n")


def _upload(client, body, name="statement.csv"):
    r = client.post("/import", data={"file": (io.BytesIO(body.encode()), name)},
                    content_type="multipart/form-data")
    return r


def _draft_id(response):
    return int(re.search(r"/import/(\d+)/map", response.headers["Location"]).group(1))


def test_split_debit_credit_import_end_to_end_with_a_fixed_row(client, db):
    """Bug 3: rows in separate money-in / money-out files showed one 'amount' box that was ignored."""
    signup(client, opening_date=EARLY)
    draft = _draft_id(_upload(client, SPLIT_CSV))
    r = client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1",
                                                  "col_debit": "2", "col_credit": "3"})
    assert r.headers["Location"].endswith(f"/import/{draft}/review")
    page = client.get(f"/import/{draft}/review").get_data(as_text=True)
    assert 'name="debit"' in page and 'name="credit"' in page and 'id="fa-4"' not in page
    assert _input_value(page, "fo-4") == "abc"

    client.post(f"/import/{draft}/row/4", data={"action": "fix", "date": "2026-11-03",
                                               "description": "Broken amount row", "debit": "300", "credit": ""})
    r = client.post(f"/import/{draft}/commit")
    assert "/import/batch/" in r.headers["Location"]
    a = _me(db)
    amounts = sorted(t.amount for t in _snapshot_txns(db, a))
    assert amounts == [-250000, -30000, 9000000]


def test_a_failed_fix_keeps_what_was_typed(client, db):
    signup(client, opening_date=EARLY)
    draft = _draft_id(_upload(client, "Date,Description,Amount\n2026-11-03,Broken row,abc\n"))
    client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                              "sign": "positive_is_out"})
    client.post(f"/import/{draft}/row/2", data={"action": "fix", "date": "2026-11-04",
                                               "description": "Typed description", "amount": "12x"})
    page = client.get(f"/import/{draft}/review").get_data(as_text=True)
    assert _input_value(page, "fa-2") == "12x"                 # not the file's "abc"
    assert _input_value(page, "fd-2") == "2026-11-04"
    assert _input_value(page, "fs-2") == "Typed description"


def test_split_file_fix_also_works_through_the_service(db):
    a = actor(db, BILAL)
    draft = S.create_draft(db, a, "split.csv", SPLIT_CSV.encode())
    with db.read() as c:
        s = I.Settings.from_json(S.get_draft(c, a, draft)["settings_json"])
    s.overrides[4] = {"debit": "", "credit": "450"}
    S.save_draft_settings(db, a, draft, s)
    batch = S.commit_draft(db, a, draft, AS_OF)
    with db.read() as c:
        amounts = sorted(r.amount for r in c.execute(select(T.transactions.c.amount)
                                                    .where(T.transactions.c.import_batch_id == batch)))
    assert amounts == [-250000, 45000, 9000000]


def test_payee_only_file_detects_refunds(db):
    """Bug 11"""
    a = actor(db, BILAL)
    batch = import_csv(db, a, "Date,Payee,Amount\n"
                              "2026-11-10,Zebra Cycles,3000\n"
                              "2026-11-12,REFUND Zebra Cycles,-1000\n")
    with db.read() as c:
        rows = c.execute(select(T.transactions).where(T.transactions.c.import_batch_id == batch)
                         .order_by(T.transactions.c.amount)).all()
    purchase, refund = rows
    assert refund.kind == "refund" and refund.amount == 100000 and refund.refund_of == purchase.id


def _partial_undo(db, a):
    batch = import_csv(db, a)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.import_batch_id == batch)).first()
    S.recategorise(db, a, t.id, "dining", t.version, apply_to_similar=False)
    assert S.undo_import(db, a, batch, "keep_edited")["status"] == "partial"
    return batch


def test_a_partly_undone_import_cannot_be_undone_again(client, db):
    """Bug 4: a second undo stranded the rows removed by the first one."""
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    batch = _partial_undo(db, a)
    with pytest.raises(S.ValidationFailed):
        S.undo_import(db, a, batch, "full")
    login(client, BILAL)
    assert client.get(f"/import/batch/{batch}/undo").status_code == 400
    assert client.post(f"/import/batch/{batch}/undo", data={"mode": "full"}).status_code == 400
    assert S.redo_import(db, a, batch) == 2
    assert txn_count(db, 2) == before + 3
    # after restoring, it can be undone (and restored) again normally
    assert S.undo_import(db, a, batch, "full")["removed"] == 3
    assert S.redo_import(db, a, batch) == 3
    assert txn_count(db, 2) == before + 3


def test_restore_brings_back_rows_from_every_undo(db):
    """A database where the old code allowed a second undo of a partial batch: Restore
    now puts back the rows from both undos, not only the last one."""
    a = actor(db, BILAL)
    before = txn_count(db, 2)
    batch = _partial_undo(db, a)
    with db.write() as c:  # recreate the old state: the batch looked undoable again ...
        c.execute(T.import_batches.update().where(T.import_batches.c.id == batch).values(status="committed"))
        first_undo = c.execute(select(T.import_journal.c.at).where(T.import_journal.c.batch_id == batch,
                                                                   T.import_journal.c.op == "delete")).scalar()
        c.execute(T.import_journal.update().where(T.import_journal.c.batch_id == batch,   # ... a minute ago
                                                  T.import_journal.c.op == "delete")
                  .values(at=first_undo - timedelta(minutes=1)))
    assert S.undo_import(db, a, batch, "full")["removed"] == 1
    assert txn_count(db, 2) == before
    assert S.redo_import(db, a, batch) == 3
    assert txn_count(db, 2) == before + 3


def test_discarding_a_draft_imports_nothing(client, db):
    login(client, BILAL)
    before = txn_count(db, 2)
    draft = _draft_id(_upload(client, CSV))
    r = client.post(f"/import/{draft}/discard")
    assert r.headers["Location"].endswith("/import")
    assert "Import cancelled. Nothing was imported." in _flashes(client)
    assert client.get(f"/import/{draft}/review").status_code == 404
    assert txn_count(db, 2) == before


def test_spreadsheet_files_are_refused_with_advice(client):
    login(client, BILAL)
    r = _upload(client, "not really a spreadsheet", name="statement.xlsx")
    assert r.status_code == 302 and r.headers["Location"].endswith("/import")
    assert any("isn’t a CSV" in m for m in _flashes(client))


def test_future_date_and_refund_sign_rows_wait_for_a_decision(client, db):
    signup(client, opening_date=EARLY)
    body = ("Date,Description,Amount\n"
            "2026-11-10,Mega Mart,2500\n"
            "2026-12-20,Mega Mart future,1000\n"      # after today
            "2026-11-11,Refund Mega Mart,500\n")       # a refund that reads as money out
    draft = _draft_id(_upload(client, body))
    client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                              "sign": "positive_is_out"})
    page = client.get(f"/import/{draft}/review").get_data(as_text=True)
    assert "after today" in page and "looks like a refund" in page
    r = client.post(f"/import/{draft}/commit")
    assert r.headers["Location"].endswith(f"/import/{draft}/review")        # blocked
    client.post(f"/import/{draft}/row/3", data={"action": "import"})
    client.post(f"/import/{draft}/row/4", data={"action": "skip"})
    r = client.post(f"/import/{draft}/commit")
    assert "/import/batch/" in r.headers["Location"]
    days = sorted(t.posted_on for t in _snapshot_txns(db, _me(db)))
    assert days == [date(2026, 11, 10), date(2026, 12, 20)]


# ---------------------------------------------------------------------- 4. forecast, what-if --

def test_forecast_refuses_a_future_as_of_date_and_says_so(client):
    login(client, BILAL)
    page = client.get("/forecast?as_of=2099-01-01").get_data(as_text=True)
    assert "can’t be in the future" in page and "From 15 Nov 2026" in page
    page = client.get("/forecast?as_of=not-a-date").get_data(as_text=True)
    assert "was not valid" in page


@pytest.mark.parametrize("typed", ["0", "-5000"])
def test_forecast_refuses_zero_or_negative_monthly_spending(client, typed):
    login(client, BILAL)
    page = client.get(f"/forecast?monthly_spending={typed}").get_data(as_text=True)
    assert "must be more than zero" in page
    assert "Using your monthly spending figure" not in page


def test_limited_estimate_form_keeps_the_as_of_date(client):
    signup(client, opening_date=EARLY)
    add_txn(client, "Corner Shop", "500")
    page = client.get("/forecast?as_of=2026-11-10").get_data(as_text=True)
    assert "Limited estimate" in page
    assert '<input type="hidden" name="as_of" value="2026-11-10">' in page
    page = client.get("/forecast?as_of=2026-11-10&monthly_spending=20000").get_data(as_text=True)
    assert "as_of=2026-11-10" in re.search(r'href="([^"]*)">Go back to history-based figures', page).group(1)


def test_forecast_before_the_opening_date_renders_a_consistent_chart(client):
    """Bug 6, through the web page."""
    signup(client)  # opening date is AS_OF
    add_txn(client, "Corner Shop", "500")
    r = client.get("/forecast?as_of=2026-11-01")
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    asof_x = float(re.search(r'<line class="asof" x1="([-\d.]+)"', page).group(1))
    data = json.loads(re.search(r'<script[^>]*id="fc-data"[^>]*>(.*?)</script>', page, re.S).group(1)) \
        if 'id="fc-data"' in page else None
    assert asof_x == 0
    if data:
        assert data["points"][0]["x"] == 0


def test_forecast_explanation_inputs_add_up_with_what_ifs(app, db):
    """Bug 5, with the demo data and a scenario."""
    from app.engine import scenarios as SC
    from app.view_model import build_view
    a = actor(db, BILAL)
    with app.test_request_context(), db.read() as c:
        v = build_view(c, a, AS_OF, 30)
    ws = v.snap.workspace
    alt = SC.run(opening_balance=ws["opening_balance"], opening_date=ws["opening_date"], txns=v.snap.txns,
                 bills=v.snap.bills, as_of=AS_OF, horizon_days=30, assumptions=v.fc.assumption_set,
                 adjustments=[Adjustment("one_off", amount=-500000, on=AS_OF + timedelta(days=2), label="Trip")])
    for fc in (v.fc, alt):
        assert sum(parse_amount(i.value) for i in fc.closing.inputs) == fc.closing.value
    assert alt.closing.value - v.fc.closing.value == -500000


def _whatif(client):
    with client.session_transaction() as s:
        draft = next((v for k, v in s.items() if k.startswith("whatif-")), None)
    return json.loads(draft["adjustments"]) if draft else []


def test_what_if_add_remove_and_clear(client):
    login(client, BILAL)
    later = (AS_OF + timedelta(days=5)).isoformat()
    client.post("/whatif/add", data={"kind": "one_off", "amount": "2,000", "direction": "out", "on": later,
                                     "label": "Laptop repair"})
    client.post("/whatif/add", data={"kind": "add_recurring", "amount": "1500", "direction": "out", "on": later,
                                     "cadence": "weekly", "label": "Tuition"})
    adjs = _whatif(client)
    assert [x["kind"] for x in adjs] == ["one_off", "add_recurring"]
    assert adjs[0]["amount"] == -200000 and adjs[1]["cadence"] == "weekly"
    page = client.get("/whatif").get_data(as_text=True)
    assert "Laptop repair" in page and "Tuition" in page
    client.post("/whatif/remove/0")
    assert [x["kind"] for x in _whatif(client)] == ["add_recurring"]
    client.post("/whatif/remove/7")                       # out of range: ignored
    assert len(_whatif(client)) == 1
    client.post("/whatif/clear")
    assert _whatif(client) == []


@pytest.mark.parametrize("form, message", [
    ({"kind": "scale_category", "category_id": "dining", "percent": ""}, "whole number of percent"),
    ({"kind": "scale_category", "category_id": "dining", "percent": "ten"}, "whole number of percent"),
    ({"kind": "scale_category", "category_id": "dining", "percent": "500"}, "between -100% and +300%"),
    ({"kind": "one_off", "amount": "0", "direction": "out", "on": "2026-11-20"}, "greater than zero"),
    ({"kind": "add_recurring", "amount": "0.00", "direction": "in", "on": "2026-11-20"}, "greater than zero"),
    ({"kind": "change_bill", "amount": "0", "bill_id": "__first__"}, "greater than zero"),
    ({"kind": "cancel_bill"}, "Choose one of your active recurring bills"),
    ({"kind": "cancel_bill", "bill_id": "999999"}, "Choose one of your active recurring bills"),
    ({"kind": "change_bill", "amount": "100", "bill_id": ""}, "Choose one of your active recurring bills"),
    ({"kind": "mystery"}, "Choose what kind of change"),
])
def test_what_if_rejects_bad_input_with_a_friendly_message(client, db, form, message):
    login(client, BILAL)
    if form.get("bill_id") == "__first__":
        form = {**form, "bill_id": str(_active_bill(db, 2))}
    r = client.post("/whatif/add", data=form)
    assert r.status_code == 302
    shown = " ".join(_flashes(client))
    assert message in shown and "invalid literal" not in shown
    assert _whatif(client) == []


def _active_bill(db, ws):
    with db.read() as c:
        return c.execute(select(T.recurring_bills.c.id).where(T.recurring_bills.c.workspace_id == ws,
                                                              T.recurring_bills.c.active)).scalar()


def test_what_if_bill_change_needs_a_bill_to_exist(client):
    signup(client)
    client.post("/whatif/add", data={"kind": "cancel_bill"})
    assert any("no active recurring bills" in m for m in _flashes(client))


def test_what_if_bill_changes_accept_an_active_bill(client, db):
    login(client, BILAL)
    bill = _active_bill(db, 2)
    client.post("/whatif/add", data={"kind": "change_bill", "bill_id": str(bill), "amount": "1234"})
    client.post("/whatif/add", data={"kind": "cancel_bill", "bill_id": str(bill)})
    client.post("/whatif/add", data={"kind": "scale_category", "category_id": "dining", "percent": "-20%"})
    adjs = _whatif(client)
    assert [x["kind"] for x in adjs] == ["change_bill", "cancel_bill", "scale_category"]
    assert adjs[2]["percent"] == -20


def test_what_if_cannot_name_another_workspaces_bill(client, db):
    login(client, AYESHA)
    client.post("/whatif/add", data={"kind": "cancel_bill", "bill_id": str(_active_bill(db, 2))})
    assert any("Choose one of your active recurring bills" in m for m in _flashes(client))


# --------------------------------------------------------- 5. bills, budgets, coach, charts --

def test_bill_search_matches_hyphenated_payees(client):
    """Bug 9: 'Al-Noor' did not find 'Al-Noor Grocers'."""
    login(client, BILAL)
    form = {"name": "Weekly groceries", "payee": "Al-Noor Grocers", "amount": "3000", "direction": "out",
            "cadence": "weekly", "anchor_date": AS_OF.isoformat(), "category_id": "groceries", "tolerance_pct": "10"}
    assert client.post("/bills/new", data=form).status_code == 302
    for q in ("Al-Noor", "al noor", "AL-NOOR GROCERS", "noor", "Weekly"):
        assert "Weekly groceries" in client.get("/bills", query_string={"q": q}).get_data(as_text=True), q
    assert "Weekly groceries" not in client.get("/bills", query_string={"q": "zzz"}).get_data(as_text=True)
    assert client.get("/bills", query_string={"q": "---"}).status_code == 200


def test_stale_bill_and_budget_edits_are_conflicts(client, db):
    login(client, BILAL)
    bill = _bill_named(db, _bill_name(db, 2))
    form = {"name": bill.name, "payee": bill.payee, "amount": "999", "direction": "out", "cadence": bill.cadence,
            "anchor_date": bill.anchor_date.isoformat(), "category_id": bill.category_id,
            "tolerance_pct": str(bill.tolerance_pct), "version": bill.version}
    assert client.post(f"/bills/{bill.id}/edit", data=form).status_code == 302
    assert client.post(f"/bills/{bill.id}/edit", data={**form, "amount": "1"}).status_code == 409
    assert client.post(f"/bills/{bill.id}/toggle", data={"active": "0", "version": bill.version}).status_code == 409
    assert _bill_named(db, bill.name).amount == -99900

    with db.read() as c:
        budget = c.execute(select(T.budgets).where(T.budgets.c.workspace_id == 2)).first()
    data = {"category_id": budget.category_id, "monthly_limit": "5000", "version": budget.version}
    assert client.post("/budgets", data=data).status_code == 302
    assert client.post("/budgets", data={**data, "monthly_limit": "6000"}).status_code == 409


def _bill_name(db, ws):
    with db.read() as c:
        return c.execute(select(T.recurring_bills.c.name).where(T.recurring_bills.c.workspace_id == ws)).scalar()


def test_budget_can_be_removed(client, db):
    login(client, BILAL)
    client.post("/budgets", data={"category_id": "education", "monthly_limit": "9000"})
    r = client.post("/budgets/education/delete")
    assert r.status_code == 302
    with db.read() as c:
        assert c.execute(select(T.budgets).where(T.budgets.c.workspace_id == 2,
                                                 T.budgets.c.category_id == "education")).first() is None
    assert "education" not in re.findall(r'id="b-([a-z_]+)"', client.get("/budgets").get_data(as_text=True))


def test_summary_only_coach_gets_no_link_to_transactions_they_cannot_open(client, app, db):
    """Bug 8: the over-budget message linked a summary-only coach to a 403 page."""
    bilal = actor(db, BILAL)
    with db.read() as c:
        version = c.execute(select(T.budgets.c.version).where(T.budgets.c.workspace_id == 2,
                                                              T.budgets.c.category_id == "groceries")).scalar()
    S.set_budget(db, bilal, "groceries", "1", version)       # certainly over budget
    link = "/transactions?category=groceries"
    login(client, BILAL)
    assert link in client.get("/budgets").get_data(as_text=True)

    coach = app.test_client()
    login(coach, COACH)
    assert actor(db, COACH).scope == "summary"
    page = coach.get("/budgets").get_data(as_text=True)
    assert "spent more than this budget" in page and link not in page
    S.set_sharing(db, bilal, "full")
    assert link in coach.get("/budgets").get_data(as_text=True)


def _seeded_grant_time(db):
    with db.read() as c:
        return c.execute(select(func.max(T.sharing_grants.c.granted_at))).scalar()


def test_coach_sees_the_latest_sharing_choice_within_the_same_second(db, monkeypatch):
    """Bug 7: two sharing changes in one second tied on granted_at; the revoked one could win."""
    import app.services.accounts as accounts
    monkeypatch.setattr(accounts, "now", lambda: _seeded_grant_time(db))  # every change in one second
    bilal = actor(db, BILAL)
    for scope in ("full", None, "summary", None, "full"):
        S.set_sharing(db, bilal, scope)
    with db.read() as c:
        rows = {r["workspace"]["id"]: r["grant"] for r in S.coach_clients(c, COACH)}
    assert rows[2]["scope"] == "full" and rows[2]["revoked_at"] is None
    S.set_sharing(db, bilal, None)
    with db.read() as c:
        rows = {r["workspace"]["id"]: r["grant"] for r in S.coach_clients(c, COACH)}
    assert rows[2]["revoked_at"] is not None


def test_coach_page_shows_current_sharing_after_rapid_changes(client, db, monkeypatch):
    import app.services.accounts as accounts
    frozen = _seeded_grant_time(db)
    monkeypatch.setattr(accounts, "now", lambda: frozen)
    bilal = actor(db, BILAL)
    S.set_sharing(db, bilal, None)
    S.set_sharing(db, bilal, "full")
    login(client, COACH)
    page = client.get("/coach").get_data(as_text=True)
    assert "Not shared with you" not in page


# ================================================================================================
# UI polish round: the three functional UX fixes, and the page structure the polish relies on
# ================================================================================================

from urllib.parse import urlencode  # noqa: E402

from app.charts.bars import budget_bar_svg  # noqa: E402
from app.engine.budgets import budget_status  # noqa: E402
from app.engine.models import Budget  # noqa: E402


def _month_options(page):
    select = re.search(r'<select id="fmonth".*?</select>', page, re.S).group(0)
    return re.findall(r'<option value="(\d{4}-\d{2})"', select)


def test_month_filter_lists_every_month_that_has_data(client, db):
    """Gap 1: only the last 7 months were offered, so older data could not be filtered."""
    login(client, AYESHA)
    a = actor(db, AYESHA)
    S.add_transaction(db, a, {"posted_on": "2025-01-20", "amount": "250", "payee": "Old Bookshop",
                              "direction": "out", "category_id": "education"}, AS_OF)
    page = client.get("/transactions").get_data(as_text=True)
    months = _month_options(page)
    assert "2025-01" in months                                   # older than 7 months, but has data
    assert months[:7] == ["2026-11", "2026-10", "2026-09", "2026-08", "2026-07", "2026-06", "2026-05"]
    assert months == sorted(months, reverse=True) and len(months) == len(set(months))
    filtered = client.get("/transactions?month=2025-01").get_data(as_text=True)
    assert "Old Bookshop" in filtered and 'value="2025-01" selected' in filtered


def test_month_filter_needs_permission_to_see_details(db):
    with db.read() as c, pytest.raises(S.Forbidden):
        S.transaction_months(c, actor(db, COACH))


def _edit_link(page, txn_id):
    return re.search(rf'href="(/transactions/{txn_id}/edit\?next=[^"]+)"', page).group(1).replace("&amp;", "&")


def test_editing_from_a_filtered_page_returns_to_that_page(client, db):
    """Gap 2: after Edit or Delete you were sent back to page 1 with no filters."""
    login(client, AYESHA)
    view = "/transactions?" + urlencode({"category": "groceries", "page": "2"})
    page = client.get(view).get_data(as_text=True)
    txn_id = int(re.search(r'id="t-(\d+)"', page).group(1))
    edit = client.get(_edit_link(page, txn_id)).get_data(as_text=True)
    edit = edit[edit.index('<main'):]                              # not the top bar's own "next"
    next_value = re.search(r'name="next" value="([^"]+)"', edit).group(1).replace("&amp;", "&")
    assert next_value.startswith(view) and next_value.endswith(f"#t-{txn_id}")
    cancel = re.search(r'href="([^"]+)">Cancel</a>', edit).group(1).replace("&amp;", "&")
    assert cancel == next_value

    row = _txn(db, txn_id)
    form = {"posted_on": row.posted_on.isoformat(), "amount": "432", "direction": "out", "payee": row.payee,
            "category_id": row.category_id, "version": row.version, "next": next_value}
    r = client.post(f"/transactions/{txn_id}/edit", data=form)
    assert r.status_code == 302 and r.headers["Location"] == next_value

    delete_next = re.findall(r'name="next" value="([^"]+)"', edit)[-1].replace("&amp;", "&")
    assert delete_next == view                                      # no anchor: the row is gone
    r = client.post(f"/transactions/{txn_id}/delete", data={"version": row.version + 1, "next": delete_next})
    assert r.status_code == 302 and r.headers["Location"] == delete_next
    assert _txn(db, txn_id) is None


def test_edit_never_redirects_off_site(client, db):
    login(client, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1)).first()
    page = client.get(f"/transactions/{t.id}/edit?next=https://evil.example/").get_data(as_text=True)
    form_area = page[page.index('<main'):]
    assert "evil.example" not in form_area
    assert re.search(r'href="([^"]+)">Cancel</a>', form_area).group(1) == "/transactions"
    r = client.post(f"/transactions/{t.id}/edit", data={
        "posted_on": t.posted_on.isoformat(), "amount": "10", "direction": "out", "payee": t.payee,
        "category_id": t.category_id, "version": t.version, "next": "//evil.example/x"})
    assert r.headers["Location"].endswith("/transactions")


def test_invalid_new_budget_keeps_the_input_at_the_form(client, db):
    """Gap 3: a bad limit redirected to a #b-<category> anchor that did not exist and lost the input."""
    login(client, BILAL)
    r = client.post("/budgets", data={"form": "new", "category_id": "education", "monthly_limit": "lots"})
    page = r.get_data(as_text=True)
    assert r.status_code == 400
    new_form = page[page.index('id="new-b"'):]
    assert "The budget was not created" in new_form and 'role="alert"' in new_form
    assert '<option value="education" selected>' in new_form
    assert _input_value(new_form, "nb-lim") == "lots"
    assert 'id="nb-lim-err"' in new_form and 'aria-invalid="true"' in new_form
    with db.read() as c:
        assert c.execute(select(T.budgets).where(T.budgets.c.workspace_id == 2,
                                                 T.budgets.c.category_id == "education")).first() is None
    # a valid one still goes through
    r = client.post("/budgets", data={"form": "new", "category_id": "education", "monthly_limit": "9000"})
    assert r.status_code == 302


def test_editing_an_existing_budget_still_reopens_its_row(client):
    login(client, BILAL)
    r = client.post("/budgets", data={"category_id": "dining", "monthly_limit": "-5"})
    assert r.status_code == 302 and r.headers["Location"].endswith("edit=dining#b-dining")


# ----------------------------------------------------------------------------- chrome & copy --

def test_top_bar_is_calm_and_the_lens_switch_still_works(client, db):
    login(client, BILAL)
    page = client.get("/").get_data(as_text=True)
    topbar = page[page.index('<header class="topbar">'):page.index("</header>")]
    assert "Household manager" not in topbar and ">Detail level<" not in topbar
    assert 'aria-label="Detail level"' in topbar and "Read-only" not in topbar
    for lens in ("summary", "standard", "detailed"):
        assert f'name="lens" value="{lens}"' in topbar
    client.post("/prefs", data={"lens": "detailed", "next": "/"})
    assert 'value="detailed" aria-pressed="true"' in client.get("/").get_data(as_text=True)


def test_coach_sees_a_read_only_chip(client):
    login(client, COACH)
    page = client.get("/").get_data(as_text=True)
    assert "Shared · Read-only" in page[page.index('<header class="topbar">'):page.index("</header>")]


def test_footer_is_one_short_line_and_full_notes_stay_on_help(client):
    login(client, AYESHA)
    page = client.get("/").get_data(as_text=True)
    footer = re.search(r'<footer class="footer">(.*?)</footer>', page, re.S).group(1)
    assert "Synthetic demo data · Not bank-connected or financial advice" in " ".join(footer.split())
    assert "How the numbers work" in footer
    sidebar = page[page.index('<aside class="sidebar">'):page.index("</aside>")]
    assert "Not financial advice" not in sidebar and "Not connected to any bank" not in sidebar
    help_page = client.get("/help").get_data(as_text=True)
    assert "never asks for bank passwords" in help_page and "does not give financial or investment advice" in help_page


def test_real_account_footer_has_no_demo_wording(client):
    signup(client)
    footer = re.search(r'<footer class="footer">(.*?)</footer>', client.get("/").get_data(as_text=True), re.S).group(1)
    assert "Synthetic" not in footer and "Not bank-connected or financial advice" in " ".join(footer.split())


def test_storage_simulation_sits_in_a_closed_testing_section(client):
    login(client, BILAL)
    page = client.get("/settings").get_data(as_text=True)
    section = re.search(r'<details class="card settings-section testing" id="storage"\s*>', page)
    assert section, "closed by default"
    assert page.index('id="storage"') > page.index('id="data"')     # at the bottom
    assert "Simulate a storage failure" in page and "Testing &amp; error recovery" in page
    client.post("/settings/storage", data={"simulate": "1"})
    page = client.get("/settings").get_data(as_text=True)
    assert re.search(r'<details class="card settings-section testing" id="storage" open>', page)
    assert "Turn the storage-failure simulation off" in page
    client.post("/settings/storage", data={"simulate": "0"})


# ----------------------------------------------------------------------------- dashboard --

def test_dashboard_lists_recent_transactions_for_people_who_may_see_them(client, app):
    login(client, AYESHA)
    for lens in ("summary", "standard", "detailed"):
        client.post("/prefs", data={"lens": lens})
        page = client.get("/").get_data(as_text=True)
        card = page[page.index('id="rt-h"'):]
        card = card[:card.index("</section>")]
        rows = re.findall(r"<tr>\s*<td class=\"txn-date\">", card)
        assert 5 <= len(rows) <= 7, lens
        assert "All transactions" in card and 'class="cat-dot' in card
    coach = app.test_client()
    login(coach, COACH)                                            # summaries only
    assert "Recent transactions" not in coach.get("/").get_data(as_text=True)


def test_recent_transactions_are_newest_first(client, db):
    login(client, AYESHA)
    add_txn(client, "Newest Payee Today")
    page = client.get("/").get_data(as_text=True)
    card = page[page.index('id="rt-h"'):]
    assert re.findall(r'<span class="txn-payee">([^<]+)</span>', card)[0] == "Newest Payee Today"


def test_setup_checklist_is_full_when_empty_and_folds_away_once_started(client):
    signup(client)
    page = client.get("/").get_data(as_text=True)
    assert "Get started" in page and "0 of 4 done" in page and 'class="setup-bar"' not in page
    add_txn(client, "First Purchase")
    page = client.get("/").get_data(as_text=True)
    assert re.search(r'<details class="setup-bar">', page)          # closed, one line
    assert "Setup checklist" in page and "(1 of 4 done)" in page
    assert page.index('class="setup-bar"') < page.index('aria-labelledby="key-h"')
    assert "Add a recurring item" in page                           # the steps are still there inside


# ------------------------------------------------------------ transactions, budgets, goals --

def test_category_control_works_without_javascript(client, db):
    login(client, AYESHA)
    page = client.get("/transactions").get_data(as_text=True)
    form = re.search(r'<form class="cat-form"[^>]*data-autosave>(.*?)</form>', page, re.S).group(1)
    assert '<select id="c-' in form and 'type="submit">Save' in form and 'class="cat-dot' in form


def test_budgets_show_the_forecast_badge_once_in_the_header(client):
    login(client, BILAL)
    page = client.get("/budgets").get_data(as_text=True)
    ledger = page[page.index('class="ledger"'):page.index('id="new-b"') if 'id="new-b"' in page else None]
    head = ledger[:ledger.index('class="ledger-row"')]
    body = ledger[ledger.index('class="ledger-row"'):]
    assert "kind-mixed" in head
    rows = body.count('data-label="Forecast"')
    assert rows and body.count("kind-mixed") < rows                 # not repeated in every row
    assert body.count("(actual + forecast)") == rows                 # still said to screen readers
    for title in ("How “spent” is worked out", "How the forecast is worked out", "Change the limit"):
        assert title in body
    assert body.count('class="ledger-tools"') == rows


def test_goal_progress_uses_the_shared_accessible_bar(client):
    login(client, AYESHA)
    page = client.get("/goals").get_data(as_text=True)
    assert "<progress" not in page
    bars = re.findall(r'<div class="progress[^"]*" role="progressbar"[^>]*>', page, re.S)
    assert bars
    for bar in bars:
        assert 'aria-valuemin="0"' in bar and 'aria-valuemax="100"' in bar
        assert 0 <= int(re.search(r'aria-valuenow="(\d+)"', bar).group(1)) <= 100


def test_confirmations_use_a_dialog_but_still_submit_without_javascript(client):
    login(client, AYESHA)
    page = client.get("/goals").get_data(as_text=True)
    assert '<dialog class="confirm-dialog" id="confirm-dialog"' in page
    assert re.search(r'<form method="post" action="/goals/\d+/delete" data-confirm=', page)  # a normal POST form


def test_what_if_forms_are_all_present_for_no_javascript_tabs(client):
    login(client, BILAL)
    page = client.get("/whatif").get_data(as_text=True)
    labels = re.findall(r'class="change-form" id="wf-[a-z]+" data-tab-label="([^"]+)"', page)
    assert labels == ["Cancel bill", "Adjust category", "One-off", "New recurring"]
    assert " hidden" not in re.search(r'<div class="change-forms".*?<section', page, re.S).group(0).split(">")[0]


# --------------------------------------------------------------------------------- charts --

def _status(spent, limit, today_spend=None):
    txns = [Txn(None, date(2026, 11, 3), -spent, "Shop", category_id="dining")]
    if today_spend:
        txns.append(Txn(None, AS_OF, -today_spend, "Shop", category_id="dining"))
    return budget_status(Budget(1, "dining", limit), txns, [], variable_assumptions(txns, [], AS_OF), AS_OF)


def test_slim_budget_bar_keeps_every_encoding():
    svg = budget_bar_svg(_status(900_000, 500_000), "x")
    assert 'viewBox="0 0 400 12"' in svg
    assert 'class="overflow"' in svg and "Over budget" in svg and 'class="limit"' in svg
    assert 'class="fill status-over"' in svg and 'role="img"' in svg


def _with_projection(s, value, status):
    """Pin the month-end forecast (and the status budget_status would give it) for a bar test."""
    from dataclasses import replace
    return replace(s, projected=replace(s.projected, value=value), status=status)


def _rect_width(svg, cls):
    m = re.search(rf'<rect class="{cls}"[^>]* width="([\d.]+)"', svg)
    return float(m.group(1)) if m else None


def test_the_full_bar_is_always_the_limit():
    half = budget_bar_svg(_with_projection(_status(250_000, 500_000), 250_000, "ok"), "h")
    assert _rect_width(half, "fill status-ok") == 200.0            # half the limit spent = half the bar
    assert 'class="projected' not in half and 'class="overflow"' not in half
    assert '<line class="limit" x1="399"' in half                  # the limit is the end of the bar
    assert "Rs 2,500 left" in half and "(50%)" in half


def test_projection_is_a_band_inside_the_bar_and_never_past_it():
    s = _with_projection(_status(100_000, 500_000), 300_000, "ok")
    svg = budget_bar_svg(s, "p")
    assert _rect_width(svg, "fill status-ok") == 80.0
    assert _rect_width(svg, "projected status-ok") == 240.0       # Rs 3,000 of Rs 5,000
    beyond = budget_bar_svg(_with_projection(_status(100_000, 500_000), 50_000_000, "heading_over"), "b")
    assert _rect_width(beyond, "projected status-heading_over") == 400.0
    for x, w in re.findall(r'x="([\d.]+)" y="0" width="([\d.]+)"', beyond):
        assert float(x) + float(w) <= 400                          # nothing is drawn past the limit
    assert "Forecast for the month Rs 500,000, Rs 495,000 over the limit" in beyond
    assert "Likely to go over" in beyond and "stroke-dasharray" not in beyond


def test_80_percent_used_turns_the_fill_amber():
    svg = budget_bar_svg(_with_projection(_status(425_000, 500_000), 425_000, "watch"), "w")
    assert 'class="fill status-watch"' in svg and "Over 80% used" in svg


def test_over_budget_fills_the_whole_bar_with_a_hatch_and_says_by_how_much():
    svg = budget_bar_svg(_status(900_000, 500_000), "o")
    assert _rect_width(svg, "fill status-over") == 400.0
    assert re.search(r'<rect class="overflow" x="0" y="0" width="400"[^>]*fill="url\(#o-over\)"', svg)
    assert "over by Rs 4,000" in svg and "Over budget" in svg and 'class="limit"' in svg
    assert 'role="img"' in svg and 'class="projected' not in svg


def test_dashboard_and_budgets_explain_the_bars_in_words(client):
    login(client, BILAL)
    client.post("/prefs", data={"lens": "standard"})
    dash = client.get("/").get_data(as_text=True)
    assert "Monthly spending against your limits" in dash and "dashed: forecast" not in dash
    rows = re.findall(r'<div class="budget-row">.*?</p>', dash, re.S)
    assert rows and all(re.search(r"</strong> left</span>|class=\"text-over\">Rs [\d,]+ over", r) for r in rows)
    page = client.get("/budgets").get_data(as_text=True)
    legend = re.search(r'<p class="mb-1 legend-strip".*?</p>', page, re.S).group(0)
    assert "A full bar is the whole limit" in legend
    assert all(word in legend for word in ("Spent", "Projected", "Over limit")) and "url(#legend-over)" in legend


def test_chart_data_has_tooltip_fields_and_keeps_the_spoken_text(client):
    login(client, BILAL)
    page = client.get("/forecast").get_data(as_text=True)
    data = json.loads(re.search(r'data-points="([^"]+)"', page).group(1).replace("&#34;", '"').replace("&quot;", '"'))
    actual = next(p for p in data["points"] if p["k"] == "Actual")
    forecast = next(p for p in data["points"] if p["k"] == "Forecast")
    assert actual["t"].startswith(actual["d"]) and actual["v"] in actual["t"]
    worst, best = forecast["r"].split(" to ")
    assert f"between {worst} and {best}" in forecast["t"] and isinstance(forecast["e"], list)
    assert 'aria-live="polite"' in page and 'class="zero"' in page and "<desc" in page


# ---------------------------------------------------------------- real merchants --

REAL_MERCHANTS = {"Zong": "phone_internet", "Netflix": "subscriptions", "YouTube Premium": "subscriptions",
                  "Foodpanda": "dining", "Daraz": "shopping", "inDrive": "transport"}


def test_demo_data_uses_real_merchants_in_the_right_categories(db):
    with db.read() as c:
        rows = c.execute(select(T.transactions.c.payee, T.transactions.c.category_id)).all()
    payees = {p for p, _ in rows}
    for old in ("Zing Mobile", "StreamFlix", "NetZone Broadband", "QuickBite Delivery", "RideNow", "PetroOne",
                "Bazaar Online", "Mega Mart", "Style Hub", "Pharma Plus", "City Clinic", "FitZone Gym",
                "Hope Foundation", "Metro Power Co.", "GasLine Utility"):
        assert old not in payees, old
    for name, cat in REAL_MERCHANTS.items():
        seen = {c for p, c in rows if p == name}
        assert seen == {cat}, (name, seen)
    for kept in ("Book Bazaar", "Book Bazaar Cafe", "Al-Noor Grocers", "Sabzi Mandi", "Campus Cafeteria"):
        assert kept in payees, kept


@pytest.mark.parametrize("payee,category", list(REAL_MERCHANTS.items()))
def test_a_new_budget_auto_categorises_real_merchants(client, db, payee, category):
    signup(client)
    assert add_txn(client, payee).status_code == 302
    with db.read() as c:
        got = c.execute(select(T.transactions.c.category_id).where(T.transactions.c.payee == payee)
                        .order_by(T.transactions.c.id.desc())).scalars().first()
    assert got == category


def test_imported_real_merchant_names_are_categorised(db):
    b = actor(db, BILAL)
    rows = {"ZONG 4G BUNDLE": "phone_internet", "NETFLIX.COM": "subscriptions",
            "Foodpanda Order #88231": "dining", "DARAZ.PK purchase": "shopping",
            "inDrive ride 7781": "transport", "YouTube Premium": "subscriptions"}
    lines = [f"2026-11-1{i},{d},{900 + i}" for i, d in enumerate(rows)]
    text = "\n".join(["Date,Description,Amount", *lines]) + "\n"
    batch = import_csv(db, b, text)
    with db.read() as c:
        got = dict(c.execute(select(T.transactions.c.description, T.transactions.c.category_id)
                             .where(T.transactions.c.import_batch_id == batch)).all())
    assert got == rows


# --------------------------------------------------------------------------- layout polish --

def _section(page, start, end_marker):
    i = page.index(start)
    return page[i:page.index(end_marker, i)]


def test_import_row_without_an_amount_has_no_double_dot_and_one_button_row(client, db):
    signup(client, opening_date=EARLY)
    draft = _draft_id(_upload(client, "Date,Description,Amount\n2026-11-03,Broken row,abc\n"))
    client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                              "sign": "positive_is_out"})
    page = client.get(f"/import/{draft}/review").get_data(as_text=True)
    line = re.search(r"Will import as:.*?</p>", page, re.S).group(0)
    assert not re.search(r"·\s*·", line), line
    # Save fix and Skip sit in one row; Skip still posts the decision form (no JavaScript needed)
    actions = re.search(r'<div class="actions"><button class="secondary" type="submit">Save fix.*?</div>', page, re.S).group(0)
    assert 'form="dec-2" name="action" value="skip"' in actions
    decide = re.search(r'<form method="post" action="/import/\d+/row/2" id="dec-2"[^>]*>(.*?)</form>', page, re.S)
    assert decide and 'name="filter"' in decide.group(1) and "Skip this row" not in decide.group(1)
    assert page.count("Skip this row") == 1
    r = client.post(f"/import/{draft}/row/2", data={"action": "skip", "filter": "all"})
    assert r.status_code == 302


def test_import_row_with_an_amount_keeps_its_own_skip_button(client, db):
    signup(client, opening_date=EARLY)
    draft = _draft_id(_upload(client, "Date,Description,Amount\n2026-11-03,Corner Shop,500\n"))
    client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                              "sign": "positive_is_out"})
    page = client.get(f"/import/{draft}/review?filter=all").get_data(as_text=True)
    line = re.search(r"Will import as:.*?</p>", page, re.S).group(0)
    assert "Rs 500" in line and not re.search(r"·\s*·", line)
    assert re.search(r'id="dec-2" class="actions">.*?value="skip"', page, re.S)


@pytest.mark.parametrize("profile", [AYESHA, BILAL, SANA, COACH])
@pytest.mark.parametrize("lens", ["standard", "detailed"])
def test_dashboard_is_two_independent_columns(client, profile, lens):
    login(client, profile)
    client.post("/prefs", data={"lens": lens, "next": "/"})
    page = client.get("/").get_data(as_text=True)
    assert page.count('class="cols-main dash-grid"') == 1 and page.count('class="stack dash-col"') == 2
    grid = page[page.index('class="cols-main dash-grid"'):]
    left, right = grid.split('class="stack dash-col"')[1:3]
    assert 'class="card dash-balance"' in left and 'class="card dash-budgets"' in left
    assert 'class="card dash-attention"' in right and 'class="card dash-upcoming"' in right
    assert "dash-attention" not in left and "dash-budgets" not in right
    assert left.index("dash-balance") < left.index("dash-budgets")
    if lens == "detailed":                                  # the full-width tables come after the columns
        assert page.index('aria-labelledby="var-h"') > page.index('class="card dash-upcoming"')


def test_summary_dashboard_keeps_its_simple_layout_and_tight_note(client):
    login(client, BILAL)
    client.post("/prefs", data={"lens": "summary", "next": "/"})
    page = client.get("/").get_data(as_text=True)
    assert "dash-grid" not in page and 'aria-labelledby="att-h"' in page
    assert "After bills, due income &amp; planned savings" in page


def test_new_budget_shows_a_single_figure(client):
    signup(client)
    page = client.get("/").get_data(as_text=True)
    figures = _section(page, '<section class="figures"', "</section>")
    assert figures.count('class="stat ') == 1 and "Balance today" in figures


def test_what_if_chart_sits_under_the_builder_in_the_left_column(client):
    login(client, BILAL)
    client.post("/whatif/add", data={"kind": "cancel_bill", "bill_id": _first_bill_id(client)})
    page = client.get("/whatif").get_data(as_text=True)
    cols = page[page.index('<div class="cols-main">'):]
    left = cols[:cols.index('id="result"')]
    assert left.startswith('<div class="cols-main">\n<div class="stack">')
    assert 'aria-labelledby="add-h"' in left and 'aria-labelledby="cmp-h"' in left
    assert left.index("add-h") < left.index("cmp-h")
    assert re.search(r'<div class="change-forms".*?<section', page, re.S)   # forms still all present


def _first_bill_id(client):
    page = client.get("/whatif").get_data(as_text=True)
    return re.search(r'<select id="wb" name="bill_id"><option value="(\d+)"', page).group(1)


def test_goal_figures_use_their_own_two_column_block(client):
    login(client, AYESHA)
    page = client.get("/goals").get_data(as_text=True)
    assert page.count('<div class="goal-stats">') == 2
    assert '<div class="cols-2 cols-even">' in page and "mt-2 mb-0 cols-2" not in page


def test_forecast_assumptions_are_followed_by_a_separated_figure(client):
    login(client, BILAL)
    page = client.get("/forecast").get_data(as_text=True)
    assert re.search(r'<ul class="assumptions">.*?</ul>\s*<div class="stat stat-md', page, re.S)


def test_bill_actions_are_grouped_for_phone_tables(client):
    login(client, BILAL)
    page = client.get("/bills").get_data(as_text=True)
    cells = re.findall(r'<td class="nowrap" data-label="Actions">\s*<div class="cell-actions">(.*?)</div>', page, re.S)
    assert cells and all("Edit" in c and ("Pause" in c or "Resume" in c) for c in cells)


def test_layout_css_rules_for_the_polish_pass():
    css = {n: (Path(__file__).resolve().parents[2] / "frontend/static/css" / f"{n}.css").read_text(encoding="utf-8")
           for n in ("components", "layout", "pages")}
    assert ".stat .explain { margin-top: .6rem; padding-top: 0; }" in css["components"]
    assert "margin-top: auto; padding-top: .5rem" not in css["components"]
    assert "grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: start;" in css["components"]
    assert ".figures:has(> .stat:only-child)" in css["components"]
    assert ".row-fields > .field > :is(input, select, textarea) { margin-top: auto; }" in css["components"]
    assert "overflow-x: hidden" in css["layout"] and "grid-template-columns: minmax(0, 1fr); min-width: 0;" in css["layout"]
    assert "summary::before" not in css["pages"].split(".ledger-tools", 1)[1].split("/* ---", 1)[0]
    assert ".change-list li > span:first-child { flex: 1 1 8rem; min-width: 0; }" in css["pages"]
    # Narrow screens stack the columns in page order: no display: contents and no CSS order,
    # so the visual order and the Tab order are the same (WCAG 2.4.3).
    assert ".dash-grid, .dash-grid > .dash-col { display: flex; flex-direction: column; align-items: stretch; gap: 1.5rem; }" in css["pages"]
    dash = css["pages"].split("dashboard: two independent columns", 1)[1]
    assert "display: contents" not in dash and not re.search(r"\border\s*:", dash)


# ------------------------------------------------------------- edge cases found in deep testing --

def _conflict_table(page):
    """The comparison table of a 409 page, without the rest of the layout."""
    return page[page.index("Compare the two versions"):page.index("</table>")]


def _no_raw_values(table):
    for raw in ("amount_abs", "amount abs", ">None<", ">True<", ">False<", "_id<", "posted_on", "delete<", "link<"):
        assert raw not in table, raw


def test_stale_transaction_edit_conflict_shows_readable_fields(client, db):
    login(client, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1)).first()
    form = {"posted_on": t.posted_on.isoformat(), "amount": "123", "direction": "out", "payee": "Edited",
            "category_id": "auto", "version": t.version}
    assert client.post(f"/transactions/{t.id}/edit", data=form).status_code == 302
    r = client.post(f"/transactions/{t.id}/edit", data={**form, "payee": "Stale", "note": ""})
    assert r.status_code == 409
    table = _conflict_table(r.get_data(as_text=True))
    _no_raw_values(table)
    for label in (">Date<", ">Amount<", ">Payee<", ">Description<", ">Category<", ">Note<"):
        assert label in table, label
    assert "-Rs 123" in table and "<td>—</td>" in table                         # empty note shows a dash
    assert re.search(r"\d{1,2} [A-Z][a-z]{2} \d{4}", table)                      # a human date


def test_stale_transaction_delete_conflict_says_what_was_attempted(client, db):
    login(client, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1)).first()
    form = {"posted_on": t.posted_on.isoformat(), "amount": "123", "direction": "out", "payee": "Edited",
            "category_id": "dining", "version": t.version}
    client.post(f"/transactions/{t.id}/edit", data=form)
    r = client.post(f"/transactions/{t.id}/delete", data={"version": t.version})
    assert r.status_code == 409
    page = r.get_data(as_text=True)
    assert "You tried to delete this transaction" in page and "Nothing was deleted" in page
    table = _conflict_table(page)
    _no_raw_values(table)
    assert ">Action<" in table and "Delete this item" in table


def test_stale_bill_toggle_and_payment_conflicts_are_readable(client, db):
    login(client, BILAL)
    bill = _bill_named(db, _bill_name(db, 2))
    assert client.post(f"/bills/{bill.id}/toggle", data={"active": "0", "version": bill.version}).status_code == 302
    r = client.post(f"/bills/{bill.id}/toggle", data={"active": "1", "version": bill.version})   # stale
    assert r.status_code == 409
    table = _conflict_table(r.get_data(as_text=True))
    _no_raw_values(table)
    assert re.search(r">Status</th><td>Paused</td><td>Active</td>", table)

    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 2)).first()
    r = client.post(f"/bills/{bill.id}/confirm", data={"occurrence": AS_OF.isoformat(), "txn_id": t.id,
                                                      "version": t.version + 5})
    assert r.status_code == 409
    table = _conflict_table(r.get_data(as_text=True))
    _no_raw_values(table)
    assert "Mark bill as paid" in table


def test_update_conflict_reports_only_the_persons_fields(db):
    a = actor(db, AYESHA)
    with db.read() as c:
        t = c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 1)).first()
    form = {"posted_on": t.posted_on.isoformat(), "amount": "50", "direction": "out", "payee": "X", "category_id": "dining"}
    with pytest.raises(S.EditConflict) as e:
        S.update_transaction(db, a, t.id, form, t.version + 9, AS_OF)
    assert set(e.value.attempted) == {"posted_on", "amount", "payee", "description", "category_id", "note"}


def _one_row_import(client, rows):
    draft = _draft_id(_upload(client, "Date,Description,Amount\n" + rows))
    client.post(f"/import/{draft}/map", data={"col_date": "0", "col_description": "1", "col_amount": "2",
                                              "sign": "positive_is_out"})
    return draft


def test_import_result_and_undo_use_singular_wording(client, db):
    signup(client, opening_date=EARLY)
    draft = _one_row_import(client, "2026-11-03,Corner Shop,500\n2026-11-04,,\n")
    client.post(f"/import/{draft}/row/3", data={"action": "skip", "filter": "all"})
    r = client.post(f"/import/{draft}/commit")
    batch = int(re.search(r"/import/batch/(\d+)", r.headers["Location"]).group(1))
    page = client.get(f"/import/batch/{batch}").get_data(as_text=True)
    assert "<strong>1</strong> transaction imported" in page and "<strong>1</strong> row skipped" in page
    assert "transactions imported" not in page and "rows skipped" not in page
    cell = re.search(r'<th scope="row">3</th><td><code>(.*?)</code></td>', page).group(1)
    assert cell == "2026-11-04" and not cell.endswith("|")                  # empty cells are left out
    undo = client.get(f"/import/batch/{batch}/undo").get_data(as_text=True)
    assert "<strong>1</strong> imported transaction is unchanged" in undo


def test_import_result_keeps_plural_wording_for_several(client, db):
    signup(client, opening_date=EARLY)
    draft = _one_row_import(client, "2026-11-03,Corner Shop,500\n2026-11-04,Chai Corner,200\n")
    r = client.post(f"/import/{draft}/commit")
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "<strong>2</strong> transactions imported" in page and "<strong>0</strong> rows skipped." in page
    assert "(listed below)" not in page


def test_database_unavailable_page_names_the_real_setup_script(client):
    app = client.application
    app.extensions["db_error"] = "Can't connect to MySQL server"
    try:
        page = client.get("/db-problem").get_data(as_text=True)
    finally:
        app.extensions["db_error"] = None
    assert "<code>backend/app/database/setup_mysql.sql</code>" in page
    assert "<code>database/setup_mysql.sql</code>" not in page


def test_category_confirm_button_is_short_and_buttons_can_wrap(client):
    login(client, AYESHA)
    r = client.get("/transactions?q=book+bazaar+cafe")
    tid = int(re.search(rb'id="t-(\d+)"', r.data).group(1))
    ver = re.search(rb'name="version" value="(\d+)"', r.data).group(1).decode()
    page = client.post(f"/transactions/{tid}/category", data={"category_id": "dining", "version": ver}).get_data(as_text=True)
    label = re.search(r'value="similar">([^<]+)</button>', page).group(1)
    assert re.fullmatch(r"Change all \d+ &amp; remember", label)
    css = (Path(__file__).resolve().parents[2] / "frontend/static/css/components.css").read_text(encoding="utf-8")
    rule = css[css.index(".button, button.primary, button.secondary"):].split("}", 1)[0]
    assert "white-space: normal" in rule and "max-width: 100%" in rule and "nowrap" not in rule


def test_error_page_heading_and_left_aligned_actions(client):
    login(client, BILAL)
    page = client.get("/import/batch/999999").get_data(as_text=True)      # a 404 uses the same error card
    card = page[page.index('class="error-card card"'):]
    assert '<div class="actions">' in card and 'class="center actions"' not in card
    src = (Path(__file__).resolve().parents[1] / "app/errors.py").read_text(encoding="utf-8")
    assert src.count("That request couldn’t be processed") == 2 and "wasn’t right" not in src


def test_help_badge_definitions_are_separated(client):
    login(client, BILAL)
    page = client.get("/help").get_data(as_text=True)
    for word in ("Calculated only", "An estimate about the future", "Part history", "A number you chose"):
        assert re.search(r"</span> — " + word, page), word
    assert "Synthetic demo data · Not bank-connected or financial advice" in client.get("/").get_data(as_text=True)


def test_coach_summary_privacy_and_no_forbidden_links(client, db):
    bilal = actor(db, BILAL)
    # Create a suggested match on Bilal's household budget (due today, unlinked txn with same payee/amount)
    S.add_bill(db, bilal, {"name": "Club Fee", "payee": "City Club", "amount": "1500", "direction": "out",
                           "cadence": "monthly", "anchor_date": AS_OF.isoformat(), "category_id": "subscriptions",
                           "tolerance_pct": "10"})
    S.add_transaction(db, bilal, {"posted_on": AS_OF.isoformat(), "amount": "1500", "direction": "out",
                                  "payee": "City Club", "category_id": "subscriptions"}, AS_OF)
    login(client, COACH)  # Coach Sara defaults to summary-only on household
    bills_page = client.get("/bills").get_data(as_text=True)
    assert "Payments that look like a bill" not in bills_page
    assert "looks paid by" not in bills_page
    dash_page = client.get("/").get_data(as_text=True)
    assert "#suggested" not in dash_page
    history_page = client.get("/history").get_data(as_text=True)
    assert 'href="/import"' not in history_page

    # Full-access coach can view an import batch result without a broken "Back to import" link
    batch = import_csv(db, bilal)
    S.set_sharing(db, bilal, "full")
    batch_page = client.get(f"/import/batch/{batch}").get_data(as_text=True)
    assert 'href="/import"' not in batch_page
    assert "Back to transactions" in batch_page


def test_service_read_guards_for_summary_coach(db):
    bilal = actor(db, BILAL)
    batch = import_csv(db, bilal)
    with db.read() as c:
        txn_id = c.execute(select(T.transactions.c.id).where(T.transactions.c.workspace_id == 2)).scalar()
    coach = actor(db, COACH)
    assert coach.scope == "summary"
    with db.read() as c:
        with pytest.raises(S.Forbidden):
            S.get_txn_row(c, coach, txn_id)
        with pytest.raises(S.Forbidden):
            S.similar_transactions(c, coach, {"id": txn_id, "payee": "Mega Mart"})
        with pytest.raises(S.Forbidden):
            S.list_batches(c, coach)
        with pytest.raises(S.Forbidden):
            S.get_batch(c, coach, batch)
        with pytest.raises(S.Forbidden):
            S.analyse_draft(c, coach, {"content": CSV, "settings_json": "{}"}, AS_OF)


def test_optimistic_locks_on_delete_validation_retry_and_budget(client, db):
    bilal = actor(db, BILAL)
    sana = actor(db, SANA)
    with db.read() as c:
        txn = dict(c.execute(select(T.transactions).where(T.transactions.c.workspace_id == 2)).first()._mapping)
        bill = dict(c.execute(select(T.recurring_bills).where(T.recurring_bills.c.workspace_id == 2)).first()._mapping)
    # Concurrent edit before delete_transaction raises EditConflict
    S.update_transaction(db, sana, txn["id"], {
        "posted_on": txn["posted_on"].isoformat(), "amount": "777", "direction": "out",
        "payee": txn["payee"], "category_id": txn["category_id"],
    }, txn["version"], AS_OF)
    with pytest.raises(S.EditConflict):
        S.delete_transaction(db, bilal, txn["id"], txn["version"])

    # ValidationFailed on edit preserves submitted version so fixing typo still triggers 409
    login(client, BILAL)
    r_bad = client.post(f"/bills/{bill['id']}/edit", data={
        "name": "", "payee": bill["payee"], "amount": "100", "direction": "out",
        "cadence": bill["cadence"], "anchor_date": bill["anchor_date"].isoformat(),
        "category_id": bill["category_id"], "tolerance_pct": "10", "version": str(bill["version"]),
    })
    assert r_bad.status_code == 400
    S.set_bill_active(db, sana, bill["id"], False, bill["version"])
    ver_on_form = int(re.search(rb'name="version" value="(\d+)"', r_bad.data).group(1))
    assert ver_on_form == bill["version"]
    r_retry = client.post(f"/bills/{bill['id']}/edit", data={
        "name": "Fixed Name", "payee": bill["payee"], "amount": "100", "direction": "out",
        "cadence": bill["cadence"], "anchor_date": bill["anchor_date"].isoformat(),
        "category_id": bill["category_id"], "tolerance_pct": "10", "version": str(ver_on_form),
    })
    assert r_retry.status_code == 409

    # Stale "add budget" form (form="new", no version) for an existing category returns 409; uncategorised rejected
    with pytest.raises(S.ValidationFailed):
        S.set_budget(db, bilal, "uncategorised", "5000", None)
    r_dup_budget = client.post("/budgets", data={
        "form": "new", "category_id": "groceries", "monthly_limit": "5000",
    })
    assert r_dup_budget.status_code == 409


def test_import_fatal_keeps_batch_history_and_safe_referrer(client, db):
    from app.routes.helpers import safe_next
    assert safe_next("/\\evil.com", "/") == "/"
    signup(client, opening_date=EARLY)
    draft = _one_row_import(client, "2026-11-03,Corner Shop,500\n")
    client.post(f"/import/{draft}/commit")
    r_bad = client.post("/import", data={"file": (io.BytesIO(b""), "empty.csv")}, content_type="multipart/form-data")
    assert r_bad.status_code == 422
    page = r_bad.get_data(as_text=True)
    assert "empty.csv" in page
    assert "No imports yet." not in page

    # Cross-origin Referer is ignored on 503 StorageError page
    client.post("/settings/storage", data={"simulate": "1"})
    r_503 = client.post("/transactions/new", data={
        "posted_on": AS_OF.isoformat(), "amount": "100", "payee": "Shop", "direction": "out",
    }, headers={"Referer": "https://evil.example/phish"})
    assert r_503.status_code == 503
    assert "https://evil.example" not in r_503.get_data(as_text=True)
    # Turning storage simulation off also clears DB meta flag
    S.set_meta(db, "simulate_storage_failure", "1")
    client.post("/settings/storage", data={"simulate": "0"})
    with db.read() as c:
        assert S.get_meta(c, "simulate_storage_failure") == "0"


def test_snapshot_goal_scoping_delete_shared_ws_and_whatif_edges(client, db):
    from sqlalchemy import insert
    signup(client, email="shared1@example.com")
    with db.read() as c:
        p1 = c.execute(select(T.profiles.c.id).where(T.profiles.c.email == "shared1@example.com")).scalar_one()
        w1 = c.execute(select(T.memberships.c.workspace_id).where(T.memberships.c.profile_id == p1)).scalar_one()
    a1 = actor(db, p1, w1)
    S.add_goal(db, a1, {"name": "Laptop", "target": "50000", "deadline": "2027-06-01", "monthly_plan": "5000"}, AS_OF)
    with db.read() as c:
        g1 = c.execute(select(T.goals.c.id).where(T.goals.c.workspace_id == w1)).scalar_one()
    S.contribute(db, a1, g1, {"amount": "10000"}, AS_OF)
    # Snapshot for Ayesha (ws 1) only sees ws 1 goals
    ayesha = actor(db, AYESHA)
    with db.read() as c:
        snap = S.load_snapshot(c, ayesha)
    assert all(g.id != g1 for g in snap.goals)

    # What-if uses tomorrow as min date and shows empty message when no outgoing bills exist
    wi_page = client.get("/whatif").get_data(as_text=True)
    assert f'min="{(AS_OF.replace(day=16)).isoformat()}"' in wi_page
    assert "No active outgoing recurring bills to cancel" in wi_page

    # Oversized password rejected cleanly without slow hashing
    with db.read() as c:
        assert S.authenticate(c, "shared1@example.com", "x" * 2000) is None

    # Shared workspace is NOT soft-deleted when one member deletes their account
    client.post("/logout")
    signup(client, name="Second Member", email="shared2@example.com")
    with db.read() as c:
        p2 = c.execute(select(T.profiles.c.id).where(T.profiles.c.email == "shared2@example.com")).scalar_one()
    with db.engine.begin() as c:
        c.execute(insert(T.memberships).values(profile_id=p2, workspace_id=w1, permission="edit"))
    S.delete_account(db, a1, PASSWORD, "DELETE")
    with db.read() as c:
        assert not c.execute(select(T.workspaces.c.is_deleted).where(T.workspaces.c.id == w1)).scalar_one()
        assert S.authenticate(c, "shared1@example.com", PASSWORD) is None


def test_unknown_schema_version_is_refused(tmp_path):
    from sqlalchemy import create_engine, text
    from app.database import Database
    url = f"sqlite:///{(tmp_path / 'future.db').as_posix()}"
    Database(url).create_all()
    S.seed_database(Database(url), AS_OF)
    with create_engine(url).begin() as c:
        c.execute(text("UPDATE meta SET value = '99' WHERE key = 'schema_version'"))
    app = create_app({"DATABASE_URL": url, "AS_OF": AS_OF, "SECRET_KEY": "x"})
    assert "schema 99" in app.extensions["db_error"] and "--reset" in app.extensions["db_error"]


def test_migrate_adds_missing_system_rules(db):
    from sqlalchemy import delete
    from app.database.migrations import migrate
    from app.engine.categories import SYSTEM_RULES
    with db.engine.begin() as c:
        c.execute(delete(T.rules).where(
            T.rules.c.workspace_id == 1,
            T.rules.c.source == "system",
            T.rules.c.pattern.in_(("zong", "foodpanda")),
        ))
    report = migrate(db)
    assert any("new built-in categorisation rule" in line for line in report)
    with db.read() as c:
        patterns = set(c.execute(select(T.rules.c.pattern).where(
            T.rules.c.workspace_id == 1, T.rules.c.source == "system")).scalars())
    assert {p for p, _ in SYSTEM_RULES} <= patterns
    assert migrate(db) == []


def test_dashboard_chart_has_table_alternative(client):
    login(client, BILAL)
    page = client.get("/").get_data(as_text=True)
    assert "Show the chart as a table" in page
    assert "Balance forecast by day" in page
