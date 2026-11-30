"""SQLite access. Every query is parameterised; never build SQL from user input."""
import sqlite3
from contextlib import contextmanager

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, phone TEXT,
  role TEXT NOT NULL, pw_hash TEXT, google_sub TEXT UNIQUE, active INTEGER NOT NULL DEFAULT 1,
  must_change_pw INTEGER NOT NULL DEFAULT 0, failed_logins INTEGER NOT NULL DEFAULT 0,
  locked_until INTEGER NOT NULL DEFAULT 0, last_login TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS suppliers(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, contact TEXT, phone TEXT, email TEXT, active INTEGER DEFAULT 1);

CREATE TABLE IF NOT EXISTS stock_items(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, unit TEXT NOT NULL, category TEXT NOT NULL,
  qty REAL NOT NULL DEFAULT 0, reorder_level REAL NOT NULL DEFAULT 0, last_cost REAL NOT NULL DEFAULT 0,
  supplier_id INTEGER REFERENCES suppliers(id), active INTEGER NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS stock_batches(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES stock_items(id), qty_in REAL NOT NULL,
  qty_left REAL NOT NULL, cost REAL NOT NULL DEFAULT 0, expiry TEXT, ref TEXT,
  supplier_id INTEGER REFERENCES suppliers(id), received_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS stock_moves(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES stock_items(id), kind TEXT NOT NULL,
  qty REAL NOT NULL, ref TEXT, note TEXT, user_id INTEGER, created_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS stock_counts(
  id INTEGER PRIMARY KEY, counted_by INTEGER, counted_at TEXT NOT NULL DEFAULT (datetime('now')),
  value_variance REAL NOT NULL DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS stock_count_lines(
  id INTEGER PRIMARY KEY, count_id INTEGER NOT NULL REFERENCES stock_counts(id),
  item_id INTEGER NOT NULL REFERENCES stock_items(id), expected REAL NOT NULL, counted REAL NOT NULL);

CREATE TABLE IF NOT EXISTS menu_items(
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
  station TEXT NOT NULL CHECK(station IN ('bar','kitchen')), description TEXT, price INTEGER NOT NULL,
  image TEXT, stock_item_id INTEGER REFERENCES stock_items(id), stock_per_sale REAL NOT NULL DEFAULT 1,
  available INTEGER NOT NULL DEFAULT 1, featured INTEGER NOT NULL DEFAULT 0, sort INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS rooms(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, tier TEXT NOT NULL, description TEXT, capacity INTEGER NOT NULL,
  rate INTEGER NOT NULL, amenity_image TEXT, backdrop TEXT, active INTEGER NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS tables_(
  id INTEGER PRIMARY KEY, label TEXT UNIQUE NOT NULL, zone TEXT NOT NULL, seats INTEGER NOT NULL,
  deposit INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS reservations(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, user_id INTEGER REFERENCES users(id), kind TEXT NOT NULL,
  room_id INTEGER REFERENCES rooms(id), table_id INTEGER REFERENCES tables_(id),
  guest_name TEXT NOT NULL, phone TEXT NOT NULL, email TEXT, from_county TEXT, guests INTEGER NOT NULL,
  start_date TEXT NOT NULL, end_date TEXT NOT NULL, start_time TEXT, notes TEXT,
  total INTEGER NOT NULL DEFAULT 0, deposit_due INTEGER NOT NULL DEFAULT 0, deposit_paid INTEGER NOT NULL DEFAULT 0,
  credit_used INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, refund_due INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, user_id INTEGER REFERENCES users(id), guest_name TEXT, phone TEXT,
  otype TEXT NOT NULL, table_id INTEGER REFERENCES tables_(id), reservation_id INTEGER REFERENCES reservations(id),
  area TEXT, address TEXT, delivery_fee INTEGER NOT NULL DEFAULT 0, placed_via TEXT NOT NULL DEFAULT 'web',
  status TEXT NOT NULL, subtotal INTEGER NOT NULL, total INTEGER NOT NULL, due_now INTEGER NOT NULL DEFAULT 0,
  bill_requested INTEGER NOT NULL DEFAULT 0, rider_id INTEGER REFERENCES users(id), created_by INTEGER,
  notes TEXT, etims_ref TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT);

CREATE TABLE IF NOT EXISTS order_items(
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
  name TEXT NOT NULL, price INTEGER NOT NULL, qty INTEGER NOT NULL, station TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new', stock_item_id INTEGER, stock_qty REAL NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS payments(
  id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), reservation_id INTEGER REFERENCES reservations(id),
  purpose TEXT NOT NULL, method TEXT NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL, phone TEXT,
  reference TEXT UNIQUE, provider_ref TEXT, received_by INTEGER, note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')), paid_at TEXT);

CREATE TABLE IF NOT EXISTS complaints(
  id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT NOT NULL, contact TEXT NOT NULL, subject TEXT NOT NULL,
  message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', response TEXT, handled_by INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS attendance(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), clock_in TEXT NOT NULL, clock_out TEXT);

CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT NOT NULL, detail TEXT, ip TEXT, ua TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS rate_events(key TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rate ON rate_events(key, ts);
CREATE INDEX IF NOT EXISTS ix_res_room ON reservations(room_id, start_date, end_date);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS ix_items_station ON order_items(station, status);
"""


def connect(path):
    con = sqlite3.connect(path, isolation_level=None, timeout=15)  # autocommit; we open transactions explicitly
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


def get():
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close(_exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def q(sql, args=()):
    return get().execute(sql, args).fetchall()


def one(sql, args=()):
    return get().execute(sql, args).fetchone()


def run(sql, args=()):
    cur = get().execute(sql, args)
    return cur.lastrowid


@contextmanager
def transaction():
    """BEGIN IMMEDIATE takes the write lock up front, so stock checks and deductions cannot race."""
    con = get()
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def setting(key, default=""):
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key, value):
    run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def init_schema(app):
    con = connect(app.config["DB_PATH"])
    con.executescript(SCHEMA)
    con.close()


def init_app(app):
    app.teardown_appcontext(close)
    init_schema(app)
