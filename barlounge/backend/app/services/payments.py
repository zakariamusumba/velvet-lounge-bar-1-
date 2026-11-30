"""One place where money is recorded, so deposits, bills and refunds all follow the same rules."""
from .. import db
from ..util import code
from . import orders


class PaymentError(Exception):
    pass


def create(*, method, amount, purpose, order_id=None, reservation_id=None, phone=None, status="pending",
           received_by=None, reference=None, note=""):
    if amount <= 0:
        raise PaymentError("Amount must be more than zero.")
    ref = reference or code("P")
    try:
        pid = db.run("INSERT INTO payments(order_id,reservation_id,purpose,method,amount,status,phone,reference,received_by,note) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (order_id, reservation_id, purpose, method, int(amount), status, phone, ref, received_by, note))
    except Exception as e:  # unique reference -> the same M-Pesa / card slip cannot be recorded twice
        raise PaymentError("That reference has already been recorded.") from e
    if status == "success":
        _settle(pid)
    return pid


def mark_success(pid, provider_ref=None):
    with db.transaction():
        p = db.one("SELECT * FROM payments WHERE id=?", (pid,))
        if not p or p["status"] == "success":
            return False
        db.run("UPDATE payments SET status='success', paid_at=datetime('now'), provider_ref=COALESCE(?,provider_ref) WHERE id=?",
               (provider_ref, pid))
        _settle(pid)
    return True


def mark_failed(pid):
    db.run("UPDATE payments SET status='failed' WHERE id=? AND status='pending'", (pid,))


def _settle(pid):
    p = db.one("SELECT * FROM payments WHERE id=?", (pid,))
    if p["status"] == "success" and not p["paid_at"]:
        db.run("UPDATE payments SET paid_at=datetime('now') WHERE id=?", (pid,))
    if p["reservation_id"] and p["purpose"] == "deposit":
        r = db.one("SELECT * FROM reservations WHERE id=?", (p["reservation_id"],))
        paid = db.one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE reservation_id=? AND purpose='deposit' AND status='success'",
                      (r["id"],))["s"]
        db.run("UPDATE reservations SET deposit_paid=?, status=CASE WHEN status='pending_deposit' AND ?>=deposit_due THEN 'confirmed' ELSE status END WHERE id=?",
               (paid, paid, r["id"]))
    if p["order_id"]:
        o = db.one("SELECT * FROM orders WHERE id=?", (p["order_id"],))
        if o["status"] == "awaiting_payment" and orders.paid_amount(o["id"]) >= o["due_now"]:
            db.run("UPDATE orders SET status='new', updated_at=datetime('now') WHERE id=?", (o["id"],))
        orders.finish_if_done(o["id"])


def refund(pid, user_id):
    with db.transaction():
        p = db.one("SELECT * FROM payments WHERE id=?", (pid,))
        if not p or p["status"] != "success":
            raise PaymentError("Only completed payments can be refunded.")
        db.run("UPDATE payments SET status='refunded', note=COALESCE(note,'')||' refunded by user '||? WHERE id=?", (user_id, pid))
        if p["reservation_id"] and p["purpose"] == "deposit":
            db.run("UPDATE reservations SET deposit_paid=MAX(deposit_paid-?,0), refund_due=0 WHERE id=?", (p["amount"], p["reservation_id"]))


def balance(order_id):
    o = db.one("SELECT total FROM orders WHERE id=?", (order_id,))
    return max(o["total"] - orders.paid_amount(order_id), 0)


def begin(pid, email):
    """Kick off an online payment. Returns a redirect URL for hosted card checkout, or None (STK prompt sent / simulate)."""
    from . import cards, mpesa
    p = db.one("SELECT * FROM payments WHERE id=?", (pid,))
    if p["method"] == "mpesa_stk":
        cid = mpesa.stk_push(p["phone"], p["amount"], p["reference"], "Velvet")
        db.run("UPDATE payments SET provider_ref=? WHERE id=?", (cid, pid))
        return None
    if p["method"] == "card_online":
        db.run("UPDATE payments SET provider_ref=? WHERE id=?", (p["reference"], pid))
        return cards.initialize(p["reference"], p["amount"], email)
    return None
