"""Small helpers shared by several route modules."""
from __future__ import annotations

from datetime import date
from urllib.parse import urlsplit

from flask import g, request

from ..config import FORECAST_HORIZONS
from ..engine.dates import add_months


def safe_next(url: str | None, default: str) -> str:
    """Only follow same-site relative redirects (no open redirect)."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return default


def safe_referrer(referrer: str | None, host_url: str, default: str) -> str:
    """Return a safe relative path+query only if referrer shares scheme and netloc with host_url."""
    if not referrer:
        return default
    ref, host = urlsplit(referrer), urlsplit(host_url)
    if ref.scheme and ref.netloc:
        if (ref.scheme, ref.netloc) != (host.scheme, host.netloc):
            return default
        path = ref.path or "/"
        target = f"{path}?{ref.query}" if ref.query else path
        return safe_next(target, default)
    return safe_next(referrer, default)


def horizon() -> int:
    """Forecast length in days, from ``?horizon=`` or the person's preference."""
    h = request.args.get("horizon", type=int) or g.prefs.get("horizon", 30)
    return h if h in FORECAST_HORIZONS else 30


def recent_months(as_of: date, n: int) -> list[str]:
    """The last ``n`` months as ``YYYY-MM``, newest first."""
    first = as_of.replace(day=1)
    return [f"{d.year:04d}-{d.month:02d}" for d in (add_months(first, -i) for i in range(n))]


def first_error(e) -> str:
    return next(iter(e.errors.values()))
