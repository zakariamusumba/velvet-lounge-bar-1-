"""Manager: trading overview, reports, menu & prices, bookings, refunds, feedback, business settings."""
import os
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..config import FRONTEND
from ..services import payments, reservations
from ..services.payments import PaymentError
from ..util import clean, parse_date, to_float, to_int, today

bp = security.panel("manager", "/manager", "manager")
DAY = "date({c},'+3 hours')"  # Kenya is UTC+3 all year; timestamps are stored in UTC


def images():
    d = FRONTEND / "static" / "img" / "menu"
    return sorted(f for f in os.listdir(d) if f.endswith((".webp", ".jpg", ".png")))


@bp.get("/")
def dashboard():
    t = today().isoformat()
    pay = db.q(f"SELECT method, SUM(amount) s, COUNT(*) n FROM payments WHERE status='success' AND {DAY.format(c='paid_at')}=? GROUP BY method", (t,))
    k = {
        "takings": sum(r["s"] for r in pay),
        "orders": db.one(f"SELECT COUNT(*) c FROM orders WHERE {DAY.format(c='created_at')}=? AND status!='cancelled' AND status!='awaiting_payment'", (t,))["c"],
        "open": db.one("SELECT COUNT(*) c FROM orders WHERE status IN ('new','preparing','ready','out_for_delivery','served')")["c"],
        "arrivals": db.one("SELECT COUNT(*) c FROM reservations WHERE start_date=? AND status IN ('confirmed','checked_in')", (t,))["c"],
        "low": db.one("SELECT COUNT(*) c FROM stock_items WHERE active=1 AND qty<=reorder_level")["c"],
        "complaints": db.one("SELECT COUNT(*) c FROM complaints WHERE status='open'")["c"],
        "refunds": db.one("SELECT COUNT(*) c FROM reservations WHERE refund_due>0")["c"],
    }
    low = db.q("SELECT * FROM stock_items WHERE active=1 AND qty<=reorder_level ORDER BY qty/NULLIF(reorder_level,0) LIMIT 6")
    return render_template("panel/mgr_home.html", k=k, pay=pay, low=low)


@bp.get("/reports")
def reports():
    end = parse_date(request.args.get("to")) or today()
    start = parse_date(request.args.get("from")) or end - timedelta(days=6)
    a, b = start.isoformat(), end.isoformat()
    days = db.q(f"SELECT {DAY.format(c='paid_at')} d, SUM(amount) s FROM payments WHERE status='success' AND purpose!='deposit_credit' "
                f"AND {DAY.format(c='paid_at')} BETWEEN ? AND ? GROUP BY d ORDER BY d", (a, b))
    methods = db.q(f"SELECT method, SUM(amount) s, COUNT(*) n FROM payments WHERE status='success' AND {DAY.format(c='paid_at')} BETWEEN ? AND ? GROUP BY method ORDER BY s DESC", (a, b))
    top = db.q(f"SELECT oi.name, SUM(oi.qty) q, SUM(oi.qty*oi.price) s FROM order_items oi JOIN orders o ON o.id=oi.order_id "
               f"WHERE o.status NOT IN ('cancelled','awaiting_payment') AND {DAY.format(c='o.created_at')} BETWEEN ? AND ? GROUP BY oi.name ORDER BY s DESC LIMIT 10", (a, b))
    types = db.q(f"SELECT otype, COUNT(*) n, SUM(total) s FROM orders WHERE status NOT IN ('cancelled','awaiting_payment') AND {DAY.format(c='created_at')} BETWEEN ? AND ? GROUP BY otype", (a, b))
    staff = db.q(f"SELECT u.name, COUNT(*) n, SUM(o.total) s FROM orders o JOIN users u ON u.id=o.created_by WHERE o.status NOT IN ('cancelled','awaiting_payment') "
                 f"AND {DAY.format(c='o.created_at')} BETWEEN ? AND ? GROUP BY u.id ORDER BY s DESC", (a, b))
    peak = max([d["s"] for d in days] or [1])
    return render_template("panel/mgr_reports.html", days=days, methods=methods, top=top, types=types, staff=staff, a=a, b=b, peak=peak,
                           total=sum(d["s"] for d in days))


# ---- menu ---------------------------------------------------------------------
@bp.get("/menu")
def menu():
    rows = db.q("SELECT m.*, s.name stock_name, s.qty FROM menu_items m LEFT JOIN stock_items s ON s.id=m.stock_item_id ORDER BY m.sort")
    return render_template("panel/mgr_menu.html", rows=rows)


@bp.route("/menu/<int:mid>", methods=["GET", "POST"])
@bp.route("/menu/new", methods=["GET", "POST"], defaults={"mid": 0})
def menu_edit(mid):
    m = db.one("SELECT * FROM menu_items WHERE id=?", (mid,)) if mid else None
    if mid and not m:
        abort(404)
    if request.method == "POST":
        f = request.form
        name, price = clean(f.get("name"), 80), to_int(f.get("price"), 0, 0, 1000000)
        cat, station, img = clean(f.get("category"), 40), f.get("station"), f.get("image")
        if not name or price <= 0 or station not in ("bar", "kitchen") or not cat or img not in images():
            flash("Name, category, station, image and a price above zero are required.", "error")
        else:
            vals = (name, cat, station, clean(f.get("description"), 400), price, img, to_int(f.get("stock_item")) or None,
                    to_float(f.get("per_sale"), 1) or 1, 1 if f.get("available") else 0, 1 if f.get("featured") else 0)
            if m:
                db.run("UPDATE menu_items SET name=?,category=?,station=?,description=?,price=?,image=?,stock_item_id=?,stock_per_sale=?,available=?,featured=? WHERE id=?", vals + (mid,))
            else:
                slug = "-".join(name.lower().split()) + "-" + str(to_int(os.urandom(2).hex(), 0, 0) % 997)
                db.run("INSERT INTO menu_items(name,category,station,description,price,image,stock_item_id,stock_per_sale,available,featured,slug,sort) VALUES(?,?,?,?,?,?,?,?,?,?,?,99)", vals + (slug,))
            security.audit("menu_saved", name)
            flash("Menu item saved.", "ok")
            return redirect(url_for("manager.menu"))
    return render_template("panel/mgr_menu_form.html", m=m, images=images(), stock=db.q("SELECT id,name,unit FROM stock_items WHERE active=1 ORDER BY name"))


# ---- rooms & tables -----------------------------------------------------------------
@bp.get("/spaces")
def spaces():
    return render_template("panel/mgr_spaces.html", rooms=db.q("SELECT * FROM rooms ORDER BY rate"), tables=db.q("SELECT * FROM tables_ ORDER BY zone, label"))


@bp.post("/spaces/room/<int:rid>")
def room_save(rid):
    f = request.form
    db.run("UPDATE rooms SET rate=?, capacity=?, active=? WHERE id=?", (to_int(f.get("rate"), 0, 1000, 500000), to_int(f.get("capacity"), 2, 1, 12), 1 if f.get("active") else 0, rid))
    security.audit("room_rate", f"{rid}={f.get('rate')}")
    flash("Room updated.", "ok")
    return redirect(url_for("manager.spaces"))


@bp.post("/spaces/table/<int:tid>")
def table_save(tid):
    f = request.form
    db.run("UPDATE tables_ SET seats=?, deposit=?, active=? WHERE id=?", (to_int(f.get("seats"), 2, 1, 30), to_int(f.get("deposit"), 0, 0, 100000), 1 if f.get("active") else 0, tid))
    flash("Table updated.", "ok")
    return redirect(url_for("manager.spaces"))


@bp.post("/spaces/table")
def table_add():
    f = request.form
    label = clean(f.get("label"), 10).upper()
    if not label or db.one("SELECT 1 FROM tables_ WHERE label=?", (label,)):
        flash("Give the table a unique label.", "error")
    else:
        db.run("INSERT INTO tables_(label,zone,seats,deposit) VALUES(?,?,?,?)", (label, clean(f.get("zone"), 40) or "Main bar", to_int(f.get("seats"), 2, 1, 30), to_int(f.get("deposit"), 0, 0, 100000)))
        flash("Table added.", "ok")
    return redirect(url_for("manager.spaces"))


# ---- bookings / payments / refunds -----------------------------------------------
@bp.get("/bookings")
def bookings():
    st = request.args.get("status", "")
    rows = db.q("SELECT r.*, rm.name room_name, t.label table_label FROM reservations r LEFT JOIN rooms rm ON rm.id=r.room_id LEFT JOIN tables_ t ON t.id=r.table_id "
                "WHERE (?='' OR r.status=?) ORDER BY r.start_date DESC, r.id DESC LIMIT 200", (st, st))
    return render_template("panel/mgr_bookings.html", rows=rows, st=st)


@bp.post("/bookings/<int:rid>/cancel")
def booking_cancel(rid):
    try:
        reservations.cancel(rid, by_guest=False)
        flash("Booking cancelled.", "ok")
    except reservations.BookingError as e:
        flash(str(e), "error")
    return redirect(url_for("manager.bookings"))


@bp.get("/payments")
def payments():
    rows = db.q("SELECT p.*, o.code ocode, r.code rcode FROM payments p LEFT JOIN orders o ON o.id=p.order_id LEFT JOIN reservations r ON r.id=p.reservation_id ORDER BY p.id DESC LIMIT 150")
    owed = db.q("SELECT * FROM reservations WHERE refund_due>0")
    return render_template("panel/mgr_payments.html", rows=rows, owed=owed)


@bp.post("/payments/<int:pid>/refund")
def refund(pid):
    try:
        payments.refund(pid, g.user["id"])
        security.audit("refund", f"payment {pid}")
        flash("Marked as refunded. Send the money back through the original channel.", "ok")
    except PaymentError as e:
        flash(str(e), "error")
    return redirect(url_for("manager.payments"))


@bp.post("/bookings/<int:rid>/refund-done")
def refund_done(rid):
    db.run("UPDATE reservations SET refund_due=0 WHERE id=?", (rid,))
    security.audit("refund_settled", f"reservation {rid}")
    return redirect(url_for("manager.payments"))


@bp.get("/stock")
def stock():
    rows = db.q("SELECT s.*, (s.qty*s.last_cost) value FROM stock_items s WHERE active=1 ORDER BY (s.qty<=s.reorder_level) DESC, s.category, s.name")
    counts = db.q("SELECT c.*, u.name who FROM stock_counts c LEFT JOIN users u ON u.id=c.counted_by ORDER BY c.id DESC LIMIT 10")
    return render_template("panel/mgr_stock.html", rows=rows, counts=counts, value=sum(r["value"] for r in rows))


@bp.get("/staff")
def staff():
    rows = db.q("SELECT u.name, u.role, a.clock_in, a.clock_out FROM attendance a JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 100")
    return render_template("panel/mgr_staff.html", rows=rows)


@bp.route("/complaints", methods=["GET", "POST"])
def complaints():
    if request.method == "POST":
        db.run("UPDATE complaints SET response=?, status='resolved', handled_by=? WHERE id=?", (clean(request.form.get("response"), 800), g.user["id"], to_int(request.form.get("id"))))
        flash("Response saved.", "ok")
        return redirect(url_for("manager.complaints"))
    return render_template("panel/mgr_complaints.html", rows=db.q("SELECT * FROM complaints ORDER BY status='open' DESC, id DESC LIMIT 100"))


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        f = request.form
        db.set_setting("room_deposit_pct", to_int(f.get("room_deposit_pct"), 30, 0, 100))
        db.set_setting("order_deposit_pct", to_int(f.get("order_deposit_pct"), 30, 0, 100))
        db.set_setting("online_orders_open", "1" if f.get("online_orders_open") else "0")
        for k, v in f.items():
            if k.startswith("area_"):
                db.set_setting("area:" + k[5:], to_int(v, 0, 0, 5000))
        new = clean(f.get("new_area"), 40)
        if new:
            db.set_setting("area:" + new, to_int(f.get("new_fee"), 500, 0, 5000))
        security.audit("settings_saved")
        flash("Settings saved.", "ok")
        return redirect(url_for("manager.settings"))
    from ..services.orders import delivery_areas
    return render_template("panel/mgr_settings.html", areas=delivery_areas(), s={k: db.setting(k) for k in ("room_deposit_pct", "order_deposit_pct", "online_orders_open")})
