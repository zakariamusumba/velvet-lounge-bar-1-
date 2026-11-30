"""Cashier: settle bills with any payment method, apply deposit credit, print receipts, close the shift."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..config import CASHIER_METHODS
from ..services import orders, payments
from ..services.mpesa import MpesaError
from ..services.payments import PaymentError
from ..util import clean, norm_phone, to_int

bp = security.panel("cashier", "/cashier", "cashier")
MPESA_CODE = re.compile(r"^[A-Z0-9]{10}$")


@bp.get("/")
def dashboard():
    rows = db.q("SELECT o.*, t.label tl, COALESCE((SELECT SUM(amount) FROM payments p WHERE p.order_id=o.id AND p.status='success'),0) paid "
                "FROM orders o LEFT JOIN tables_ t ON t.id=o.table_id WHERE o.status IN ('new','preparing','ready','out_for_delivery','served','delivered') "
                "ORDER BY o.bill_requested DESC, o.id DESC")
    rows = [r for r in rows if r["paid"] < r["total"]]
    return render_template("panel/cash_home.html", rows=rows)


@bp.route("/order/<int:oid>", methods=["GET", "POST"])
def order(oid):
    o = db.one("SELECT o.*, t.label tl FROM orders o LEFT JOIN tables_ t ON t.id=o.table_id WHERE o.id=?", (oid,))
    if not o:
        abort(404)
    if request.method == "POST":
        _take_payment(o)
        return redirect(url_for("cashier.order", oid=oid))
    items = db.q("SELECT * FROM order_items WHERE order_id=? AND status!='cancelled'", (oid,))
    pays = db.q("SELECT p.*, u.name who FROM payments p LEFT JOIN users u ON u.id=p.received_by WHERE p.order_id=? ORDER BY p.id", (oid,))
    credit = 0
    if o["reservation_id"]:
        r = db.one("SELECT deposit_paid, credit_used FROM reservations WHERE id=?", (o["reservation_id"],))
        credit = max(r["deposit_paid"] - r["credit_used"], 0)
    return render_template("panel/cash_order.html", o=o, items=items, pays=pays, paid=orders.paid_amount(oid), credit=credit, methods=CASHIER_METHODS)


def _take_payment(o):
    f = request.form
    bal = payments.balance(o["id"])
    amount = to_int(f.get("amount"), 0, 0, 10_000_000)
    method = f.get("method")
    try:
        if f.get("apply_credit"):
            r = db.one("SELECT * FROM reservations WHERE id=?", (o["reservation_id"],))
            avail = max(r["deposit_paid"] - r["credit_used"], 0) if r else 0
            use = min(avail, bal)
            if use <= 0:
                raise PaymentError("No deposit credit left to apply.")
            with db.transaction():
                payments.create(method="deposit_credit", amount=use, purpose="bill", order_id=o["id"], status="success", received_by=g.user["id"])
                db.run("UPDATE reservations SET credit_used=credit_used+? WHERE id=?", (use, r["id"]))
            flash(f"Deposit credit of KES {use:,} applied.", "ok")
            return
        if method not in CASHIER_METHODS:
            raise PaymentError("Choose a payment method.")
        if amount <= 0 or amount > bal:
            raise PaymentError(f"Enter an amount between 1 and {bal:,}.")
        ref = clean(f.get("reference"), 40).upper() or None
        if method == "mpesa_manual" and not (ref and MPESA_CODE.match(ref)):
            raise PaymentError("Enter the 10-character M-Pesa confirmation code from the customer's message.")
        if method in ("bank_transfer", "airtel_money") and not ref:
            raise PaymentError("Enter the transaction reference.")
        if method == "mpesa_stk":
            phone = norm_phone(f.get("phone") or o["phone"])
            if not phone:
                raise PaymentError("Enter the customer's M-Pesa number.")
            pid = payments.create(method=method, amount=amount, purpose="bill", order_id=o["id"], phone=phone, received_by=g.user["id"])
            payments.begin(pid, "")
            flash("M-Pesa prompt sent. This page will show Paid once the customer enters their PIN.", "ok")
        else:
            payments.create(method=method, amount=amount, purpose="bill", order_id=o["id"], status="success", received_by=g.user["id"], reference=ref)
            security.audit("payment", f"{o['code']} {method} {amount}")
            flash("Payment recorded.", "ok")
    except (PaymentError, MpesaError) as e:
        flash(str(e), "error")


@bp.get("/receipt/<int:oid>")
def receipt(oid):
    o = db.one("SELECT o.*, t.label tl FROM orders o LEFT JOIN tables_ t ON t.id=o.table_id WHERE o.id=?", (oid,))
    if not o:
        abort(404)
    return render_template("panel/receipt.html", o=o, items=db.q("SELECT * FROM order_items WHERE order_id=? AND status!='cancelled'", (oid,)),
                           pays=db.q("SELECT * FROM payments WHERE order_id=? AND status='success'", (oid,)), back=url_for("cashier.order", oid=oid))


@bp.get("/report")
def report():
    mine = request.args.get("all") != "1"
    uid = g.user["id"] if mine else None
    rows = db.q("SELECT method, COUNT(*) n, SUM(amount) s FROM payments WHERE status='success' AND date(paid_at,'+3 hours')=date('now','+3 hours') "
                "AND (? IS NULL OR received_by=?) GROUP BY method ORDER BY s DESC", (uid, uid))
    return render_template("panel/cash_report.html", rows=rows, total=sum(r["s"] for r in rows), mine=mine)
