"""Order lifecycle: create (with stock deduction), station progress, delivery, cancel."""
from collections import defaultdict

from .. import db
from ..util import code
from . import stock

ACTIVE = ("new", "preparing", "ready", "out_for_delivery", "served")


class OrderError(Exception):
    pass


def delivery_areas():
    rows = db.q("SELECT key, value FROM settings WHERE key LIKE 'area:%' ORDER BY CAST(value AS INTEGER), key")
    return {r["key"][5:]: int(r["value"]) for r in rows}


def menu_available(item):
    """A dish is orderable when it is switched on and its stock covers one portion."""
    if not item["available"]:
        return False
    if item["stock_item_id"]:
        s = db.one("SELECT qty FROM stock_items WHERE id=?", (item["stock_item_id"],))
        return bool(s) and s["qty"] + 1e-9 >= item["stock_per_sale"]
    return True


def create(lines, *, otype, status="new", user_id=None, guest_name=None, phone=None, table_id=None,
           reservation_id=None, area=None, address=None, placed_via="web", created_by=None, notes="", due_now=0):
    """lines = [(menu_item_id, qty)]. Raises OrderError if anything is unavailable."""
    merged = defaultdict(int)
    for mid, qty in lines:
        if qty > 0:
            merged[mid] += qty
    if not merged:
        raise OrderError("Add at least one item.")
    with db.transaction():
        items, need = [], defaultdict(float)
        for mid, qty in merged.items():
            it = db.one("SELECT * FROM menu_items WHERE id=?", (mid,))
            if not it or not it["available"]:
                raise OrderError("An item on your order is no longer on the menu.")
            if qty > 30:
                raise OrderError("Maximum 30 of one item per order. Call us for bigger groups.")
            items.append((it, qty))
            if it["stock_item_id"]:
                need[it["stock_item_id"]] += it["stock_per_sale"] * qty
        for sid, n in need.items():
            s = db.one("SELECT name, qty FROM stock_items WHERE id=?", (sid,))
            if s["qty"] + 1e-9 < n:
                names = ", ".join(i["name"] for i, _ in items if i["stock_item_id"] == sid)
                raise OrderError(f"Sorry, {names} is sold out or not enough is left.")
        fee = 0
        if otype == "delivery":
            areas = delivery_areas()
            if area not in areas:
                raise OrderError("Choose a delivery area from the list.")
            fee = areas[area]
            if not address:
                raise OrderError("Add a delivery address or landmark.")
        subtotal = sum(i["price"] * q for i, q in items)
        oc = code("O")
        oid = db.run(
            "INSERT INTO orders(code,user_id,guest_name,phone,otype,table_id,reservation_id,area,address,delivery_fee,placed_via,"
            "status,subtotal,total,due_now,created_by,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (oc, user_id, guest_name, phone, otype, table_id, reservation_id, area, address, fee, placed_via, status,
             subtotal, subtotal + fee, due_now, created_by, notes))
        for it, q in items:
            db.run("INSERT INTO order_items(order_id,menu_item_id,name,price,qty,station,stock_item_id,stock_qty) VALUES(?,?,?,?,?,?,?,?)",
                   (oid, it["id"], it["name"], it["price"], q, it["station"], it["stock_item_id"], it["stock_per_sale"] * q))
        for sid, n in need.items():
            stock.remove(sid, n, "sale", oc, "order", created_by)
        return oid


def add_items(order_id, lines, user_id):
    order = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    if not order or order["status"] in ("cancelled", "delivered", "closed"):
        raise OrderError("This order is closed.")
    with db.transaction():
        extra = 0
        for mid, qty in lines:
            if qty <= 0:
                continue
            it = db.one("SELECT * FROM menu_items WHERE id=?", (mid,))
            if not it or not menu_available(it):
                raise OrderError(f"{it['name'] if it else 'Item'} is not available right now.")
            if it["stock_item_id"]:
                stock.remove(it["stock_item_id"], it["stock_per_sale"] * qty, "sale", order["code"], "added item", user_id)
            db.run("INSERT INTO order_items(order_id,menu_item_id,name,price,qty,station,stock_item_id,stock_qty) VALUES(?,?,?,?,?,?,?,?)",
                   (order_id, it["id"], it["name"], it["price"], qty, it["station"], it["stock_item_id"], it["stock_per_sale"] * qty))
            extra += it["price"] * qty
        if extra:
            db.run("UPDATE orders SET subtotal=subtotal+?, total=total+?, status=CASE WHEN status IN ('ready','served') THEN 'preparing' ELSE status END, "
                   "updated_at=datetime('now') WHERE id=?", (extra, extra, order_id))


def paid_amount(order_id):
    return db.one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE order_id=? AND status='success'", (order_id,))["s"]


def recompute(order_id):
    order = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    if order["status"] not in ("new", "preparing", "ready"):
        return
    st = [r["status"] for r in db.q("SELECT status FROM order_items WHERE order_id=? AND status!='cancelled'", (order_id,))]
    if not st:
        return
    if all(s in ("ready", "served") for s in st):
        new = "ready"
    elif any(s in ("preparing", "ready") for s in st):
        new = "preparing"
    else:
        new = "new"
    if new != order["status"]:
        db.run("UPDATE orders SET status=?, updated_at=datetime('now') WHERE id=?", (new, order_id))


def set_item_status(item_id, new, station):
    row = db.one("SELECT oi.*, o.status ostatus FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.id=?", (item_id,))
    if not row or row["station"] != station or row["ostatus"] not in ("new", "preparing", "ready"):
        return False
    flow = {"new": ("preparing",), "preparing": ("ready",), "ready": ()}
    if new not in flow.get(row["status"], ()):
        return False
    db.run("UPDATE order_items SET status=? WHERE id=?", (new, item_id))
    recompute(row["order_id"])
    return True


def cancel(order_id, user_id, reason=""):
    with db.transaction():
        o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
        if not o or o["status"] in ("cancelled", "delivered", "closed"):
            raise OrderError("This order cannot be cancelled.")
        for it in db.q("SELECT * FROM order_items WHERE order_id=? AND status!='cancelled'", (order_id,)):
            # only untouched items go back on the shelf; anything already being prepared is spent
            if it["stock_item_id"] and it["status"] == "new":
                stock.put_back(it["stock_item_id"], it["stock_qty"], o["code"], reason or "order cancelled")
        db.run("UPDATE order_items SET status='cancelled' WHERE order_id=?", (order_id,))
        db.run("UPDATE orders SET status='cancelled', updated_at=datetime('now') WHERE id=?", (order_id,))


def expire_unpaid(minutes=30):
    """Release stock held by online orders whose payment never arrived."""
    for o in db.q("SELECT id FROM orders WHERE status='awaiting_payment' AND created_at < datetime('now', ?)", (f"-{minutes} minutes",)):
        try:
            cancel(o["id"], None, "payment not received")
        except OrderError:
            pass


def finish_if_done(order_id):
    o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    if o["status"] in ("delivered", "served") and paid_amount(order_id) >= o["total"]:
        db.run("UPDATE orders SET status='closed', updated_at=datetime('now') WHERE id=?", (order_id,))
