"""Budgets: monthly limits per category, with progress and month-end forecast."""
from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import services as S
from ..charts.bars import budget_bar_svg
from ..context import get_db, today
from ..engine.categories import BUDGETABLE_IDS, CATEGORIES
from ..view_model import build_view

bp = Blueprint("budgets", __name__)


@bp.get("/budgets")
def index():
    return _render()


def _render(new_errors: dict | None = None, new_values: dict | None = None, status: int = 200):
    """new_errors/new_values: a failed "Add a budget" form, shown again at #new-b with its input."""
    with get_db().read() as conn:
        v = build_view(conn, g.actor, today(), 30)
    used = {s.budget.category_id for s in v.statuses}
    notes: dict[str, list[dict]] = {}
    for n in v.snap.notes:
        notes.setdefault(n["target"], []).append(n)
    return render_template("pages/budgets.html", v=v, notes=notes,
                           bars={s.budget.category_id: budget_bar_svg(s, f"b-{s.budget.category_id}")
                                 for s in v.statuses},
                           unbudgeted=[c for c in BUDGETABLE_IDS if c not in used],
                           edit_cat=request.args.get("edit"),
                           new_errors=new_errors or {}, new_values=new_values or {}), status


@bp.post("/budgets")
def save():
    category = request.form.get("category_id", "")
    version = request.form.get("version", type=int)
    if request.form.get("form") == "new" and version is None:
        version = -1  # reject with 409 if another editor just created this category's budget
    try:
        S.set_budget(get_db(), g.actor, category, request.form.get("monthly_limit", ""), version)
        name = CATEGORIES[category].name if category in CATEGORIES else "Budget"
        flash(f"{name} budget saved.", "success")
    except S.ValidationFailed as e:
        if request.form.get("form") == "new":  # keep the choice and the typed limit at the form
            return _render(e.errors, {"category_id": category,
                                      "monthly_limit": request.form.get("monthly_limit", "")}, 400)
        for message in e.errors.values():
            flash(message, "error")
        return redirect(url_for("budgets.index", edit=category) + f"#b-{category}")
    return redirect(url_for("budgets.index") + f"#b-{category}")


@bp.post("/budgets/<cat>/delete")
def remove(cat: str):
    S.delete_budget(get_db(), g.actor, cat)
    flash("Budget removed. Your transactions are unchanged.", "success")
    return redirect(url_for("budgets.index"))
