"""Visa / Mastercard through Paystack hosted checkout. Card numbers never touch this server.

CARD_MODE=live      -> real Paystack (needs PAYSTACK_SECRET_KEY, KES enabled on your Paystack account)
CARD_MODE=simulate  -> a test page completes the payment
"""
import hashlib
import hmac

import requests
from flask import current_app

API = "https://api.paystack.co"


class CardError(Exception):
    pass


def mode():
    return current_app.config["CARD_MODE"]


def _h():
    return {"Authorization": f"Bearer {current_app.config['PAYSTACK_SECRET_KEY']}"}


def initialize(reference, amount_kes, email):
    """Returns the hosted checkout URL."""
    if mode() == "simulate":
        return None
    try:
        r = requests.post(f"{API}/transaction/initialize", headers=_h(), timeout=25, json={
            "reference": reference, "amount": int(amount_kes) * 100, "currency": "KES", "email": email,
            "callback_url": f"{current_app.config['BASE_URL']}/payments/card/return", "channels": ["card"]})
        d = r.json()
    except (requests.RequestException, ValueError) as e:
        raise CardError("Card payments are unavailable right now.") from e
    if not d.get("status"):
        raise CardError(d.get("message", "Card payment could not be started."))
    return d["data"]["authorization_url"]


def verify(reference):
    """Server-side verification. Returns (success, amount_kes)."""
    try:
        d = requests.get(f"{API}/transaction/verify/{reference}", headers=_h(), timeout=25).json()
    except (requests.RequestException, ValueError):
        return False, 0
    ok = bool(d.get("status")) and d.get("data", {}).get("status") == "success"
    return ok, int(d.get("data", {}).get("amount", 0)) // 100


def valid_signature(raw_body, header_sig):
    key = current_app.config["PAYSTACK_SECRET_KEY"].encode()
    good = hmac.new(key, raw_body, hashlib.sha512).hexdigest()
    return bool(header_sig) and hmac.compare_digest(good, header_sig)
