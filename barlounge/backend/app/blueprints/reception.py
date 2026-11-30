"""Reception: arrivals, check-in/out, bookings for phone & walk-in guests, phone/WhatsApp orders, pickups."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..config import COUNTIES
from ..services import orders, payments, reservations
from ..services.orders import OrderError
from ..services.payments import PaymentError
from ..util import clean, kes, norm_phone, parse_date, to_int, today

bp = security.panel("reception", "/reception", "reception")
DEPOSIT_METHODS = ["cash", "mpesa_stk", "mpesa_manual", "card_pos", "bank_transfer", "airtel_money"]


@bp.get("/")
def dashboard():
    t = today().isoformat()
    q = request.args.get("q", "").strip()
    sql = ("SELECT r.*, rm.name room_name, t.label table_label, t.zone FROM reservations r LEFT JOIN rooms rm ON rm.id=r.room_id "
           "LEFT JOIN tables_ t ON t.id=r.table_id WHERE ")
    if q:
        rows = db.q(sql + "(r.code LIKE ? OR r.phone LIKE ? OR r.guest_name LIKE ?) ORDER BY r.start_date DESC LIMIT 40", (f"%{q}%",) * 3)
    else:
        rows = db.q(sql + "(r.start_date=? OR (r.status='checked_in' AND r.kind='room')) AND r.status IN ('pending_deposit','confirmed','checked_in') ORDER BY r.start_time", (t,))
    return render_template("panel/rec_home.html", rows=rows, q=q)


def _res(rid):
    r = db.one("SELECT * FROM reservations WHERE id=?", (rid,))
    if not r:
        abort(404)
    return r


@bp.post("/res/<int:rid>/checkin")
def checkin(rid):
    r = _res(rid)
    if r["status"] != "confirmed":
        flash("Only confirmed bookings (deposit received) can be checked in.", "error")
    else:
        db.run("UPDATE reservations SET status='checked_in' WHERE id=?", (rid,))
        security.audit("checkin", r["code"])
        flash(f"{r['guest_name']} checked in.", "ok")
    return redirect(url_for("reception.dashboard"))


@bp.post("/res/<int:rid>/noshow")
def noshow(rid):
    r = _res(rid)
    if r["status"] == "confirmed":
        db.run("UPDATE reservations SET status='no_show' WHERE id=?", (rid,))  # deposit is kept
        security.audit("no_show", r["code"])
        flash(f"Marked no-show. Deposit of {kes(r['deposit_paid'])} is retained.", "ok")
    return redirect(url_for("reception.dashboard"))


@bp.route("/res/<int:rid>/checkout", methods=["GET", "POST"])
def checkout(rid):
    r = _res(rid)
    if r["kind"] != "room" or r["status"] != "checked_in":
        abort(404)
    paid = db.one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE reservation_id=? AND status='success'", (rid,))["s"]
    due = max(r["total"] - paid, 0)
    if request.method == "POST":
        method = request.form.get("method")
        try:
            if due:
                if method not in DEPOSIT_METHODS:
                    raise PaymentError("Choose a payment method.")
                payments.create(method=method, amount=due, purpose="room_balance", reservation_id=rid, status="success" if method != "mpesa_stk" else "pending",
                                received_by=g.user["id"], reference=clean(request.form.get("reference"), 40) or None, phone=norm_phone(request.form.get("phone")))
                if method == "mpesa_stk":
                    flash("M-Pesa prompt sent. Check out once it shows as paid.", "ok")
                    return redirect(url_for("reception.checkout", rid=rid))
            db.run("UPDATE reservations SET status='completed' WHERE id=?", (rid,))
            security.audit("checkout", r["code"])
            flash("Guest checked out.", "ok")
            return redirect(url_for("reception.dashboard"))
        except PaymentError as e:
            flash(str(e), "error")
    return render_template("panel/rec_checkout.html", r=r, paid=paid, due=due, methods=DEPOSIT_METHODS)


@bp.route("/book", methods=["GET", "POST"])
def book():
    a = request.values
    kind = "room" if a.get("kind") == "room" else "table"
    ctx = dict(kind=kind, counties=COUNTIES, slots=reservations.SLOTS, today=today().isoformat(), results=None, methods=DEPOSIT_METHODS,
               guests=to_int(a.get("guests"), 2, 1, 20), day=a.get("date", ""), time=a.get("time", "20:00"), start=a.get("start", ""), end=a.get("end", ""))
    if request.method == "POST" and request.form.get("choice"):
        f = request.form
        phone = norm_phone(f.get("phone"))
        if not phone or not clean(f.get("name")):
            flash("Enter the guest's name and a valid phone number.", "error")
        else:
            try:
                common = dict(user_id=None, name=clean(f.get("name"), 80), phone=phone, email=clean(f.get("email"), 120), county=f.get("county") if f.get("county") in COUNTIES else "Nairobi",
                              guests=ctx["guests"], notes=clean(f.get("notes"), 240))
                rid = (reservations.create_table(day=f.get("date"), time_=f.get("time"), table_id=to_int(f.get("choice")), **common) if kind == "table"
                       else reservations.create_room(start=f.get("start"), end=f.get("end"), room_id=to_int(f.get("choice")), **common))
                r = db.one("SELECT * FROM reservations WHERE id=?", (rid,))
                m = f.get("method")
                if r["deposit_due"] and m in DEPOSIT_METHODS:
                    payments.create(method=m, amount=r["deposit_due"], purpose="deposit", reservation_id=rid, phone=phone,
                                    status="pending" if m == "mpesa_stk" else "success", received_by=g.user["id"], reference=clean(f.get("reference"), 40) or None)
                    if m == "mpesa_stk":
                        payments.begin(db.one("SELECT id FROM payments WHERE reservation_id=? ORDER BY id DESC", (rid,))["id"], "")
                security.audit("booking_by_staff", r["code"])
                flash(f"Booking {r['code']} created.", "ok")
                return redirect(url_for("reception.dashboard", q=r["code"]))
            except Exception as e:
                flash(str(e), "error")
    if kind == "table" and parse_date(a.get("date")) and a.get("time") in reservations.SLOTS:
        ctx["results"] = reservations.free_tables(a["date"], a["time"], ctx["guests"])
    if kind == "room" and parse_date(a.get("start")) and parse_date(a.get("end")) and a["end"] > a["start"]:
        ctx["results"] = reservations.free_rooms(a["start"], a["end"], ctx["guests"])
    return render_template("panel/rec_book.html", **ctx)


@bp.route("/order", methods=["GET", "POST"])
def order():
    from .waiter import menu_form_lines
    if request.method == "POST":
        f = request.form
        otype = f.get("otype")
        phone = norm_phone(f.get("phone"))
        if otype not in ("pickup", "delivery") or not phone:
            flash("Choose pickup or delivery and enter a valid phone number.", "error")
        else:
            try:
                oid = orders.create(menu_form_lines(f), otype=otype, status="new", guest_name=clean(f.get("name"), 80), phone=phone,
                                    area=f.get("area") if otype == "delivery" else None, address=clean(f.get("address"), 240), placed_via=f.get("via") if f.get("via") in ("whatsapp", "phone") else "phone",
                                    created_by=g.user["id"], notes=clean(f.get("notes"), 240))
                o = db.one("SELECT code FROM orders WHERE id=?", (oid,))
                flash(f"Order {o['code']} sent to the kitchen and bar. The cashier can now request payment.", "ok")
                return redirect(url_for("reception.order"))
            except OrderError as e:
                flash(str(e), "error")
    menu = db.q("SELECT m.*, s.qty FROM menu_items m LEFT JOIN stock_items s ON s.id=m.stock_item_id WHERE m.available=1 ORDER BY m.sort")
    return render_template("panel/rec_order.html", menu=menu, areas=orders.delivery_areas())


@bp.get("/pickups")
def pickups():
    rows = db.q("SELECT o.* FROM orders o WHERE otype='pickup' AND status IN ('new','preparing','ready') ORDER BY id")
    return render_template("panel/rec_pickups.html", rows=rows, paid={r["id"]: orders.paid_amount(r["id"]) for r in rows})


@bp.post("/pickups/<int:oid>/collected")
def collected(oid):
    o = db.one("SELECT * FROM orders WHERE id=? AND otype='pickup' AND status='ready'", (oid,))
    if not o:
        flash("Only ready orders can be handed over.", "error")
    else:
        db.run("UPDATE orders SET status='delivered', updated_at=datetime('now') WHERE id=?", (oid,))
        orders.finish_if_done(oid)
        flash(f"{o['code']} handed over.", "ok")
    return redirect(url_for("reception.pickups"))
