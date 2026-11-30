"""Bar and kitchen queues. Each station can only see and move its own items."""
from types import SimpleNamespace

from flask import flash, redirect, render_template, request, url_for

from .. import db, security
from ..services import orders


def make(name, prefix, role, title):
    bp = security.panel(name, prefix, role)

    @bp.get("/", endpoint="board")
    def board():
        rows = db.q("SELECT oi.*, o.code, o.otype, o.notes, o.created_at, o.status ostatus, t.label tl, o.guest_name FROM order_items oi "
                    "JOIN orders o ON o.id=oi.order_id LEFT JOIN tables_ t ON t.id=o.table_id "
                    "WHERE oi.station=? AND oi.status IN ('new','preparing','ready') AND o.status IN ('new','preparing','ready') ORDER BY o.id, oi.id", (name,))
        grouped = {}
        for r in rows:
            grouped.setdefault(r["code"], []).append(r)
        menu = db.q("SELECT id,name,available FROM menu_items WHERE station=? ORDER BY name", (name,))
        return render_template("panel/station.html", grouped=grouped, title=title, menu=menu, station=name)

    @bp.post("/item/<int:iid>/<status>", endpoint="move")
    def move(iid, status):
        if not orders.set_item_status(iid, status, name):
            flash("That item can't move to that step.", "error")
        return redirect(url_for(f"{name}.board"))

    @bp.post("/toggle/<int:mid>", endpoint="toggle")
    def toggle(mid):
        db.run("UPDATE menu_items SET available=1-available WHERE id=? AND station=?", (mid, name))
        security.audit("availability_toggled", f"menu {mid}")
        return redirect(url_for(f"{name}.board"))

    return SimpleNamespace(bp=bp)


bar = make("bar", "/bar", "bartender", "Bar queue")
kitchen = make("kitchen", "/kitchen", "chef", "Kitchen queue")
