"""Administrator: who can sign in and as what. Cannot see sales, stock or take payments by design."""
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for, abort

from .. import db, security
from ..config import ROLES, STAFF_ROLES
from ..services import mpesa, cards
from ..util import EMAIL_RE, clean, norm_phone

bp = security.panel("admin", "/admin", "admin")


@bp.get("/")
def dashboard():
    c = current_app.config
    stats = {
        "staff": db.one("SELECT COUNT(*) c FROM users WHERE role!='client' AND active=1")["c"],
        "guests": db.one("SELECT COUNT(*) c FROM users WHERE role='client'")["c"],
        "fails": db.one("SELECT COUNT(*) c FROM audit_log WHERE action IN ('login_failed','login_throttled') AND created_at>datetime('now','-1 day')")["c"],
        "denied": db.one("SELECT COUNT(*) c FROM audit_log WHERE action='forbidden' AND created_at>datetime('now','-7 day')")["c"],
        "locked": db.one("SELECT COUNT(*) c FROM users WHERE locked_until>strftime('%s','now')")["c"],
    }
    checks = [("Secure cookies (HTTPS)", c["COOKIE_SECURE"]), ("Google sign-in configured", bool(c["GOOGLE_CLIENT_ID"])),
              ("M-Pesa live", mpesa.mode() == "live"), ("Card payments live", cards.mode() == "live")]
    recent = db.q("SELECT a.*, u.email FROM audit_log a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 12")
    return render_template("panel/admin_home.html", stats=stats, checks=checks, recent=recent)


@bp.get("/users")
def users():
    role = request.args.get("role", "")
    rows = db.q("SELECT * FROM users WHERE role!='client' AND (?='' OR role=?) ORDER BY role, name", (role, role))
    return render_template("panel/admin_users.html", rows=rows, roles=STAFF_ROLES, role=role)


@bp.route("/users/new", methods=["GET", "POST"])
def user_new():
    if request.method == "POST":
        f = request.form
        email, name, role = clean(f.get("email"), 190).lower(), clean(f.get("name"), 80), f.get("role")
        if not (EMAIL_RE.match(email) and name and role in STAFF_ROLES):
            flash("Enter a name, a valid email and choose a role.", "error")
        elif db.one("SELECT 1 FROM users WHERE email=?", (email,)):
            flash("That email already has an account.", "error")
        else:
            pw = security.temp_password()
            db.run("INSERT INTO users(email,name,phone,role,pw_hash,must_change_pw) VALUES(?,?,?,?,?,1)",
                   (email, name, norm_phone(f.get("phone")), role, security.hash_pw(pw)))
            security.audit("staff_created", f"{email} as {role}")
            return render_template("panel/admin_credentials.html", email=email, pw=pw, name=name)
    return render_template("panel/admin_user_form.html", u=None, roles=STAFF_ROLES)


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
def user_edit(uid):
    u = db.one("SELECT * FROM users WHERE id=? AND role!='client'", (uid,))
    if not u:
        abort(404)
    if request.method == "POST":
        f = request.form
        role, active = f.get("role"), 1 if f.get("active") else 0
        if role not in STAFF_ROLES:
            abort(400)
        if u["id"] == g.user["id"] and (role != "admin" or not active):
            flash("You can't remove your own administrator access.", "error")
        else:
            db.run("UPDATE users SET name=?, phone=?, role=?, active=? WHERE id=?", (clean(f.get("name"), 80), norm_phone(f.get("phone")), role, active, uid))
            security.audit("staff_updated", f"{u['email']} role={role} active={active}")
            flash("Saved.", "ok")
            return redirect(url_for("admin.users"))
    return render_template("panel/admin_user_form.html", u=u, roles=STAFF_ROLES)


@bp.post("/users/<int:uid>/reset")
def user_reset(uid):
    u = db.one("SELECT * FROM users WHERE id=? AND role!='client'", (uid,))
    if not u:
        abort(404)
    pw = security.temp_password()
    db.run("UPDATE users SET pw_hash=?, must_change_pw=1, failed_logins=0, locked_until=0 WHERE id=?", (security.hash_pw(pw), uid))
    security.audit("password_reset", u["email"])
    return render_template("panel/admin_credentials.html", email=u["email"], pw=pw, name=u["name"])


@bp.post("/users/<int:uid>/unlock")
def user_unlock(uid):
    db.run("UPDATE users SET failed_logins=0, locked_until=0 WHERE id=?", (uid,))
    security.audit("account_unlocked", str(uid))
    flash("Account unlocked.", "ok")
    return redirect(url_for("admin.users"))


@bp.get("/audit")
def audit():
    act = request.args.get("action", "")
    rows = db.q("SELECT a.*, u.email FROM audit_log a LEFT JOIN users u ON u.id=a.user_id WHERE (?='' OR a.action=?) ORDER BY a.id DESC LIMIT 300", (act, act))
    actions = [r["action"] for r in db.q("SELECT DISTINCT action FROM audit_log ORDER BY action")]
    return render_template("panel/admin_audit.html", rows=rows, actions=actions, act=act)
