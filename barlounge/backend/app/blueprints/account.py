"""Guest account: my orders, my bookings, password. (The password page is shared by every role.)"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..config import STAFF_ROLES
from ..services import orders

bp = Blueprint("account", __name__, url_prefix="/account")


@bp.get("/")
@security.role_required("client")
def home():
    my_orders = db.q("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 20", (g.user["id"],))
    res = db.q("SELECT r.*, rm.name room_name, t.label table_label FROM reservations r LEFT JOIN rooms rm ON rm.id=r.room_id "
               "LEFT JOIN tables_ t ON t.id=r.table_id WHERE r.user_id=? ORDER BY r.id DESC LIMIT 20", (g.user["id"],))
    return render_template("account/home.html", my_orders=my_orders, res=res)


@bp.route("/password", methods=["GET", "POST"])
@security.login_required
def password():
    if request.method == "POST":
        cur, new = request.form.get("current", ""), request.form.get("new", "")
        if not security.allow(f"pw:{g.user['id']}", 8, 900):
            abort(429)
        problem = security.password_problem(new)
        if g.user["pw_hash"] and not security.check_pw(g.user, cur):
            flash("Your current password is incorrect.", "error")
        elif problem:
            flash(problem, "error")
        else:
            db.run("UPDATE users SET pw_hash=?, must_change_pw=0 WHERE id=?", (security.hash_pw(new), g.user["id"]))
            security.audit("password_changed")
            flash("Password updated.", "ok")
            return redirect(security.home_for(g.user))
    return render_template("account/password.html")


@bp.get("/receipt/<code>")
@security.role_required("client")
def receipt(code):
    o = db.one("SELECT * FROM orders WHERE code=? AND user_id=?", (code, g.user["id"]))
    if not o:
        abort(404)
    return render_template("panel/receipt.html", o=o, items=db.q("SELECT * FROM order_items WHERE order_id=? AND status!='cancelled'", (o["id"],)),
                           pays=db.q("SELECT * FROM payments WHERE order_id=? AND status='success'", (o["id"],)), back=url_for("account.home"))


@bp.post("/clock")
@security.role_required(*STAFF_ROLES)
def clock():
    open_shift = db.one("SELECT id FROM attendance WHERE user_id=? AND clock_out IS NULL", (g.user["id"],))
    if open_shift:
        db.run("UPDATE attendance SET clock_out=datetime('now') WHERE id=?", (open_shift["id"],))
        flash("You're clocked out. Thank you.", "ok")
    else:
        db.run("INSERT INTO attendance(user_id,clock_in) VALUES(?,datetime('now'))", (g.user["id"],))
        flash("You're clocked in.", "ok")
    return redirect(security.home_for(g.user))
