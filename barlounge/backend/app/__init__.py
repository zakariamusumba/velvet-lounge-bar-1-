"""Velvet Lounge & Bar: Flask application factory. Backend is Python only; pages are plain HTML + CSS."""
from datetime import timedelta

from flask import Flask, g, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db, security, seed
from .config import BIZ, EVENTS, FRONTEND, HOURS, DAYNAMES, PAYMENT_METHODS, ROLES, Config, open_status
from .nav import NAV
from .util import kes, pretty_phone

LABELS = {
    "new": "Received", "preparing": "Preparing", "ready": "Ready", "out_for_delivery": "On the way", "served": "Served",
    "delivered": "Delivered", "closed": "Completed", "cancelled": "Cancelled", "awaiting_payment": "Awaiting payment",
    "pending_deposit": "Awaiting deposit", "confirmed": "Confirmed", "checked_in": "Checked in", "completed": "Completed",
    "no_show": "No-show", "expired": "Expired", "success": "Paid", "pending": "Pending", "failed": "Failed", "refunded": "Refunded",
    "open": "Open", "resolved": "Resolved", "dine_in": "Dine-in", "pickup": "Pickup", "delivery": "Delivery",
}


def create_app(config=None):
    app = Flask(__name__, template_folder=str(FRONTEND / "templates"), static_folder=str(FRONTEND / "static"), static_url_path="/static")
    app.config.from_object(Config)
    app.config.update(
        SESSION_COOKIE_NAME="velvet_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=Config.COOKIE_SECURE, MAX_CONTENT_LENGTH=64 * 1024,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8), JSON_SORT_KEYS=False)
    if config:
        app.config.update(config)
    if app.config["TRUST_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    app.before_request(security.load_user)
    app.before_request(security.check_csrf)
    app.after_request(security.add_headers)

    from .blueprints import (account, admin, auth, cashier, delivery, manager, payments, public, reception, stockroom,
                             station, waiter)
    for m in (public, auth, account, payments, admin, manager, reception, waiter, station.bar, station.kitchen, cashier, stockroom, delivery):
        app.register_blueprint(getattr(m, "bp", m))

    @app.context_processor
    def inject():
        is_open, status = open_status()
        cart = _cart_count()
        return dict(csrf_token=security.csrf_token, BIZ=BIZ, EVENTS=EVENTS, ROLES=ROLES, user=g.get("user"),
                    open_now=is_open, open_text=status, cart_count=cart, PAYMENT_METHODS=PAYMENT_METHODS,
                    HOURS_LIST=_hours_list(), ROLE_HOME=security.home_for, NAV=NAV)

    app.jinja_env.globals.update(csrf_token=security.csrf_token, PAYMENT_METHODS=PAYMENT_METHODS)
    def room_photo(r):
        d = FRONTEND / "static" / "img" / "rooms"
        for ext in ("webp", "jpg", "jpeg", "png"):
            if (d / f"{r['tier'].lower()}.{ext}").exists():
                return f"img/rooms/{r['tier'].lower()}.{ext}"
        return None

    app.jinja_env.globals["room_photo"] = room_photo

    def opts(rows, value, fmt, first=None):
        out = [first] if first else []
        for r in rows:
            m = r if isinstance(r, dict) else {k: r[k] for k in r.keys()}
            out.append((m[value], fmt.format(**m)))
        return out

    app.jinja_env.globals.update(
        opts=opts, opts_plain=lambda xs: [(x, x) for x in xs],
        pm_opts=lambda ms: [(m, PAYMENT_METHODS[m]) for m in ms],
        role_opts=lambda rs: [(r, ROLES[r][0]) for r in rs],
        area_opts=lambda a: [("", "None")] + [(k, f"{k} (+{v})") for k, v in a.items()])
    app.jinja_env.filters.update(kes=kes, phone=pretty_phone, label=lambda s: LABELS.get(s, str(s).replace("_", " ").capitalize()),
                                 money=lambda n: f"{int(n or 0):,}", qty=lambda n: (f"{n:g}"))

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(429)
    def err(e):
        code = getattr(e, "code", 500)
        msg = {403: "You don't have access to this area.", 404: "We couldn't find that page.", 429: "Too many attempts. Please wait a few minutes.",
               405: "That action isn't allowed here."}.get(code, getattr(e, "description", "Something went wrong."))
        return render_template("errors/error.html", code=code, msg=msg), code

    @app.errorhandler(500)
    def err500(e):
        return render_template("errors/error.html", code=500, msg="Something went wrong on our side. Please try again."), 500

    seed.run(app)
    first = seed.ensure_admin(app)
    if first:
        print("\n" + "=" * 62 + f"\n  First administrator created\n  Email:    {first[0]}\n  Password: {first[1]}\n  (shown once - you must change it at first sign-in)\n" + "=" * 62 + "\n")
    return app


def _cart_count():
    from flask import session
    return sum(session.get("cart", {}).values()) if request else 0


def _hours_list():
    out = []
    for d in range(7):
        o, c = HOURS[d]
        fmt = lambda h: "midnight" if h % 24 == 0 else f"{((h % 24) % 12) or 12}{'am' if (h % 24) < 12 else 'pm'}"
        out.append((DAYNAMES[d], f"{fmt(o)} to {fmt(c)}"))
    return out
