"""Budget bars and the category variance chart.

Same visual language as the cash-flow chart: solid = actual, dashed outline =
forecast.  Over-budget spending also gets a hatch pattern and a text status,
so 'over' is never signalled by red alone.  Every bar starts at zero.
"""
from __future__ import annotations

from ..engine.budgets import BudgetStatus, VarianceRow
from ..engine.money import format_pkr
from .svg import LinearScale, compact_pkr, esc, nice_domain

BW, BH = 400, 12


def budget_bar_svg(s: BudgetStatus, bar_id: str) -> str:
    """One bar whose full width is always the monthly limit: half full = half the limit spent.

    * spent so far: a solid fill in the status colour (green on track, amber when 80% is used or
      the forecast goes over, crimson when over);
    * the rest of the month's forecast: a pale band of the same colour after it, stopping at the
      end of the bar (a forecast beyond the limit is said in words, never drawn past the end);
    * over budget: the whole bar is crimson and hatched, so it reads as full without colour;
    * the limit: a rule at the right-hand end.
    The sentence in aria-label carries every number and the status in words."""
    limit = s.budget.monthly_limit
    spent = max(s.spent.value, 0)
    projected = max(s.projected.value, spent)
    over = spent > limit

    def x(v: int) -> float:
        return BW * min(max(v / limit, 0.0), 1.0) if limit > 0 else (BW if v > 0 else 0.0)

    pct_label = max(s.pct_used, 0)
    left = (f"over by {format_pkr(spent - limit)}" if over
            else f"{format_pkr(limit - spent)} left")
    beyond = f", {format_pkr(projected - limit)} over the limit" if projected > limit and not over else ""
    sentence = (f"{s.category_name}: spent {format_pkr(spent)} of {format_pkr(limit)} "
                f"({pct_label}%), {left}. Forecast for the month {format_pkr(projected)}{beyond}. "
                f"{s.status_text}.")
    bid = esc(bar_id)
    parts = [
        f'<svg class="bar" viewBox="0 0 {BW} {BH}" preserveAspectRatio="none" role="img" aria-label="{esc(sentence)}">',
        f'<rect class="track" x="0" y="0" width="{BW}" height="{BH}" rx="3"/>',
    ]
    if over:
        parts += [
            f'<defs><pattern id="{bid}-over" width="6" height="6" patternUnits="userSpaceOnUse" '
            f'patternTransform="rotate(45)"><rect width="6" height="6" class="over-bg"/>'
            f'<line x1="0" y1="0" x2="0" y2="6" class="over-line"/></pattern></defs>',
            f'<rect class="fill status-over" x="0" y="0" width="{BW}" height="{BH}" rx="3"/>',
            f'<rect class="overflow" x="0" y="0" width="{BW}" height="{BH}" rx="3" fill="url(#{bid}-over)"/>',
        ]
    else:
        if projected > spent and x(projected) > x(spent):
            parts.append(f'<rect class="projected status-{s.status}" x="0" y="0" width="{x(projected):.1f}" '
                         f'height="{BH}" rx="3"/>')
        parts.append(f'<rect class="fill status-{s.status}" x="0" y="0" width="{x(spent):.1f}" height="{BH}" rx="3"/>')
    parts.append(f'<line class="limit" x1="{BW - 1}" x2="{BW - 1}" y1="0" y2="{BH}"/>')
    parts.append("</svg>")
    return "".join(parts)


def variance_svg(rows: list[VarianceRow], chart_id: str = "var") -> str:
    """This month so far (bar) vs a typical full month (tick mark)."""
    if not rows:
        return ""
    row_h, label_w, w = 30, 170, 760
    iw = w - label_w - 90
    h = row_h * len(rows) + 30
    # Net refunds can make a month negative: the axis still starts at 0 (never negative ticks
    # drawn over the row labels), and an all-zero chart gets a nominal Rs 1 scale.
    top = max(0, max(max(r.this_month, r.typical) for r in rows)) or 100
    _, hi, ticks = nice_domain(0, top, 4)
    x = LinearScale(0, hi, 0, iw)
    cid = esc(chart_id)
    out = [f'<svg class="chart variance" viewBox="0 0 {w} {h}" role="img" aria-labelledby="{cid}-t">'
           f'<title id="{cid}-t">Spending this month so far compared with a typical month, by category</title>'
           f'<g transform="translate({label_w},8)">']
    for t in ticks:
        out.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="0" y2="{row_h * len(rows)}"/>')
        out.append(f'<text class="axis" x="{x(t):.1f}" y="{row_h * len(rows) + 16}" text-anchor="middle">'
                   f'{esc(compact_pkr(t))}</text>')
    for i, r in enumerate(rows):
        y0 = i * row_h
        out.append(f'<text class="row-label" x="-10" y="{y0 + 19}" text-anchor="end">{esc(r.name)}</text>')
        out.append(f'<rect class="fill" x="0" y="{y0 + 7}" width="{x(max(r.this_month, 0)):.1f}" height="16" rx="2"/>')
        tx = x(max(r.typical, 0))
        out.append(f'<line class="typical" x1="{tx:.1f}" x2="{tx:.1f}" y1="{y0 + 3}" y2="{y0 + 27}"/>')
        out.append(f'<text class="value" x="{x(max(r.this_month, r.typical, 0)) + 8:.1f}" y="{y0 + 19}">'
                   f'{esc(format_pkr(r.this_month))}</text>')
    out.append("</g></svg>")
    return "".join(out)
