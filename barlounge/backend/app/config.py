"""Central configuration. Secrets come from the environment / backend/.env, never from code."""
import os
import secrets
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONTEND = ROOT / "frontend"
INSTANCE = BACKEND / "instance"
INSTANCE.mkdir(exist_ok=True)


def _load_env():
    f = BACKEND / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def _secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    f = INSTANCE / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(48))
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    return f.read_text().strip()


def env(name, default=""):
    return os.environ.get(name, default)


class Config:
    SECRET_KEY = _secret_key()
    DB_PATH = env("DB_PATH", str(INSTANCE / "velvet.db"))
    BASE_URL = env("BASE_URL", "http://localhost:8000").rstrip("/")
    COOKIE_SECURE = BASE_URL.startswith("https://")
    TRUST_PROXY = env("TRUST_PROXY", "0") == "1"

    # Google sign-in (OpenID Connect). Create credentials at console.cloud.google.com
    GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")

    # M-Pesa Daraja (STK push). MPESA_MODE: live | sandbox | simulate
    MPESA_MODE = env("MPESA_MODE", "simulate")
    MPESA_CONSUMER_KEY = env("MPESA_CONSUMER_KEY")
    MPESA_CONSUMER_SECRET = env("MPESA_CONSUMER_SECRET")
    MPESA_SHORTCODE = env("MPESA_SHORTCODE", "174379")
    MPESA_PASSKEY = env("MPESA_PASSKEY")
    MPESA_CALLBACK_TOKEN = env("MPESA_CALLBACK_TOKEN") or _secret_key()[:32]

    # Card payments (Visa / Mastercard) through Paystack hosted checkout. CARD_MODE: live | simulate
    CARD_MODE = env("CARD_MODE", "simulate")
    PAYSTACK_SECRET_KEY = env("PAYSTACK_SECRET_KEY")

    ADMIN_EMAIL = env("ADMIN_EMAIL", "admin@example.com")


# ---- business identity ---------------------------------------------------
BIZ = {
    "name": "Velvet Lounge & Bar",
    "short": "Velvet",
    "tagline": "Hotel, lounge and grill in Karen",
    "area": "Karen, Nairobi",
    "country": "Kenya",
    "phone_display": "0718 729 122",
    "phone_intl": "254718729122",
    "email": env("BIZ_EMAIL"),
    "maps_embed": "https://www.google.com/maps?q=Karen,+Nairobi,+Kenya&output=embed",
    "maps_link": "https://www.google.com/maps/search/?api=1&query=Karen,+Nairobi,+Kenya",
    "maps_dir": "https://www.google.com/maps/dir/?api=1&destination=Karen,+Nairobi,+Kenya",
}

TZ = ZoneInfo("Africa/Nairobi")
VAT_RATE = 0.16  # prices on the menu already include VAT

# weekday(): Mon=0 ... Sun=6 -> (open_hour, close_hour). close > 24 means after midnight.
HOURS = {0: (11, 25), 1: (11, 25), 2: (11, 25), 3: (11, 25), 4: (11, 27), 5: (11, 27), 6: (11, 24)}
DAYNAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

EVENTS = [
    ("Wednesday", "Open mic and acoustic", "From 8pm in the Terrace Lounge"),
    ("Friday", "Live band, then the DJ", "Doors 8pm, music until late"),
    ("Saturday", "Amapiano and house", "Table reservations strongly advised"),
    ("Sunday", "Karen grill afternoon", "Nyama platters from 1pm, kitchen open until 10pm"),
]

PAYMENT_METHODS = {
    "cash": "Cash",
    "mpesa_stk": "M-Pesa (prompt on phone)",
    "mpesa_manual": "M-Pesa (till / paybill code)",
    "card_online": "Visa / Mastercard (online)",
    "card_pos": "Card (POS machine)",
    "airtel_money": "Airtel Money",
    "bank_transfer": "Bank transfer / RTGS",
    "deposit_credit": "Deposit credit",
}
CASHIER_METHODS = ["cash", "mpesa_stk", "mpesa_manual", "card_pos", "airtel_money", "bank_transfer"]

COUNTIES = [
    "Baringo", "Bomet", "Bungoma", "Busia", "Elgeyo-Marakwet", "Embu", "Garissa", "Homa Bay", "Isiolo",
    "Kajiado", "Kakamega", "Kericho", "Kiambu", "Kilifi", "Kirinyaga", "Kisii", "Kisumu", "Kitui", "Kwale",
    "Laikipia", "Lamu", "Machakos", "Makueni", "Mandera", "Marsabit", "Meru", "Migori", "Mombasa", "Murang'a",
    "Nairobi", "Nakuru", "Nandi", "Narok", "Nyamira", "Nyandarua", "Nyeri", "Samburu", "Siaya", "Taita-Taveta",
    "Tana River", "Tharaka-Nithi", "Trans-Nzoia", "Turkana", "Uasin Gishu", "Vihiga", "Wajir", "West Pokot",
]

# role -> (label, home path)
ROLES = {
    "admin": ("Administrator", "/admin/"),
    "manager": ("Manager", "/manager/"),
    "reception": ("Reception", "/reception/"),
    "waiter": ("Waiter", "/waiter/"),
    "bartender": ("Bartender", "/bar/"),
    "chef": ("Kitchen", "/kitchen/"),
    "cashier": ("Cashier", "/cashier/"),
    "storekeeper": ("Storekeeper", "/stock/"),
    "rider": ("Delivery rider", "/delivery/"),
    "client": ("Guest", "/account/"),
}
STAFF_ROLES = [r for r in ROLES if r != "client"]


def now():
    return datetime.now(TZ)


def open_status(dt=None):
    """Return (is_open, text) using Nairobi time."""
    dt = dt or now()
    wd = dt.weekday()
    for back in (1, 0):  # yesterday's late closing may still be running
        d = (wd - back) % 7
        o, c = HOURS[d]
        hour = dt.hour + dt.minute / 60 + (24 if back else 0)
        if o <= hour < c:
            close_h = c - 24 if c > 24 else c
            label = f"{(close_h % 12) or 12}{'am' if close_h < 12 or close_h == 24 else 'pm'}"
            if close_h == 0 or close_h == 24:
                label = "midnight"
            return True, f"Open now, until {label}"
    return False, "Closed now, opens at 11am"
