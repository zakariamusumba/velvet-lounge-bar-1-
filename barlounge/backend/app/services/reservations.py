"""Table and room bookings from anywhere in Kenya, held until the deposit lands."""
import math
from datetime import timedelta

from .. import db
from ..util import code, parse_date, today

HOLD_MINUTES = 30
SLOTS = [f"{h:02d}:{m:02d}" for h in range(12, 23) for m in (0, 30)]
LIVE = ("pending_deposit", "confirmed", "checked_in")


class BookingError(Exception):
    pass


def expire_holds():
    db.run("UPDATE reservations SET status='expired' WHERE status='pending_deposit' AND created_at < datetime('now', ?)",
           (f"-{HOLD_MINUTES} minutes",))


def _mins(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def free_tables(day, time_, guests):
    expire_holds()
    busy = set()
    for r in db.q("SELECT table_id, start_time FROM reservations WHERE kind='table' AND start_date=? AND status IN ('pending_deposit','confirmed','checked_in')", (day,)):
        if r["table_id"] and abs(_mins(r["start_time"]) - _mins(time_)) < 150:  # a table is held for 2.5 hours
            busy.add(r["table_id"])
    rows = db.q("SELECT * FROM tables_ WHERE active=1 AND seats>=? ORDER BY seats, label", (guests,))
    return [t for t in rows if t["id"] not in busy]


def free_rooms(start, end, guests):
    expire_holds()
    return db.q("""SELECT * FROM rooms WHERE active=1 AND capacity>=? AND id NOT IN (
                     SELECT room_id FROM reservations WHERE kind='room' AND status IN ('pending_deposit','confirmed','checked_in')
                     AND start_date < ? AND end_date > ?) ORDER BY rate""", (guests, end, start))


def create_table(*, user_id, name, phone, email, county, guests, day, time_, table_id, notes, status="pending_deposit"):
    d = parse_date(day)
    if not d or d < today() or d > today() + timedelta(days=180):
        raise BookingError("Choose a date within the next 6 months.")
    if time_ not in SLOTS:
        raise BookingError("Choose a time between 12:00 and 22:30.")
    with db.transaction():
        if table_id not in [t["id"] for t in free_tables(day, time_, guests)]:
            raise BookingError("That table was just taken. Please pick another.")
        t = db.one("SELECT * FROM tables_ WHERE id=?", (table_id,))
        return _insert("T", user_id, "table", None, t["id"], name, phone, email, county, guests, day, day, time_, notes,
                       t["deposit"], t["deposit"], status)


def create_room(*, user_id, name, phone, email, county, guests, start, end, room_id, notes, status="pending_deposit"):
    a, b = parse_date(start), parse_date(end)
    if not a or not b or a < today() or b <= a or (b - a).days > 30:
        raise BookingError("Check-in must be today or later, and the stay between 1 and 30 nights.")
    with db.transaction():
        if room_id not in [r["id"] for r in free_rooms(start, end, guests)]:
            raise BookingError("That room is no longer free for those dates.")
        r = db.one("SELECT * FROM rooms WHERE id=?", (room_id,))
        total = r["rate"] * (b - a).days
        deposit = math.ceil(total * int(db.setting("room_deposit_pct", "30")) / 100 / 100) * 100
        return _insert("R", user_id, "room", r["id"], None, name, phone, email, county, guests, start, end, "14:00", notes,
                       total, deposit, status)


def _insert(prefix, user_id, kind, room_id, table_id, name, phone, email, county, guests, start, end, time_, notes, total, deposit, status):
    rid = db.run(
        "INSERT INTO reservations(code,user_id,kind,room_id,table_id,guest_name,phone,email,from_county,guests,start_date,end_date,start_time,notes,total,deposit_due,status) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (code(prefix), user_id, kind, room_id, table_id, name, phone, email, county, guests, start, end, time_, notes, total, deposit,
         "confirmed" if deposit == 0 and status == "pending_deposit" else status))
    return rid


def cancel(rid, by_guest=True):
    """Deposit is refundable if cancelled 48h+ before arrival; otherwise it is forfeited."""
    r = db.one("SELECT * FROM reservations WHERE id=?", (rid,))
    if not r or r["status"] not in ("pending_deposit", "confirmed"):
        raise BookingError("This booking can no longer be cancelled online.")
    from datetime import datetime
    from ..config import TZ
    arrival = datetime.fromisoformat(f"{r['start_date']}T{r['start_time'] or '12:00'}").replace(tzinfo=TZ)
    hours = (arrival - datetime.now(TZ)).total_seconds() / 3600
    refundable = r["deposit_paid"] if hours >= 48 else 0
    db.run("UPDATE reservations SET status='cancelled', refund_due=? WHERE id=?", (refundable, rid))
    return refundable
