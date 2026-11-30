"""Sign in with email + password, or with a Google account. Staff accounts are created by the administrator."""
import hmac
import secrets
import time
from urllib.parse import urlencode

import requests
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from .. import db, security
from ..util import EMAIL_RE, clean, norm_phone

bp = Blueprint("auth", __name__)
G_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
G_TOKEN = "https://oauth2.googleapis.com/token"
G_INFO = "https://openidconnect.googleapis.com/v1/userinfo"


def _after_login(user):
    security.login_user(user)
    nxt = security.safe_next(session.pop("next", None) or request.args.get("next") or request.form.get("next"))
    if user["must_change_pw"]:
        return redirect(url_for("account.password"))
    if nxt and (user["role"] == "client" or nxt.startswith(security.home_for(user))):
        return redirect(nxt)  # staff only follow links that stay inside their own panel
    return redirect(security.home_for(user))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = clean(request.form.get("email"), 190).lower()
        pw = request.form.get("password", "")
        ip = security.client_ip()
        if not security.allow(f"login-ip:{ip}", 25, 900) or not security.allow(f"login-id:{email}", 8, 900):
            security.audit("login_throttled", email)
            abort(429)
        user = db.one("SELECT * FROM users WHERE email=?", (email,))
        now = int(time.time())
        if user and user["locked_until"] > now:
            flash("This account is temporarily locked after too many attempts. Try again in 15 minutes.", "error")
        elif security.check_pw(user, pw) and user["active"]:
            return _after_login(user)
        else:
            if user:
                fails = user["failed_logins"] + 1
                lock = now + security.LOCK_SECONDS if fails >= security.MAX_FAILS else 0
                db.run("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (0 if lock else fails, lock, user["id"]))
            security.audit("login_failed", email, user["id"] if user else None)
            flash("Email or password is incorrect.", "error")  # same message whether or not the email exists
    return render_template("public/login.html", google=bool(current_app.config["GOOGLE_CLIENT_ID"]), next=request.args.get("next", ""))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        if not security.allow(f"register:{security.client_ip()}", 6, 3600):
            abort(429)
        name, email, phone = clean(f.get("name"), 80), clean(f.get("email"), 190).lower(), norm_phone(f.get("phone"))
        pw = f.get("password", "")
        problem = (not name and "Enter your name.") or (not EMAIL_RE.match(email) and "Enter a valid email address.") or \
                  (not phone and "Enter a valid Kenyan phone number.") or security.password_problem(pw)
        if problem:
            flash(problem, "error")
        elif db.one("SELECT 1 FROM users WHERE email=?", (email,)):
            flash("An account with that email already exists. Try signing in.", "error")
        else:
            uid = db.run("INSERT INTO users(email,name,phone,role,pw_hash) VALUES(?,?,?,?,?)", (email, name, phone, "client", security.hash_pw(pw)))
            return _after_login(db.one("SELECT * FROM users WHERE id=?", (uid,)))
    return render_template("public/register.html", google=bool(current_app.config["GOOGLE_CLIENT_ID"]))


@bp.post("/logout")
def logout():
    security.logout_user()
    return redirect(url_for("public.home"))


# ---- Google sign-in (authorization-code flow, server side) ----------------------------
@bp.get("/login/google")
def google_start():
    c = current_app.config
    if not c["GOOGLE_CLIENT_ID"]:
        flash("Google sign-in isn't switched on yet. Use your email and password.", "error")
        return redirect(url_for("auth.login"))
    state = secrets.token_urlsafe(24)
    session["g_state"] = state
    session["next"] = security.safe_next(request.args.get("next"))
    q = urlencode({"client_id": c["GOOGLE_CLIENT_ID"], "redirect_uri": f"{c['BASE_URL']}/login/google/callback", "response_type": "code",
                   "scope": "openid email profile", "state": state, "prompt": "select_account"})
    return redirect(f"{G_AUTH}?{q}")


@bp.get("/login/google/callback")
def google_callback():
    c = current_app.config
    state = session.pop("g_state", "")
    if not state or not hmac.compare_digest(state, request.args.get("state", "")) or "code" not in request.args:
        flash("Google sign-in was cancelled or expired. Please try again.", "error")
        return redirect(url_for("auth.login"))
    try:
        tok = requests.post(G_TOKEN, data={"code": request.args["code"], "client_id": c["GOOGLE_CLIENT_ID"], "client_secret": c["GOOGLE_CLIENT_SECRET"],
                                           "redirect_uri": f"{c['BASE_URL']}/login/google/callback", "grant_type": "authorization_code"}, timeout=15)
        tok.raise_for_status()
        info = requests.get(G_INFO, headers={"Authorization": f"Bearer {tok.json()['access_token']}"}, timeout=15).json()
    except (requests.RequestException, KeyError, ValueError):
        flash("We couldn't reach Google. Please try again.", "error")
        return redirect(url_for("auth.login"))
    email, sub = (info.get("email") or "").lower(), info.get("sub")
    if not sub or not email or not info.get("email_verified"):
        flash("Your Google email isn't verified.", "error")
        return redirect(url_for("auth.login"))
    user = db.one("SELECT * FROM users WHERE google_sub=?", (sub,)) or db.one("SELECT * FROM users WHERE email=?", (email,))
    if user:
        if user["google_sub"] and user["google_sub"] != sub:
            security.audit("google_sub_mismatch", email, user["id"])
            abort(403)
        if not user["active"]:
            flash("This account has been deactivated. Please contact the manager.", "error")
            return redirect(url_for("auth.login"))
        db.run("UPDATE users SET google_sub=? WHERE id=?", (sub, user["id"]))
    else:  # unknown Google emails become guest accounts; staff must be added by the administrator first
        uid = db.run("INSERT INTO users(email,name,role,google_sub) VALUES(?,?,?,?)", (email, clean(info.get("name") or email, 80), "client", sub))
        user = db.one("SELECT * FROM users WHERE id=?", (uid,))
    return _after_login(user)
