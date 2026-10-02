import os
import re
import sqlite3
from datetime import datetime, timezone

DB_PATH = os.getenv("DB_PATH", "orders.db")

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def _columns(con, table):
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}

def _add_column_if_missing(con, table, name, sql_type):
    if name not in _columns(con, table):
        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")

def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_user_id INTEGER NOT NULL,
            telegram_chat_id INTEGER NOT NULL,
            username TEXT,
            customer_name TEXT,
            network TEXT NOT NULL,
            package_id TEXT NOT NULL,
            package_name TEXT NOT NULL,
            amount REAL NOT NULL,
            service_phone TEXT NOT NULL,
            payer_phone TEXT,
            payer_name TEXT,
            claimed_transaction_id TEXT,
            status TEXT NOT NULL DEFAULT 'waiting_payment',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            paid_at TEXT,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sms_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_phone TEXT,
            payer_name TEXT,
            amount REAL,
            transaction_id TEXT UNIQUE,
            sms_sender TEXT,
            raw_message TEXT,
            received_at TEXT,
            created_at TEXT NOT NULL,
            matched_order_id INTEGER,
            FOREIGN KEY(matched_order_id) REFERENCES orders(id)
        );
        """)
        # Safe migration from V1
        _add_column_if_missing(con, "orders", "payer_name", "TEXT")
        _add_column_if_missing(con, "orders", "claimed_transaction_id", "TEXT")
        _add_column_if_missing(con, "sms_events", "payer_name", "TEXT")

def create_order(user_id, chat_id, username, customer_name, network, package_id, package_name, amount, service_phone):
    ts = now_iso()
    with connect() as con:
        cur = con.execute("""
            INSERT INTO orders (
                telegram_user_id, telegram_chat_id, username, customer_name,
                network, package_id, package_name, amount, service_phone,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting_payment', ?, ?)
        """, (
            user_id, chat_id, username, customer_name,
            network, package_id, package_name, amount, service_phone, ts, ts
        ))
        return cur.lastrowid

def get_order(order_id):
    with connect() as con:
        return con.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()

def normalize_name(name):
    if not name:
        return ""
    s = name.strip().lower()
    s = re.sub(r"[،,.:'\"`]+", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s

def set_payment_claim(order_id, payer_name=None, transaction_id=None):
    with connect() as con:
        con.execute("""
            UPDATE orders
            SET payer_name = ?, claimed_transaction_id = ?,
                status = 'awaiting_verification', updated_at = ?
            WHERE id = ?
        """, (payer_name, transaction_id, now_iso(), order_id))

def set_status(order_id, status):
    ts = now_iso()
    with connect() as con:
        if status == "paid":
            con.execute("""
                UPDATE orders
                SET status=?, updated_at=?, paid_at=COALESCE(paid_at, ?)
                WHERE id=?
            """, (status, ts, ts, order_id))
        elif status == "completed":
            con.execute("""
                UPDATE orders SET status=?, updated_at=?, completed_at=?
                WHERE id=?
            """, (status, ts, ts, order_id))
        else:
            con.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?",
                        (status, ts, order_id))

def find_match_for_payment(payer_name, amount, transaction_id):
    with connect() as con:
        # 1) Strong match: exact transaction ID + amount
        if transaction_id:
            rows = con.execute("""
                SELECT * FROM orders
                WHERE status = 'awaiting_verification'
                  AND claimed_transaction_id = ?
                  AND ABS(amount - ?) < 0.001
                ORDER BY id DESC
                LIMIT 2
            """, (transaction_id, amount)).fetchall()
            if rows:
                return rows, "transaction_id"

        # 2) Fallback: normalized payer name + amount, only if unique
        if payer_name:
            pending = con.execute("""
                SELECT * FROM orders
                WHERE status = 'awaiting_verification'
                  AND ABS(amount - ?) < 0.001
                  AND payer_name IS NOT NULL
                ORDER BY id DESC
                LIMIT 20
            """, (amount,)).fetchall()

            target = normalize_name(payer_name)
            rows = [r for r in pending if normalize_name(r["payer_name"]) == target]
            return rows[:2], "payer_name_amount"

        return [], None

def save_sms_event(payer_name, amount, transaction_id, sms_sender, raw_message, received_at, matched_order_id=None):
    with connect() as con:
        con.execute("""
            INSERT OR IGNORE INTO sms_events (
                payer_name, amount, transaction_id, sms_sender, raw_message,
                received_at, created_at, matched_order_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            payer_name, amount, transaction_id, sms_sender, raw_message,
            received_at, now_iso(), matched_order_id
        ))

def transaction_exists(transaction_id):
    if not transaction_id:
        return False
    with connect() as con:
        return con.execute(
            "SELECT 1 FROM sms_events WHERE transaction_id=?",
            (transaction_id,)
        ).fetchone() is not None
