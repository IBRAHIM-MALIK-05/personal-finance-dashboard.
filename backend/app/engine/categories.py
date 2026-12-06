"""Fixed category list and keyword rules.

Categories are global (not per workspace) to keep budgets comparable across
profiles.  Rules are per workspace: system rules are seeded, and a person's
correction can create a *user* rule that always wins over system rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

Group = Literal["income", "expense", "transfer"]


@dataclass(frozen=True)
class Category:
    id: str          # readable code used throughout the Python code, e.g. "groceries"
    name: str
    group: Group
    number: int      # the row id in the database's categories table (never reuse or renumber)


CATEGORIES: dict[str, Category] = {
    c.id: c
    for c in [
        Category("salary", "Salary", "income", 1),
        Category("allowance", "Allowance", "income", 2),
        Category("other_income", "Other income", "income", 3),
        Category("housing", "Rent & housing", "expense", 4),
        Category("utilities", "Utilities", "expense", 5),
        Category("phone_internet", "Phone & internet", "expense", 6),
        Category("groceries", "Groceries", "expense", 7),
        Category("dining", "Food & dining", "expense", 8),
        Category("transport", "Transport & fuel", "expense", 9),
        Category("education", "Education", "expense", 10),
        Category("health", "Health", "expense", 11),
        Category("shopping", "Shopping", "expense", 12),
        Category("subscriptions", "Subscriptions & fitness", "expense", 13),
        Category("giving", "Gifts & charity", "expense", 14),
        Category("savings_transfer", "Transfer to savings", "transfer", 15),
        Category("uncategorised", "Uncategorised", "expense", 16),
    ]
}
CODE_BY_NUMBER: dict[int, str] = {c.number: c.id for c in CATEGORIES.values()}

EXPENSE_IDS = [c.id for c in CATEGORIES.values() if c.group == "expense"]
BUDGETABLE_IDS = [i for i in EXPENSE_IDS if i != "uncategorised"]


def group_of(category_id: str) -> Group:
    cat = CATEGORIES.get(category_id)
    return cat.group if cat else "expense"


def name_of(category_id: str) -> str:
    cat = CATEGORIES.get(category_id)
    return cat.name if cat else category_id


# ----------------------------------------------------------------- rules --

@dataclass(frozen=True)
class Rule:
    id: int | None
    pattern: str          # normalised substring to look for in payee/description
    category_id: str
    priority: int = 0
    source: Literal["system", "user"] = "system"


_PUNCT = re.compile(r"(?:[^\w ]|_)+")
_NOISE = re.compile(r"\b(pvt|ltd|limited|pk|pos|ref|txn|no)\b")


def normalise_payee(text: str) -> str:
    """'QuickBite Delivery #4471 (Pvt) Ltd' -> 'quickbite delivery'."""
    s = (text or "").lower()
    s = _PUNCT.sub(" ", s)
    s = re.sub(r"\b\d+\b", " ", s)
    s = _NOISE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


#: (pattern, category).  A pattern matches whole words of the normalised payee or description,
#: so short brand names are safe: "pso" never matches inside another word, "jazz" does not
#: catch "JazzCash", and "k-electric" / "d watson" match "K-Electric" / "D. Watson".
#: The first block names real Pakistani merchants; the second keeps the patterns of the
#: original synthetic data, so older databases and CSV files still categorise the same way.
SYSTEM_RULES: list[tuple[str, str]] = [
    # phone and internet
    ("zong", "phone_internet"), ("jazz", "phone_internet"), ("telenor", "phone_internet"),
    ("ufone", "phone_internet"), ("ptcl", "phone_internet"), ("nayatel", "phone_internet"),
    ("stormfiber", "phone_internet"),
    # subscriptions and fitness
    ("netflix", "subscriptions"), ("youtube", "subscriptions"), ("spotify", "subscriptions"),
    ("apple", "subscriptions"), ("icloud", "subscriptions"), ("gym", "subscriptions"),
    # utilities
    ("iesco", "utilities"), ("lesco", "utilities"), ("k-electric", "utilities"), ("wapda", "utilities"),
    ("sngpl", "utilities"), ("ssgc", "utilities"), ("wasa", "utilities"),
    # food and dining
    ("foodpanda", "dining"), ("cheezious", "dining"), ("kfc", "dining"),
    # transport and fuel
    ("indrive", "transport"), ("careem", "transport"), ("uber", "transport"), ("yango", "transport"),
    ("pso", "transport"), ("shell", "transport"), ("total parco", "transport"),
    # shopping, groceries, health, giving
    ("daraz", "shopping"), ("khaadi", "shopping"), ("outfitters", "shopping"),
    ("imtiaz", "groceries"), ("carrefour", "groceries"),
    ("servaid", "health"), ("d watson", "health"), ("shifa", "health"),
    ("edhi", "giving"), ("saylani", "giving"),
    # ---- general words and the original synthetic merchants ----
    ("payroll", "salary"),
    ("salary", "salary"),
    ("family transfer", "allowance"),
    ("allowance", "allowance"),
    ("tutoring", "other_income"),
    ("freelance", "other_income"),
    ("hostel", "housing"),
    ("landlord", "housing"),
    ("house rent", "housing"),
    ("power co", "utilities"),
    ("gasline", "utilities"),
    ("water board", "utilities"),
    ("netzone", "phone_internet"),
    ("zing mobile", "phone_internet"),
    ("mega mart", "groceries"),
    ("al noor grocers", "groceries"),
    ("sabzi", "groceries"),
    ("cafeteria", "dining"),
    ("quickbite", "dining"),
    ("karahi house", "dining"),
    ("chai corner", "dining"),
    ("ridenow", "transport"),
    ("metro card", "transport"),
    ("petroone", "transport"),
    ("book bazaar", "education"),   # deliberately also catches 'Book Bazaar Cafe'
    ("print shop", "education"),
    ("bright future school", "education"),
    ("pharma plus", "health"),
    ("city clinic", "health"),
    ("bazaar online", "shopping"),
    ("style hub", "shopping"),
    ("streamflix", "subscriptions"),
    ("fitzone", "subscriptions"),
    ("hope foundation", "giving"),
    ("savings account", "savings_transfer"),
]


@lru_cache(maxsize=4096)
def _pattern_key(pattern: str) -> str:
    """A rule pattern in the same normal form as payees ('K-Electric' -> 'k electric')."""
    return normalise_payee(pattern)


def categorise(payee: str, description: str, rules: list[Rule]) -> tuple[str, Rule | None, str]:
    """Pick a category and say *why*.

    Order: user rules before system rules, then higher priority, then the
    longest (most specific) pattern.  Returns (category_id, rule, reason).
    """
    # Spaces around both sides make the test whole-word: " pso " is not inside " psoriasis ".
    haystack = f" {normalise_payee(payee)} | {normalise_payee(description)} "
    ordered = sorted(
        rules,
        key=lambda r: (r.source != "user", -r.priority, -len(r.pattern)),
    )
    for rule in ordered:
        key = _pattern_key(rule.pattern)
        if key and f" {key} " in haystack:
            who = "your rule" if rule.source == "user" else "built-in rule"
            return rule.category_id, rule, f"Matched {who} “{rule.pattern}”"
    return "uncategorised", None, "No rule matched"
