"""Payment status pages (for the person paying) and the provider callbacks."""
import hmac

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .. import db, security
from ..services import cards, mpesa, payments
from ..services.mpesa import MpesaError

bp = Blueprint("payments", __name__)


def _mine(pid):
    p = db.one("SELECT p.*, o.user_id ou, o.code ocode, r.user_id ru, r.code rcode FROM payments p "
               "LEFT JOIN orders o ON o.id=p.order_id LEFT JOIN reservations r ON r.id=p.reservation_id WHERE p.id=?", (pid,))
    if not p or g.user["id"] not in (p["ou"], p["ru"]):
        abort(404)
    return p


@bp.get("/pay/<int:pid>")
@security.login_required
def status(pid):
    p = _mine(pid)
    target = url_for("public.order_track", code=p["ocode"]) if p["ocode"] else url_for("public.reservation", code=p["rcode"])
    return render_template("public/pay.html", p=p, target=target, simulate=(mpesa.mode() == "simulate" and p["method"] == "mpesa_stk")
                           or (cards.mode() == "simulate" and p["method"] == "card_online"))


@bp.post("/pay/<int:pid>/check")
@security.login_required
def check(pid):
    p = _mine(pid)
    if p["status"] == "pending" and security.allow(f"paycheck:{pid}", 12, 600):
        if p["method"] == "mpesa_stk" and p["provider_ref"] and not p["provider_ref"].startswith("SIM-"):
            try:
                code, desc = mpesa.stk_query(p["provider_ref"])
            except Exception:
                code = None
            if code == 0:
                payments.mark_success(pid)
            elif code is not None:
                payments.mark_failed(pid)
        elif p["method"] == "card_online" and cards.mode() == "live":
            ok, amt = cards.verify(p["reference"])
            if ok and amt >= p["amount"]:
                payments.mark_success(pid, p["reference"])
    return redirect(url_for("payments.status", pid=pid))


@bp.post("/pay/<int:pid>/retry")
@security.login_required
def retry(pid):
    p = _mine(pid)
    if p["status"] in ("pending", "failed") and security.allow(f"payretry:{pid}", 4, 1800):
        db.run("UPDATE payments SET status='pending' WHERE id=?", (pid,))
        try:
            url = payments.begin(pid, g.user["email"])
            if url:
                return redirect(url)
        except Exception as e:
            flash(str(e), "error")
    return redirect(url_for("payments.status", pid=pid))


@bp.post("/pay/<int:pid>/simulate")
@security.login_required
def simulate(pid):
    """Test mode only: stands in for the customer approving / declining on their phone or card page."""
    p = _mine(pid)
    if not ((mpesa.mode() == "simulate" and p["method"] == "mpesa_stk") or (cards.mode() == "simulate" and p["method"] == "card_online")):
        abort(404)
    if request.form.get("result") == "ok":
        payments.mark_success(pid, "SIMULATED")
    else:
        payments.mark_failed(pid)
    return redirect(url_for("payments.status", pid=pid))


# ---- provider callbacks (no session, no CSRF; authenticated by secret / signature) --------
@bp.post("/payments/mpesa/callback/<token>")
def mpesa_callback(token):
    if not hmac.compare_digest(token, current_app.config["MPESA_CALLBACK_TOKEN"]):
        abort(404)
    data = mpesa.parse_callback(request.get_json(silent=True) or {})
    if data:
        p = db.one("SELECT * FROM payments WHERE provider_ref=?", (data["checkout_id"],))
        if p and p["status"] == "pending":
            if data["code"] == 0:
                if int(float(data.get("Amount", 0))) >= p["amount"]:
                    db.run("UPDATE payments SET note=? WHERE id=?", (f"M-Pesa receipt {data.get('MpesaReceiptNumber', '')}", p["id"]))
                    payments.mark_success(p["id"])
                else:
                    db.run("UPDATE payments SET note='Amount paid was less than requested' WHERE id=?", (p["id"],))
                    payments.mark_failed(p["id"])
            else:
                payments.mark_failed(p["id"])
    return jsonify(ResultCode=0, ResultDesc="Accepted")


@bp.get("/payments/card/return")
def card_return():
    ref = request.args.get("reference", "")
    p = db.one("SELECT * FROM payments WHERE reference=? AND method='card_online'", (ref,))
    if not p:
        abort(404)
    if p["status"] == "pending" and cards.mode() == "live":
        ok, amt = cards.verify(ref)  # never trust the browser redirect; ask Paystack directly
        if ok and amt >= p["amount"]:
            payments.mark_success(p["id"], ref)
    return redirect(url_for("payments.status", pid=p["id"]))


@bp.post("/payments/card/webhook")
def card_webhook():
    if not cards.valid_signature(request.get_data(), request.headers.get("X-Paystack-Signature", "")):
        abort(401)
    evt = request.get_json(silent=True) or {}
    if evt.get("event") == "charge.success":
        ref = evt.get("data", {}).get("reference", "")
        p = db.one("SELECT * FROM payments WHERE reference=?", (ref,))
        if p and int(evt["data"].get("amount", 0)) // 100 >= p["amount"]:
            payments.mark_success(p["id"], ref)
    return "", 200
