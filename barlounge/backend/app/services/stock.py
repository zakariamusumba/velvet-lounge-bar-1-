"""Stock ledger. Quantity on hand always equals the sum of open batches (FIFO by expiry)."""
from .. import db


class StockError(Exception):
    pass


def _r(x):
    return round(x + 0.0, 4)


def receive(item_id, qty, cost, expiry, ref, supplier_id, user_id, note=""):
    if qty <= 0:
        raise StockError("Quantity must be more than zero.")
    with db.transaction():
        db.run("INSERT INTO stock_batches(item_id,qty_in,qty_left,cost,expiry,ref,supplier_id) VALUES(?,?,?,?,?,?,?)",
               (item_id, qty, qty, cost, expiry or None, ref, supplier_id))
        db.run("UPDATE stock_items SET qty=ROUND(qty+?,4), last_cost=CASE WHEN ?>0 THEN ? ELSE last_cost END WHERE id=?",
               (qty, cost, cost, item_id))
        db.run("INSERT INTO stock_moves(item_id,kind,qty,ref,note,user_id) VALUES(?,?,?,?,?,?)",
               (item_id, "in", qty, ref, note, user_id))


def remove(item_id, qty, kind, ref="", note="", user_id=None, allow_negative=False):
    """kind: sale | issue | waste | breakage | adjust_out. Takes from the batch expiring soonest."""
    if qty <= 0:
        raise StockError("Quantity must be more than zero.")
    with db.transaction():
        item = db.one("SELECT * FROM stock_items WHERE id=?", (item_id,))
        if not item:
            raise StockError("Unknown stock item.")
        if item["qty"] + 1e-9 < qty and not allow_negative:
            raise StockError(f"Only {_r(item['qty'])} {item['unit']} of {item['name']} on hand.")
        left = qty
        for b in db.q("SELECT id,qty_left FROM stock_batches WHERE item_id=? AND qty_left>0 "
                      "ORDER BY expiry IS NULL, expiry, id", (item_id,)):
            take = min(left, b["qty_left"])
            db.run("UPDATE stock_batches SET qty_left=ROUND(qty_left-?,4) WHERE id=?", (take, b["id"]))
            left = _r(left - take)
            if left <= 0:
                break
        db.run("UPDATE stock_items SET qty=ROUND(MAX(qty-?,0),4) WHERE id=?", (qty, item_id))
        db.run("INSERT INTO stock_moves(item_id,kind,qty,ref,note,user_id) VALUES(?,?,?,?,?,?)",
               (item_id, kind, -qty, ref, note, user_id))


def put_back(item_id, qty, ref, note="order cancelled"):
    """Return stock from a cancelled order as a fresh batch with no expiry."""
    with db.transaction():
        db.run("INSERT INTO stock_batches(item_id,qty_in,qty_left,cost,ref) VALUES(?,?,?,0,?)", (item_id, qty, qty, ref))
        db.run("UPDATE stock_items SET qty=ROUND(qty+?,4) WHERE id=?", (qty, item_id))
        db.run("INSERT INTO stock_moves(item_id,kind,qty,ref,note) VALUES(?,?,?,?,?)", (item_id, "return", qty, ref, note))


def close_count(counts, user_id, note=""):
    """Ending stock. counts = {item_id: counted_qty}. Records variances and aligns the system to the shelf."""
    with db.transaction():
        cid = db.run("INSERT INTO stock_counts(counted_by,note) VALUES(?,?)", (user_id, note))
        total = 0.0
        for item_id, counted in counts.items():
            item = db.one("SELECT * FROM stock_items WHERE id=?", (item_id,))
            if not item:
                continue
            expected = item["qty"]
            db.run("INSERT INTO stock_count_lines(count_id,item_id,expected,counted) VALUES(?,?,?,?)",
                   (cid, item_id, expected, counted))
            diff = _r(counted - expected)
            if abs(diff) < 1e-6:
                continue
            total += diff * item["last_cost"]
            if diff > 0:
                db.run("INSERT INTO stock_batches(item_id,qty_in,qty_left,cost,ref) VALUES(?,?,?,?,?)",
                       (item_id, diff, diff, item["last_cost"], f"COUNT-{cid}"))
                db.run("UPDATE stock_items SET qty=ROUND(qty+?,4) WHERE id=?", (diff, item_id))
                db.run("INSERT INTO stock_moves(item_id,kind,qty,ref,note,user_id) VALUES(?,?,?,?,?,?)",
                       (item_id, "count", diff, f"COUNT-{cid}", "closing count surplus", user_id))
            else:
                remove(item_id, -diff, "count", f"COUNT-{cid}", "closing count shortage", user_id)
        db.run("UPDATE stock_counts SET value_variance=? WHERE id=?", (round(total), cid))
    return cid


def levels(search=""):
    like = f"%{search}%"
    return db.q("SELECT s.*, sp.name supplier FROM stock_items s LEFT JOIN suppliers sp ON sp.id=s.supplier_id "
                "WHERE s.active=1 AND s.name LIKE ? ORDER BY s.category, s.name", (like,))


def daily_sheet():
    """Opening / received / issued / sold / closing for today, worked back from the ledger."""
    rows = []
    for it in db.q("SELECT * FROM stock_items WHERE active=1 ORDER BY category, name"):
        m = {r["kind"]: r["s"] for r in db.q(
            "SELECT kind, SUM(qty) s FROM stock_moves WHERE item_id=? AND date(created_at,'+3 hours')=date('now','+3 hours') GROUP BY kind",
            (it["id"],))}
        net = sum(m.values())
        rows.append({"item": it, "opening": _r(it["qty"] - net), "received": _r(m.get("in", 0) + m.get("return", 0)),
                     "sold": _r(-m.get("sale", 0)), "issued": _r(-(m.get("issue", 0) + m.get("waste", 0) + m.get("breakage", 0))),
                     "adjust": _r(m.get("count", 0) + m.get("adjust_out", 0)), "closing": it["qty"]})
    return rows
