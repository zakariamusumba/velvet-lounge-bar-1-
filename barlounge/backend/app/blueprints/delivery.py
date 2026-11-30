"""Delivery riders: claim a ready order, deliver it, collect cash on delivery."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..services import orders, payments
from ..util import to_int

bp = security.panel("delivery", "/delivery", "rider")


@bp.get("/")
def jobs():
    avail = db.q("SELECT * FROM orders WHERE otype='delivery' AND status='ready' AND rider_id IS NULL ORDER BY id")
    mine = db.q("SELECT * FROM orders WHERE rider_id=? AND status='out_for_delivery' ORDER BY id", (g.user["id"],))
    done = db.q("SELECT * FROM orders WHERE rider_id=? AND status IN ('delivered','closed') AND date(updated_at,'+3 hours')=date('now','+3 hours') ORDER BY id DESC", (g.user["id"],))
    bal = {o["id"]: payments.balance(o["id"]) for o in mine}
    cash = db.one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE received_by=? AND method='cash' AND status='success' AND date(paid_at,'+3 hours')=date('now','+3 hours')", (g.user["id"],))["s"]
    return render_template("panel/rider_jobs.html", avail=avail, mine=mine, done=done, bal=bal, cash=cash)


@bp.post("/claim/<int:oid>")
def claim(oid):
    cur = db.get().execute("UPDATE orders SET rider_id=?, status='out_for_delivery', updated_at=datetime('now') WHERE id=? AND otype='delivery' AND status='ready' AND rider_id IS NULL",
                           (g.user["id"], oid))  # single atomic statement: two riders can't claim the same order
    flash("It's yours. Collect it from the pass." if cur.rowcount else "Another rider already took that order.", "ok" if cur.rowcount else "error")
    return redirect(url_for("delivery.jobs"))


@bp.post("/done/<int:oid>")
def done(oid):
    o = db.one("SELECT * FROM orders WHERE id=? AND rider_id=? AND status='out_for_delivery'", (oid, g.user["id"]))
    if not o:
        abort(404)
    bal = payments.balance(oid)
    got = to_int(request.form.get("cash"), 0, 0, 1_000_000)
    if bal and got < bal:
        flash(f"Collect KES {bal:,} in cash before marking this delivered, or use Could not deliver.", "error")
        return redirect(url_for("delivery.jobs"))
    with db.transaction():
        if bal:
            payments.create(method="cash", amount=bal, purpose="bill", order_id=oid, status="success", received_by=g.user["id"], note="collected on delivery")
        db.run("UPDATE orders SET status='delivered', updated_at=datetime('now') WHERE id=?", (oid,))
        orders.finish_if_done(oid)
    flash("Delivered. Thank you.", "ok")
    return redirect(url_for("delivery.jobs"))


@bp.post("/failed/<int:oid>")
def failed(oid):
    o = db.one("SELECT * FROM orders WHERE id=? AND rider_id=? AND status='out_for_delivery'", (oid, g.user["id"]))
    if o:
        db.run("UPDATE orders SET status='ready', rider_id=NULL, notes=COALESCE(notes,'')||' [delivery failed - customer unreachable]' WHERE id=?", (oid,))
        security.audit("delivery_failed", o["code"])
        flash("Order returned to the queue. Tell the manager.", "ok")
    return redirect(url_for("delivery.jobs"))
