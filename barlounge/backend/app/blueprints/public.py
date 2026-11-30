"""Public website: home, menu, cart & checkout, rooms, reservations, contact."""
import math
from urllib.parse import quote

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from .. import db, security
from ..config import BIZ, COUNTIES, PAYMENT_METHODS
from ..services import orders, payments, reservations
from ..services.cards import CardError
from ..services.mpesa import MpesaError
from ..services.orders import OrderError
from ..services.reservations import BookingError
from ..util import clean, kes, norm_phone, parse_date, to_int, today, EMAIL_RE

bp = Blueprint("public", __name__)


def menu_rows():
    rows = db.q("SELECT m.*, s.qty stock_qty FROM menu_items m LEFT JOIN stock_items s ON s.id=m.stock_item_id ORDER BY m.sort")
    out = []
    for r in rows:
        d = dict(r)
        d["orderable"] = orders.menu_available(r)
        out.append(d)
    return out


@bp.get("/")
def home():
    items = [m for m in menu_rows() if m["featured"]]
    rooms = db.q("SELECT * FROM rooms WHERE active=1 ORDER BY rate")
    return render_template("public/home.html", items=items, rooms=rooms)


@bp.get("/menu")
def menu():
    cat = request.args.get("c", "")
    rows = menu_rows()
    cats = list(dict.fromkeys(r["category"] for r in rows))
    if cat in cats:
        rows = [r for r in rows if r["category"] == cat]
    grouped = {}
    for r in rows:
        grouped.setdefault(r["category"], []).append(r)
    return render_template("public/menu.html", grouped=grouped, cats=cats, active=cat)


@bp.get("/rooms")
def rooms():
    return render_template("public/rooms.html", rooms=db.q("SELECT * FROM rooms WHERE active=1 ORDER BY rate"),
                           pct=db.setting("room_deposit_pct", "30"))


# ---- cart -------------------------------------------------------------------
def _cart_lines():
    cart = session.get("cart", {})
    lines, total = [], 0
    for sid, qty in cart.items():
        it = db.one("SELECT * FROM menu_items WHERE id=?", (to_int(sid),))
        if it and it["available"]:
            lines.append({"item": it, "qty": qty, "sum": it["price"] * qty})
            total += it["price"] * qty
    return lines, total


def _wa_link(lines, total, extra=""):
    text = "Hello Velvet, I'd like to order:\n" + "\n".join(f"{l['qty']} x {l['item']['name']} ({kes(l['sum'])})" for l in lines)
    text += f"\nTotal: {kes(total)}" + (f"\n{extra}" if extra else "") + "\nPlease confirm availability and payment."
    return f"https://wa.me/{BIZ['phone_intl']}?text={quote(text)}"


@bp.post("/cart/add")
def cart_add():
    it = db.one("SELECT * FROM menu_items WHERE id=?", (to_int(request.form.get("item")),))
    if not it or not orders.menu_available(it):
        flash("That item is sold out right now.", "error")
        return redirect(url_for("public.menu"))
    cart = session.get("cart", {})
    key = str(it["id"])
    cart[key] = min(cart.get(key, 0) + to_int(request.form.get("qty"), 1, 1, 20), 30)
    session["cart"] = cart
    flash(f"{it['name']} added to your order.", "ok")
    return redirect(security.safe_next(request.form.get("next")) or url_for("public.menu"))


@bp.get("/cart")
def cart():
    lines, total = _cart_lines()
    return render_template("public/cart.html", lines=lines, total=total, wa=_wa_link(lines, total) if lines else None)


@bp.post("/cart/update")
def cart_update():
    cart = {}
    for k, v in request.form.items():
        if k.startswith("q_"):
            n = to_int(v, 0, 0, 30)
            if n:
                cart[k[2:]] = n
    session["cart"] = cart
    return redirect(url_for("public.cart"))


@bp.get("/checkout")
@security.login_required
def checkout():
    lines, total = _cart_lines()
    if not lines:
        return redirect(url_for("public.menu"))
    return render_template("public/checkout.html", lines=lines, total=total, areas=orders.delivery_areas(),
                           pct=int(db.setting("order_deposit_pct", "30")), open_orders=db.setting("online_orders_open", "1") == "1")


@bp.post("/checkout")
@security.login_required
def checkout_post():
    if g.user["role"] != "client":
        flash("Staff accounts can't place guest orders. Use your own panel.", "error")
        return redirect(url_for("public.cart"))
    if not security.allow(f"order:{g.user['id']}", 8, 3600):
        abort(429)
    lines, total = _cart_lines()
    f = request.form
    otype, pay = f.get("otype"), f.get("pay")
    phone = norm_phone(f.get("phone"))
    if otype not in ("pickup", "delivery") or pay not in ("mpesa", "card", "later"):
        flash("Choose how you'd like to receive and pay for your order.", "error")
        return redirect(url_for("public.checkout"))
    if not phone:
        flash("Enter a valid Kenyan phone number, e.g. 0712 345 678.", "error")
        return redirect(url_for("public.checkout"))
    if db.setting("online_orders_open", "1") != "1":
        flash("Online orders are paused. Please call or WhatsApp us.", "error")
        return redirect(url_for("public.cart"))
    if pay == "later":
        total_now = total + (orders.delivery_areas().get(f.get("area"), 0) if otype == "delivery" else 0)
        due = min(total_now, math.ceil(total_now * int(db.setting("order_deposit_pct", "30")) / 100 / 10) * 10)
    else:
        due = None
    try:
        oid = orders.create([(l["item"]["id"], l["qty"]) for l in lines], otype=otype, status="awaiting_payment", user_id=g.user["id"],
                            guest_name=g.user["name"], phone=phone, area=f.get("area") if otype == "delivery" else None,
                            address=clean(f.get("address"), 240) if otype == "delivery" else None, notes=clean(f.get("notes"), 240))
    except OrderError as e:
        flash(str(e), "error")
        return redirect(url_for("public.checkout"))
    o = db.one("SELECT * FROM orders WHERE id=?", (oid,))
    due = due or o["total"]
    db.run("UPDATE orders SET due_now=? WHERE id=?", (due, oid))
    method = "card_online" if pay == "card" else "mpesa_stk"
    pid = payments.create(method=method, amount=due, purpose="order", order_id=oid, phone=phone)
    session.pop("cart", None)
    return _start_pay(pid)


def _start_pay(pid):
    try:
        url = payments.begin(pid, g.user["email"])
    except (MpesaError, CardError) as e:
        flash(str(e), "error")
        return redirect(url_for("payments.status", pid=pid))
    return redirect(url) if url else redirect(url_for("payments.status", pid=pid))


@bp.get("/order/<code>")
@security.login_required
def order_track(code):
    o = db.one("SELECT * FROM orders WHERE code=? AND user_id=?", (code, g.user["id"]))
    if not o:
        abort(404)
    items = db.q("SELECT * FROM order_items WHERE order_id=?", (o["id"],))
    return render_template("public/order.html", o=o, items=items, paid=orders.paid_amount(o["id"]),
                           pay=db.one("SELECT id FROM payments WHERE order_id=? AND status='pending' ORDER BY id DESC", (o["id"],)))


# ---- reservations ---------------------------------------------------------------
@bp.get("/reserve")
def reserve():
    kind = "room" if request.args.get("kind") == "room" else "table"
    a = request.args
    guests = to_int(a.get("guests"), 2, 1, 20)
    ctx = dict(kind=kind, guests=guests, counties=COUNTIES, slots=reservations.SLOTS, today=today().isoformat(),
               day=a.get("date", ""), time=a.get("time", "20:00"), start=a.get("start", ""), end=a.get("end", ""),
               results=None, deposit_pct=db.setting("room_deposit_pct", "30"))
    if kind == "table" and parse_date(a.get("date")) and a.get("time") in reservations.SLOTS:
        ctx["results"] = reservations.free_tables(a["date"], a["time"], guests)
    if kind == "room" and parse_date(a.get("start")) and parse_date(a.get("end")):
        s, e = parse_date(a["start"]), parse_date(a["end"])
        if e > s and s >= today():
            ctx["results"] = reservations.free_rooms(a["start"], a["end"], guests)
            ctx["nights"] = (e - s).days
        else:
            flash("Check-out must be after check-in, and check-in can't be in the past.", "error")
    return render_template("public/reserve.html", **ctx)


@bp.post("/reserve")
@security.login_required
def reserve_post():
    if g.user["role"] != "client":
        flash("Please book with a guest account. Staff can book for guests from Reception.", "error")
        return redirect(url_for("public.reserve"))
    if not security.allow(f"book:{g.user['id']}", 6, 3600):
        abort(429)
    f = request.form
    kind = "room" if f.get("kind") == "room" else "table"
    phone, name = norm_phone(f.get("phone")), clean(f.get("name"), 80)
    email = clean(f.get("email"), 120) or g.user["email"]
    back = url_for("public.reserve", kind=kind, **{k: f.get(k, "") for k in ("date", "time", "start", "end", "guests")})
    if not name or not phone or not EMAIL_RE.match(email):
        flash("Enter your name, a valid Kenyan phone number and a valid email.", "error")
        return redirect(back)
    county = f.get("county") if f.get("county") in COUNTIES else "Nairobi"
    method = "card_online" if f.get("pay") == "card" else "mpesa_stk"
    try:
        common = dict(user_id=g.user["id"], name=name, phone=phone, email=email, county=county,
                      guests=to_int(f.get("guests"), 2, 1, 20), notes=clean(f.get("notes"), 240))
        if kind == "table":
            rid = reservations.create_table(day=f.get("date"), time_=f.get("time"), table_id=to_int(f.get("choice")), **common)
        else:
            rid = reservations.create_room(start=f.get("start"), end=f.get("end"), room_id=to_int(f.get("choice")), **common)
    except BookingError as e:
        flash(str(e), "error")
        return redirect(back)
    r = db.one("SELECT * FROM reservations WHERE id=?", (rid,))
    if r["status"] == "confirmed":
        flash("Your booking is confirmed. No deposit needed for this table.", "ok")
        return redirect(url_for("public.reservation", code=r["code"]))
    pid = payments.create(method=method, amount=r["deposit_due"], purpose="deposit", reservation_id=rid, phone=phone)
    return _start_pay(pid)


@bp.get("/reservation/<code>")
@security.login_required
def reservation(code):
    r = db.one("SELECT r.*, rm.name room_name, rm.tier, t.label table_label, t.zone FROM reservations r "
               "LEFT JOIN rooms rm ON rm.id=r.room_id LEFT JOIN tables_ t ON t.id=r.table_id WHERE r.code=? AND r.user_id=?", (code, g.user["id"]))
    if not r:
        abort(404)
    what = r["room_name"] if r["kind"] == "room" else f"Table {r['table_label']} ({r['zone']})"
    wa = (f"https://wa.me/{BIZ['phone_intl']}?text=" + quote(f"Hello Velvet, my booking {r['code']} for {what} on {r['start_date']} "
          f"for {r['guests']} guests. Name: {r['guest_name']}."))
    pay = db.one("SELECT id FROM payments WHERE reservation_id=? AND status='pending' ORDER BY id DESC", (r["id"],))
    return render_template("public/reservation.html", r=r, what=what, wa=wa, pay=pay)


@bp.post("/reservation/<code>/cancel")
@security.login_required
def reservation_cancel(code):
    r = db.one("SELECT * FROM reservations WHERE code=? AND user_id=?", (code, g.user["id"]))
    if not r:
        abort(404)
    try:
        refund = reservations.cancel(r["id"])
        security.audit("reservation_cancel", code)
        flash(f"Booking cancelled. {kes(refund)} will be refunded to you." if refund else "Booking cancelled. Deposits are not refundable inside 48 hours.", "ok")
    except BookingError as e:
        flash(str(e), "error")
    return redirect(url_for("public.reservation", code=code))


# ---- contact ----------------------------------------------------------------------
@bp.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        f = request.form
        if not security.allow(f"contact:{security.client_ip()}", 5, 3600):
            abort(429)
        name, msg, contact_ = clean(f.get("name"), 80), clean(f.get("message"), 1000), clean(f.get("contact"), 120)
        if not (name and msg and contact_):
            flash("Please fill in your name, how to reach you, and your message.", "error")
        else:
            db.run("INSERT INTO complaints(user_id,name,contact,subject,message) VALUES(?,?,?,?,?)",
                   (g.user["id"] if g.user else None, name, contact_, clean(f.get("subject"), 100) or "General", msg))
            flash("Thank you. A manager will respond within one business day.", "ok")
            return redirect(url_for("public.contact"))
    return render_template("public/contact.html")
