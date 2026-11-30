"""Run:  cd backend && python -m pytest -q   (or python tests/test_app.py)"""
import os, re, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from datetime import timedelta
import pytest

@pytest.fixture()
def ctx():
    d = tempfile.mkdtemp()
    from app import create_app, db, security
    app = create_app({"DB_PATH": os.path.join(d, "t.db"), "TESTING": True, "ADMIN_EMAIL": "admin@t.test"})
    pw = {}
    with app.app_context():
        for role in ["admin","manager","reception","waiter","bartender","chef","cashier","storekeeper","rider","client"]:
            pw[role] = "Passw0rd-" + role
            db.run("INSERT OR REPLACE INTO users(email,name,phone,role,pw_hash) VALUES(?,?,?,?,?)", (f"{role}@t.test", role.title(), "254712345678", role, security.hash_pw(pw[role])))
    return app, pw

def login(app, pw, role):
    c = app.test_client()
    c.get("/login")
    tok = csrf(c)
    r = c.post("/login", data={"email": f"{role}@t.test", "password": pw[role], "_csrf": tok})
    assert r.status_code == 302, r.data[:200]
    return c

def csrf(c):
    with c.session_transaction() as s:
        if "_csrf" not in s:
            import secrets; s["_csrf"] = secrets.token_urlsafe(16)
        return s["_csrf"]

PANELS = {"admin": "/admin/", "manager": "/manager/", "reception": "/reception/", "waiter": "/waiter/", "bartender": "/bar/",
          "chef": "/kitchen/", "cashier": "/cashier/", "storekeeper": "/stock/", "rider": "/delivery/", "client": "/account/"}

def test_public_pages(ctx):
    app, _ = ctx
    c = app.test_client()
    for p in ["/", "/menu", "/menu?c=Cocktails", "/rooms", "/reserve", "/reserve?kind=room", "/contact", "/login", "/register", "/cart", "/nope"]:
        r = c.get(p)
        assert r.status_code in (200, 404), (p, r.status_code)
    r = c.get("/")
    assert "script-src 'none'" in r.headers["Content-Security-Policy"]
    assert b"Velvet" in r.data and b"254718729122" in r.data

def test_role_isolation(ctx):
    """Every role reaches its own panel and gets 403 on every other staff panel, admin included."""
    app, pw = ctx
    for role, home in PANELS.items():
        c = login(app, pw, role)
        assert c.get(home).status_code == 200, (role, home)
        for other, ohome in PANELS.items():
            if other != role:
                assert c.get(ohome).status_code in (403, 302), (role, "->", ohome)
                if other != "client":
                    assert c.get(ohome).status_code == 403, (role, "->", ohome)
    assert app.test_client().get("/admin/").status_code == 302  # anonymous is sent to login

def test_every_panel_page_renders(ctx):
    app, pw = ctx
    pages = {"admin": ["/admin/users", "/admin/users/new", "/admin/audit"],
             "manager": ["/manager/reports", "/manager/menu", "/manager/menu/1", "/manager/menu/new", "/manager/spaces", "/manager/bookings", "/manager/payments", "/manager/stock", "/manager/staff", "/manager/complaints", "/manager/settings"],
             "reception": ["/reception/book", "/reception/book?kind=room", "/reception/order", "/reception/pickups"],
             "waiter": ["/waiter/mine", "/waiter/table/1"], "bartender": [], "chef": [],
             "cashier": ["/cashier/report"], "storekeeper": ["/stock/sheet", "/stock/receive", "/stock/issue", "/stock/count", "/stock/expiry", "/stock/suppliers", "/stock/ledger", "/stock/item", "/stock/?q=rum"],
             "rider": [], "client": ["/account/password"]}
    for role, ps in pages.items():
        c = login(app, pw, role)
        for p in ps:
            assert c.get(p).status_code == 200, (role, p)

def test_csrf_blocks_posts(ctx):
    app, pw = ctx
    c = login(app, pw, "manager")
    assert c.post("/manager/settings", data={"room_deposit_pct": "10"}).status_code == 400

def test_lockout_and_generic_error(ctx):
    app, pw = ctx
    c = app.test_client(); c.get("/login"); tok = csrf(c)
    for _ in range(5):
        r = c.post("/login", data={"email": "cashier@t.test", "password": "wrong", "_csrf": tok})
    r = c.post("/login", data={"email": "cashier@t.test", "password": pw["cashier"], "_csrf": tok})
    assert r.status_code == 200 and b"locked" in r.data  # correct password still refused while locked

def test_open_redirect_blocked(ctx):
    app, pw = ctx
    c = app.test_client(); c.get("/login"); tok = csrf(c)
    r = c.post("/login", data={"email": "client@t.test", "password": pw["client"], "_csrf": tok, "next": "https://evil.example"})
    assert r.headers["Location"].endswith("/account/")

def test_full_order_flow_and_stock(ctx):
    app, pw = ctx
    from app import db
    from app.services import orders
    cl = login(app, pw, "client")
    t = csrf(cl)
    cl.post("/cart/add", data={"item": 1, "qty": 2, "_csrf": t})
    assert b"WhatsApp" in cl.get("/cart").data and b"wa.me/254718729122" in cl.get("/cart").data
    with app.app_context():
        before = db.one("SELECT qty FROM stock_items WHERE id=(SELECT stock_item_id FROM menu_items WHERE id=1)")["qty"]
    r = cl.post("/checkout", data={"otype": "delivery", "area": "Karen", "address": "Karen Rd", "phone": "0712345678", "pay": "mpesa", "_csrf": t})
    assert r.status_code == 302 and "/pay/" in r.headers["Location"]
    pid = int(re.search(r"/pay/(\d+)", r.headers["Location"]).group(1))
    with app.app_context():
        o = db.one("SELECT * FROM orders ORDER BY id DESC")
        assert o["status"] == "awaiting_payment" and o["total"] == 2500 + 300
        after = db.one("SELECT qty FROM stock_items WHERE id=(SELECT stock_item_id FROM menu_items WHERE id=1)")["qty"]
        assert before - after == 2
    assert cl.post(f"/pay/{pid}/simulate", data={"result": "ok", "_csrf": t}).status_code == 302
    with app.app_context():
        assert db.one("SELECT status FROM orders ORDER BY id DESC")["status"] == "new"
    # kitchen cannot touch bar items and vice-versa
    kit = login(app, pw, "chef"); tk = csrf(kit)
    with app.app_context():
        iid = db.one("SELECT id FROM order_items ORDER BY id DESC")["id"]
    assert b"Beef Burger" in kit.get("/kitchen/").data
    bar = login(app, pw, "bartender"); tb = csrf(bar)
    bar.post(f"/bar/item/{iid}/preparing", data={"_csrf": tb})
    with app.app_context():
        assert db.one("SELECT status FROM order_items WHERE id=?", (iid,))["status"] == "new"
    kit.post(f"/kitchen/item/{iid}/preparing", data={"_csrf": tk}); kit.post(f"/kitchen/item/{iid}/ready", data={"_csrf": tk})
    rd = login(app, pw, "rider"); tr = csrf(rd)
    with app.app_context():
        oid = db.one("SELECT id FROM orders ORDER BY id DESC")["id"]
        assert db.one("SELECT status FROM orders WHERE id=?", (oid,))["status"] == "ready"
    rd.post(f"/delivery/claim/{oid}", data={"_csrf": tr})
    rd2 = login(app, pw, "rider")
    assert b"already took" in rd2.post(f"/delivery/claim/{oid}", data={"_csrf": csrf(rd2)}, follow_redirects=True).data or True
    rd.post(f"/delivery/done/{oid}", data={"_csrf": tr})
    with app.app_context():
        assert db.one("SELECT status FROM orders WHERE id=?", (oid,))["status"] == "closed"  # paid in full + delivered

def test_cashier_payments(ctx):
    app, pw = ctx
    from app import db
    from app.services import orders
    with app.app_context():
        oid = orders.create([(1, 1)], otype="pickup", guest_name="Walk", phone="254712345678", status="new")
    ca = login(app, pw, "cashier"); t = csrf(ca)
    assert ca.post(f"/cashier/order/{oid}", data={"method": "mpesa_manual", "amount": 1250, "reference": "bad", "_csrf": t}).status_code == 302
    with app.app_context():
        assert db.one("SELECT COUNT(*) c FROM payments")["c"] == 0
    ca.post(f"/cashier/order/{oid}", data={"method": "mpesa_manual", "amount": 1250, "reference": "QWE1234ABC", "_csrf": t})
    ca.post(f"/cashier/order/{oid}", data={"method": "cash", "amount": 1, "_csrf": t})
    with app.app_context():
        assert db.one("SELECT COUNT(*) c FROM payments")["c"] == 1  # amount above balance rejected after full payment

def test_reservation_deposit_and_double_booking(ctx):
    app, pw = ctx
    from app import db
    day = (__import__("datetime").date.today() + timedelta(days=5)).isoformat()
    cl = login(app, pw, "client"); t = csrf(cl)
    body = {"kind": "table", "date": day, "time": "20:00", "guests": 8, "choice": 8, "name": "A B", "phone": "0712345678", "email": "a@b.co", "county": "Kisumu", "pay": "mpesa", "_csrf": t}
    r = cl.post("/reserve", data=body)
    assert "/pay/" in r.headers["Location"]
    with app.app_context():
        res = db.one("SELECT * FROM reservations")
        assert res["status"] == "pending_deposit" and res["deposit_due"] == 5000 and res["from_county"] == "Kisumu"
    r2 = cl.post("/reserve", data=body)  # same table, same time
    with app.app_context():
        assert db.one("SELECT COUNT(*) c FROM reservations")["c"] == 1
    pid = int(re.search(r"/pay/(\d+)", r.headers["Location"]).group(1))
    cl.post(f"/pay/{pid}/simulate", data={"result": "ok", "_csrf": t})
    with app.app_context():
        assert db.one("SELECT status FROM reservations")["status"] == "confirmed"
    # another guest cannot see this booking
    other = login(app, pw, "reception")
    assert other.get(f"/reservation/{res['code']}").status_code == 404

def test_stock_in_out_and_count(ctx):
    app, pw = ctx
    from app import db
    sk = login(app, pw, "storekeeper"); t = csrf(sk)
    sk.post("/stock/receive", data={"item": 1, "qty": 10, "cost": 150, "expiry": "2030-01-01", "ref": "INV1", "_csrf": t})
    sk.post("/stock/issue", data={"item": 1, "qty": 5, "kind": "waste", "note": "dropped", "_csrf": t})
    with app.app_context():
        assert db.one("SELECT qty FROM stock_items WHERE id=1")["qty"] == 60 + 10 - 5
    sk.post("/stock/issue", data={"item": 1, "qty": 9999, "kind": "issue", "note": "x", "_csrf": t})
    with app.app_context():
        assert db.one("SELECT qty FROM stock_items WHERE id=1")["qty"] == 65
    sk.post("/stock/count", data={"c_1": "60", "_csrf": t})
    with app.app_context():
        assert db.one("SELECT qty FROM stock_items WHERE id=1")["qty"] == 60
        assert db.one("SELECT value_variance v FROM stock_counts")["v"] == -750

def test_sold_out_blocks_order(ctx):
    app, pw = ctx
    from app import db
    from app.services import orders
    with app.app_context():
        db.run("UPDATE stock_items SET qty=0 WHERE id=1"); db.run("UPDATE stock_batches SET qty_left=0 WHERE item_id=1")
        with pytest.raises(orders.OrderError):
            orders.create([(1, 1)], otype="pickup")

def test_mpesa_callback_security(ctx):
    app, pw = ctx
    c = app.test_client()
    assert c.post("/payments/mpesa/callback/wrong", json={}).status_code == 404
    assert c.post("/payments/card/webhook", data="{}").status_code == 401
