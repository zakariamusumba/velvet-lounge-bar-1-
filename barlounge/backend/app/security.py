"""Authentication, role isolation, CSRF, rate limiting and response headers."""
import hmac
import re
import secrets
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, abort, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .config import ROLES

STAFF_IDLE = 30 * 60
CLIENT_IDLE = 4 * 3600
MAX_FAILS = 5
LOCK_SECONDS = 15 * 60
CSRF_EXEMPT = {"payments.mpesa_callback", "payments.card_webhook"}  # these authenticate themselves
_DUMMY = generate_password_hash("not-a-real-password")


# ---- audit & rate limiting ------------------------------------------------
def client_ip():
    return request.remote_addr or "?"


def audit(action, detail="", user_id=None):
    uid = user_id if user_id is not None else (g.user["id"] if getattr(g, "user", None) else None)
    db.run("INSERT INTO audit_log(user_id,action,detail,ip,ua) VALUES(?,?,?,?,?)",
           (uid, action, detail[:500], client_ip(), (request.user_agent.string or "")[:200]))


def allow(key, limit, window):
    """Sliding-window limiter stored in SQLite so it survives restarts and works across workers."""
    now = int(time.time())
    if now % 50 == 0:
        db.run("DELETE FROM rate_events WHERE ts<?", (now - 7200,))
    n = db.one("SELECT COUNT(*) c FROM rate_events WHERE key=? AND ts>?", (key, now - window))["c"]
    if n >= limit:
        return False
    db.run("INSERT INTO rate_events(key,ts) VALUES(?,?)", (key, now))
    return True


# ---- passwords ---------------------------------------------------------------
def hash_pw(pw):
    return generate_password_hash(pw)  # scrypt


def check_pw(user, pw):
    if not user or not user["pw_hash"]:
        check_password_hash(_DUMMY, pw)  # equalise timing so unknown emails are not detectable
        return False
    return check_password_hash(user["pw_hash"], pw)


def password_problem(pw):
    if len(pw) < 10:
        return "Use at least 10 characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "Include both letters and numbers."
    if pw.lower() in {"password123", "1234567890", "qwerty12345"}:
        return "That password is too common."
    return None


def temp_password():
    return secrets.token_urlsafe(9) + "7a"


# ---- sessions ------------------------------------------------------------------
def login_user(user):
    session.clear()  # new session on login prevents fixation
    session["uid"] = user["id"]
    session["seen"] = int(time.time())
    session["_csrf"] = secrets.token_urlsafe(32)
    session.permanent = user["role"] != "client"
    db.run("UPDATE users SET last_login=datetime('now'), failed_logins=0, locked_until=0 WHERE id=?", (user["id"],))
    audit("login", f"role={user['role']}", user["id"])


def logout_user():
    if getattr(g, "user", None):
        audit("logout")
    session.clear()


def load_user():
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    now = int(time.time())
    user = db.one("SELECT * FROM users WHERE id=?", (uid,))
    idle = CLIENT_IDLE if user and user["role"] == "client" else STAFF_IDLE
    if not user or not user["active"] or now - session.get("seen", 0) > idle:
        session.clear()
        return
    session["seen"] = now
    g.user = user  # role is read from the database each request, so a role change applies immediately


def home_for(user):
    return ROLES[user["role"]][1]


def safe_next(target):
    """Only allow same-site relative redirects."""
    if not target:
        return None
    p = urlparse(target)
    if p.scheme or p.netloc or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    return target


# ---- CSRF ---------------------------------------------------------------------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def check_csrf():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.endpoint not in CSRF_EXEMPT:
        sent = request.form.get("_csrf", "")
        if not sent or not hmac.compare_digest(sent, session.get("_csrf", "")):
            audit("csrf_reject", request.path)
            abort(400, "Your session expired. Go back, refresh the page and try again.")


# ---- role isolation -----------------------------------------------------------
def _deny():
    audit("forbidden", f"{request.method} {request.path}")
    abort(403)


def guard(roles):
    """Return a before_request function that only lets exactly these roles in."""
    def check():
        if not g.user:
            nxt = safe_next(request.full_path.rstrip("?"))
            return redirect(url_for("auth.login", next=nxt) if nxt else url_for("auth.login"))
        if g.user["role"] not in roles:
            _deny()  # an admin hitting /manager gets the same 403 as a guest hitting /admin
        if g.user["must_change_pw"] and request.endpoint != "account.password":
            return redirect(url_for("account.password"))
    return check


def panel(name, prefix, *roles):
    """Create a blueprint where every route is automatically locked to the given roles."""
    bp = Blueprint(name, __name__, url_prefix=prefix)
    bp.before_request(guard(set(roles)))
    return bp


def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **k):
            r = guard(set(roles))()
            return r if r is not None else fn(*a, **k)
        return wrapper
    return deco


def login_required(fn):
    return role_required(*ROLES)(fn)


# ---- headers -------------------------------------------------------------------
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'none'",  # the site ships no JavaScript at all
    "style-src 'self' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data:",
    "frame-src https://www.google.com",
    "form-action 'self' https://checkout.paystack.com",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "object-src 'none'",
])


def add_headers(resp):
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if request.is_secure or request.headers.get("X-Forwarded-Proto") == "https":
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if getattr(g, "user", None) or request.path.startswith(("/admin", "/manager", "/account", "/pay")):
        resp.headers["Cache-Control"] = "no-store"
    return resp
