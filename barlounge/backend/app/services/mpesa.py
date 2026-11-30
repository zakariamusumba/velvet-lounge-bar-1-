"""M-Pesa Daraja STK push (Lipa na M-Pesa Online).

MPESA_MODE=live      -> https://api.safaricom.co.ke   (needs your production keys + go-live approval)
MPESA_MODE=sandbox   -> https://sandbox.safaricom.co.ke
MPESA_MODE=simulate  -> nothing leaves the server; a staff/test button completes the payment
"""
import base64
from datetime import datetime

import requests
from flask import current_app


class MpesaError(Exception):
    pass


def mode():
    return current_app.config["MPESA_MODE"]


def _host():
    return "https://api.safaricom.co.ke" if mode() == "live" else "https://sandbox.safaricom.co.ke"


def _token():
    c = current_app.config
    r = requests.get(f"{_host()}/oauth/v1/generate?grant_type=client_credentials",
                     auth=(c["MPESA_CONSUMER_KEY"], c["MPESA_CONSUMER_SECRET"]), timeout=20)
    r.raise_for_status()
    return r.json()["access_token"]


def _password():
    c = current_app.config
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return base64.b64encode(f"{c['MPESA_SHORTCODE']}{c['MPESA_PASSKEY']}{ts}".encode()).decode(), ts


def stk_push(phone, amount, account_ref, description):
    """Returns the CheckoutRequestID Safaricom gives us (or a SIM- id in simulate mode)."""
    if mode() == "simulate":
        import secrets
        return "SIM-" + secrets.token_hex(6)
    c = current_app.config
    pw, ts = _password()
    body = {
        "BusinessShortCode": c["MPESA_SHORTCODE"], "Password": pw, "Timestamp": ts,
        "TransactionType": "CustomerPayBillOnline", "Amount": int(amount), "PartyA": phone,
        "PartyB": c["MPESA_SHORTCODE"], "PhoneNumber": phone,
        "CallBackURL": f"{c['BASE_URL']}/payments/mpesa/callback/{c['MPESA_CALLBACK_TOKEN']}",
        "AccountReference": account_ref[:12], "TransactionDesc": description[:13],
    }
    try:
        r = requests.post(f"{_host()}/mpesa/stkpush/v1/processrequest", json=body,
                          headers={"Authorization": f"Bearer {_token()}"}, timeout=25)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        raise MpesaError("Could not reach M-Pesa. Try again in a moment.") from e
    if data.get("ResponseCode") != "0":
        raise MpesaError(data.get("errorMessage") or data.get("ResponseDescription") or "M-Pesa rejected the request.")
    return data["CheckoutRequestID"]


def stk_query(checkout_id):
    """Ask Daraja what happened (used if the callback never arrives). Returns (result_code, message)."""
    if mode() == "simulate":
        return None, "simulate"
    c = current_app.config
    pw, ts = _password()
    r = requests.post(f"{_host()}/mpesa/stkpushquery/v1/query",
                      json={"BusinessShortCode": c["MPESA_SHORTCODE"], "Password": pw, "Timestamp": ts, "CheckoutRequestID": checkout_id},
                      headers={"Authorization": f"Bearer {_token()}"}, timeout=25)
    d = r.json()
    if "ResultCode" in d:
        return int(d["ResultCode"]), d.get("ResultDesc", "")
    return None, d.get("errorMessage", "pending")


def parse_callback(payload):
    """Pull the useful fields out of Safaricom's callback JSON. Returns dict or None."""
    try:
        cb = payload["Body"]["stkCallback"]
        out = {"checkout_id": cb["CheckoutRequestID"], "code": int(cb["ResultCode"]), "desc": cb.get("ResultDesc", "")}
        for it in (cb.get("CallbackMetadata") or {}).get("Item", []):
            out[it["Name"]] = it.get("Value")
        return out
    except (KeyError, TypeError, ValueError):
        return None
