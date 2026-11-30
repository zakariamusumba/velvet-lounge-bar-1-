"""Storekeeper: levels, receiving, issuing, write-offs, expiry, suppliers and the closing count."""
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, security
from ..services import stock
from ..services.stock import StockError
from ..util import clean, parse_date, to_float, to_int, today

bp = security.panel("stockroom", "/stock", "storekeeper")


def _items():
    return db.q("SELECT id,name,unit,qty FROM stock_items WHERE active=1 ORDER BY category, name")


@bp.get("/")
def levels():
    rows = stock.levels(request.args.get("q", ""))
    return render_template("panel/stk_levels.html", rows=rows, q=request.args.get("q", ""), value=sum(r["qty"] * r["last_cost"] for r in rows))


@bp.get("/sheet")
def sheet():
    return render_template("panel/stk_sheet.html", rows=stock.daily_sheet(), day=today().isoformat())


@bp.route("/receive", methods=["GET", "POST"])
def receive():
    if request.method == "POST":
        f = request.form
        item = to_int(f.get("item"))
        qty, cost = to_float(f.get("qty")), to_float(f.get("cost"))
        exp = f.get("expiry") or None
        if exp and not parse_date(exp):
            flash("Expiry date isn't valid.", "error")
        else:
            try:
                stock.receive(item, qty, cost, exp, clean(f.get("ref"), 40), to_int(f.get("supplier")) or None, g.user["id"], clean(f.get("note"), 120))
                security.audit("stock_in", f"item {item} +{qty}")
                flash("Stock received and added to the shelf.", "ok")
                return redirect(url_for("stockroom.receive"))
            except StockError as e:
                flash(str(e), "error")
    recent = db.q("SELECT m.*, s.name, s.unit FROM stock_moves m JOIN stock_items s ON s.id=m.item_id WHERE m.kind='in' ORDER BY m.id DESC LIMIT 8")
    return render_template("panel/stk_receive.html", items=_items(), suppliers=db.q("SELECT * FROM suppliers WHERE active=1 ORDER BY name"), recent=recent)


@bp.route("/issue", methods=["GET", "POST"])
def issue():
    if request.method == "POST":
        f = request.form
        kind = f.get("kind")
        if kind not in ("issue", "waste", "breakage"):
            abort(400)
        try:
            stock.remove(to_int(f.get("item")), to_float(f.get("qty")), kind, "", clean(f.get("note"), 160), g.user["id"])
            security.audit("stock_out", f"{kind} item {f.get('item')} -{f.get('qty')}")
            flash("Stock issued out.", "ok")
            return redirect(url_for("stockroom.issue"))
        except StockError as e:
            flash(str(e), "error")
    recent = db.q("SELECT m.*, s.name, s.unit FROM stock_moves m JOIN stock_items s ON s.id=m.item_id WHERE m.kind IN ('issue','waste','breakage') ORDER BY m.id DESC LIMIT 8")
    return render_template("panel/stk_issue.html", items=_items(), recent=recent)


@bp.route("/count", methods=["GET", "POST"])
def count():
    """Closing count: type what is on the shelf; differences are booked as variances."""
    items = db.q("SELECT * FROM stock_items WHERE active=1 ORDER BY category, name")
    if request.method == "POST":
        counts = {i["id"]: to_float(request.form.get(f"c_{i['id']}"), i["qty"]) for i in items if request.form.get(f"c_{i['id']}", "") != ""}
        if not counts:
            flash("Enter at least one counted quantity.", "error")
        else:
            cid = stock.close_count(counts, g.user["id"], clean(request.form.get("note"), 200))
            security.audit("stock_count", f"count {cid}")
            return redirect(url_for("stockroom.count_result", cid=cid))
    return render_template("panel/stk_count.html", items=items)


@bp.get("/count/<int:cid>")
def count_result(cid):
    c = db.one("SELECT * FROM stock_counts WHERE id=?", (cid,))
    if not c:
        abort(404)
    lines = db.q("SELECT l.*, s.name, s.unit, s.last_cost FROM stock_count_lines l JOIN stock_items s ON s.id=l.item_id WHERE l.count_id=? ORDER BY s.name", (cid,))
    return render_template("panel/stk_count_result.html", c=c, lines=lines)


@bp.get("/expiry")
def expiry():
    soon = (today() + timedelta(days=30)).isoformat()
    rows = db.q("SELECT b.*, s.name, s.unit FROM stock_batches b JOIN stock_items s ON s.id=b.item_id WHERE b.qty_left>0 AND b.expiry IS NOT NULL AND b.expiry<=? ORDER BY b.expiry", (soon,))
    return render_template("panel/stk_expiry.html", rows=rows, today=today().isoformat())


@bp.post("/expiry/<int:bid>/writeoff")
def expiry_writeoff(bid):
    b = db.one("SELECT * FROM stock_batches WHERE id=? AND qty_left>0", (bid,))
    if b:
        with db.transaction():
            db.run("UPDATE stock_batches SET qty_left=0 WHERE id=?", (bid,))
            db.run("UPDATE stock_items SET qty=ROUND(MAX(qty-?,0),4) WHERE id=?", (b["qty_left"], b["item_id"]))
            db.run("INSERT INTO stock_moves(item_id,kind,qty,ref,note,user_id) VALUES(?,'waste',?,?,'expired',?)", (b["item_id"], -b["qty_left"], b["ref"], g.user["id"]))
        flash("Expired batch written off.", "ok")
    return redirect(url_for("stockroom.expiry"))


@bp.route("/suppliers", methods=["GET", "POST"])
def suppliers():
    if request.method == "POST":
        f = request.form
        if clean(f.get("name")):
            db.run("INSERT INTO suppliers(name,contact,phone,email) VALUES(?,?,?,?)", (clean(f.get("name"), 80), clean(f.get("contact"), 80), clean(f.get("phone"), 30), clean(f.get("email"), 120)))
            flash("Supplier added.", "ok")
        return redirect(url_for("stockroom.suppliers"))
    return render_template("panel/stk_suppliers.html", rows=db.q("SELECT * FROM suppliers ORDER BY name"))


@bp.route("/item", methods=["GET", "POST"])
def item_new():
    if request.method == "POST":
        f = request.form
        name = clean(f.get("name"), 80)
        if not name or db.one("SELECT 1 FROM stock_items WHERE name=?", (name,)):
            flash("Give the item a unique name.", "error")
        else:
            db.run("INSERT INTO stock_items(name,unit,category,reorder_level) VALUES(?,?,?,?)", (name, clean(f.get("unit"), 12) or "pcs", clean(f.get("category"), 30) or "Bar", to_float(f.get("reorder"))))
            flash("Item created. Receive stock to put it on the shelf.", "ok")
            return redirect(url_for("stockroom.receive"))
    return render_template("panel/stk_item.html")


@bp.get("/ledger")
def ledger():
    rows = db.q("SELECT m.*, s.name, s.unit, u.name who FROM stock_moves m JOIN stock_items s ON s.id=m.item_id LEFT JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 200")
    return render_template("panel/stk_ledger.html", rows=rows)
