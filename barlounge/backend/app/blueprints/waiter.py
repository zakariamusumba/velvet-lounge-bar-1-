"""Waiter: floor view, open a table, add items, serve, request the bill."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..services import orders
from ..services.orders import OrderError
from ..util import clean, to_int, today

bp = security.panel("waiter", "/waiter", "waiter")
OPEN = ("new", "preparing", "ready", "served")


def menu_form_lines(form):
    """Reads q_<menu id> fields from the order form."""
    return [(to_int(k[2:]), to_int(v, 0, 0, 30)) for k, v in form.items() if k.startswith("q_")]


@bp.get("/")
def tables():
    t = today().isoformat()
    rows = []
    for tb in db.q("SELECT * FROM tables_ WHERE active=1 ORDER BY zone, label"):
        o = db.one("SELECT o.*, u.name waiter FROM orders o LEFT JOIN users u ON u.id=o.created_by WHERE o.table_id=? AND o.otype='dine_in' AND o.status IN ('new','preparing','ready','served')", (tb["id"],))
        r = db.one("SELECT guest_name, start_time FROM reservations WHERE table_id=? AND start_date=? AND status IN ('confirmed','checked_in') ORDER BY start_time LIMIT 1", (tb["id"], t))
        rows.append({"t": tb, "order": o, "res": r})
    zones = list(dict.fromkeys(r["t"]["zone"] for r in rows))
    return render_template("panel/waiter_floor.html", rows=rows, zones=zones)


@bp.get("/mine")
def mine():
    rows = db.q("SELECT o.*, t.label tl FROM orders o LEFT JOIN tables_ t ON t.id=o.table_id WHERE o.created_by=? AND date(o.created_at,'+3 hours')=date('now','+3 hours') ORDER BY o.id DESC", (g.user["id"],))
    return render_template("panel/waiter_mine.html", rows=rows)


@bp.route("/table/<int:tid>", methods=["GET", "POST"])
def table(tid):
    tb = db.one("SELECT * FROM tables_ WHERE id=? AND active=1", (tid,))
    if not tb:
        abort(404)
    o = db.one("SELECT * FROM orders WHERE table_id=? AND otype='dine_in' AND status IN ('new','preparing','ready','served')", (tid,))
    if request.method == "POST":
        lines = menu_form_lines(request.form)
        try:
            if o:
                orders.add_items(o["id"], lines, g.user["id"])
                flash("Items added and sent to the bar and kitchen.", "ok")
            else:
                res = db.one("SELECT id FROM reservations WHERE code=? AND table_id=? AND status IN ('confirmed','checked_in')", (clean(request.form.get("res"), 20).upper(), tid)) if request.form.get("res") else None
                oid = orders.create(lines, otype="dine_in", table_id=tid, reservation_id=res["id"] if res else None, guest_name=clean(request.form.get("guest"), 80) or f"Table {tb['label']}",
                                    created_by=g.user["id"], notes=clean(request.form.get("notes"), 240), placed_via="waiter")
                if res:
                    db.run("UPDATE reservations SET status='checked_in' WHERE id=?", (res["id"],))
                flash("Order sent to the bar and kitchen.", "ok")
        except OrderError as e:
            flash(str(e), "error")
        return redirect(url_for("waiter.table", tid=tid))
    items = db.q("SELECT * FROM order_items WHERE order_id=?", (o["id"],)) if o else []
    menu = db.q("SELECT m.*, s.qty FROM menu_items m LEFT JOIN stock_items s ON s.id=m.stock_item_id WHERE m.available=1 ORDER BY m.sort")
    return render_template("panel/waiter_table.html", tb=tb, o=o, items=items, menu=menu, paid=orders.paid_amount(o["id"]) if o else 0)


def _mine_order(oid):
    o = db.one("SELECT * FROM orders WHERE id=? AND otype='dine_in'", (oid,))
    if not o:
        abort(404)
    return o


@bp.post("/order/<int:oid>/served")
def served(oid):
    o = _mine_order(oid)
    if o["status"] != "ready":
        flash("The bar and kitchen haven't marked everything ready yet.", "error")
    else:
        db.run("UPDATE order_items SET status='served' WHERE order_id=? AND status='ready'", (oid,))
        db.run("UPDATE orders SET status='served', updated_at=datetime('now') WHERE id=?", (oid,))
        orders.finish_if_done(oid)
        flash("Marked as served.", "ok")
    return redirect(url_for("waiter.table", tid=o["table_id"]))


@bp.post("/order/<int:oid>/bill")
def bill(oid):
    o = _mine_order(oid)
    db.run("UPDATE orders SET bill_requested=1 WHERE id=?", (oid,))
    flash("The cashier has been told the table wants the bill.", "ok")
    return redirect(url_for("waiter.table", tid=o["table_id"]))


@bp.post("/order/<int:oid>/cancel")
def cancel(oid):
    o = _mine_order(oid)
    if o["created_by"] != g.user["id"] or o["status"] != "new":
        flash("You can only cancel your own order before the bar or kitchen starts it.", "error")
    else:
        try:
            orders.cancel(oid, g.user["id"], "cancelled by waiter")
            security.audit("order_cancel", o["code"])
            flash("Order cancelled and stock returned.", "ok")
        except OrderError as e:
            flash(str(e), "error")
    return redirect(url_for("waiter.table", tid=o["table_id"]))
