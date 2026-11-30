"""Small helpers shared by blueprints and services."""
import re
import secrets
from datetime import date, datetime

from .config import TZ

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I so codes are readable over the phone


def code(prefix):
    return f"{prefix}-" + "".join(secrets.choice(_ALPHABET) for _ in range(6))


def norm_phone(raw):
    """Return 2547XXXXXXXX / 2541XXXXXXXX or None. Accepts 07.., 01.., +254.., 254.."""
    d = re.sub(r"[^\d+]", "", raw or "")
    d = d.lstrip("+")
    if d.startswith("0") and len(d) == 10:
        d = "254" + d[1:]
    elif len(d) == 9 and d[0] in "71":
        d = "254" + d
    return d if re.fullmatch(r"254[17]\d{8}", d) else None


def pretty_phone(p):
    return f"0{p[3:6]} {p[6:9]} {p[9:]}" if p and len(p) == 12 else (p or "")


def kes(n):
    return f"KES {int(round(n or 0)):,}"


def parse_date(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def today():
    return datetime.now(TZ).date()


def to_int(v, default=0, lo=None, hi=None):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def to_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def clean(s, n=200):
    return re.sub(r"\s+", " ", (s or "").strip())[:n]


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
