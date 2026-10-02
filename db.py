import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DB_PATH", "orders.db")
IS_POSTGRES = DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://")


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _pg_connect():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def connect():
    if IS_POSTGRES:
        return _pg_connect()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _sql(sql):
    return sql.replace("?", "%s") if IS_POSTGRES else sql


def _execute(con, sql, params=()):
    return con.execute(_sql(sql), params)


def _fetchone(con, sql, params=()):
    return _execute(con, sql, params).fetchone()


def _fetchall(con, sql, params=()):
    return _execute(con, sql, params).fetchall()


def _columns_sqlite(con, table):
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column_if_missing_sqlite(con, table, name, sql_type):
    if name not in _columns_sqlite(con, table):
        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


def _create_schema(con):
    if IS_POSTGRES:
        con.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id BIGSERIAL PRIMARY KEY,
            telegram_user_id BIGINT NOT NULL,
            telegram_chat_id BIGINT NOT NULL,
            username TEXT,
            customer_name TEXT,
            network TEXT NOT NULL,
            package_id TEXT NOT NULL,
            package_name TEXT NOT NULL,
            amount DOUBLE PRECISION NOT NULL,
            service_phone TEXT NOT NULL,
            payer_phone TEXT,
            payer_name TEXT,
            claimed_transaction_id TEXT,
            status TEXT NOT NULL DEFAULT 'waiting_payment',
            quantity INTEGER NOT NULL DEFAULT 1000,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            paid_at TEXT,
            completed_at TEXT
        )
        """)
        con.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1000")
        con.execute("""
        CREATE TABLE IF NOT EXISTS sms_events (
            id BIGSERIAL PRIMARY KEY,
            from_phone TEXT,
            payer_name TEXT,
            amount DOUBLE PRECISION,
            transaction_id TEXT UNIQUE,
            sms_sender TEXT,
            raw_message TEXT,
            received_at TEXT,
            created_at TEXT NOT NULL,
            matched_order_id BIGINT REFERENCES orders(id)
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS networks (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            sort_order INTEGER NOT NULL DEFAULT 0
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS packages (
            id TEXT PRIMARY KEY,
            network TEXT NOT NULL REFERENCES networks(code),
            name TEXT NOT NULL,
            price DOUBLE PRECISION NOT NULL,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            sort_order INTEGER NOT NULL DEFAULT 0,
            description TEXT,
            min_qty INTEGER DEFAULT 1,
            max_qty INTEGER DEFAULT 100000,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        con.execute("ALTER TABLE packages ADD COLUMN IF NOT EXISTS description TEXT")
        con.execute("ALTER TABLE packages ADD COLUMN IF NOT EXISTS min_qty INTEGER DEFAULT 1")
        con.execute("ALTER TABLE packages ADD COLUMN IF NOT EXISTS max_qty INTEGER DEFAULT 100000")
        con.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
    else:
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
            quantity INTEGER NOT NULL DEFAULT 1000,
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
        CREATE TABLE IF NOT EXISTS networks (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS packages (
            id TEXT PRIMARY KEY,
            network TEXT NOT NULL,
            name TEXT NOT NULL,
            price REAL NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            description TEXT,
            min_qty INTEGER DEFAULT 1,
            max_qty INTEGER DEFAULT 100000,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(network) REFERENCES networks(code)
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """)
        _add_column_if_missing_sqlite(con, "orders", "payer_name", "TEXT")
        _add_column_if_missing_sqlite(con, "orders", "claimed_transaction_id", "TEXT")
        _add_column_if_missing_sqlite(con, "sms_events", "payer_name", "TEXT")
        _add_column_if_missing_sqlite(con, "packages", "description", "TEXT")
        _add_column_if_missing_sqlite(con, "packages", "min_qty", "INTEGER DEFAULT 1")
        _add_column_if_missing_sqlite(con, "packages", "max_qty", "INTEGER DEFAULT 100000")
        _add_column_if_missing_sqlite(con, "orders", "quantity", "INTEGER DEFAULT 1000")


def _seed_defaults(con):
    defaults = [
        ("pubg", "شدات ببجي (PUBG UC)", 1),
        ("freefire", "جواهر فري فاير (Free Fire)", 2),
        ("psn", "بطاقات بلايستيشن (PSN)", 3),
        ("netflix", "حسابات نتفليكس (Netflix)", 4),
    ]
    for code, name, order in defaults:
        if IS_POSTGRES:
            con.execute(
                "INSERT INTO networks(code,name,active,sort_order) VALUES (%s,%s,TRUE,%s) ON CONFLICT (code) DO NOTHING",
                (code, name, order),
            )
        else:
            con.execute(
                "INSERT OR IGNORE INTO networks(code,name,active,sort_order) VALUES (?,?,1,?)",
                (code, name, order),
            )

    package_count = _fetchone(con, "SELECT COUNT(*) AS c FROM packages")["c"]
    if int(package_count) == 0:
        # Seed some dummy packages for digital products
        dummy_packages = [
            ("pubg_60", "pubg", "60 UC", 50.0, 1),
            ("pubg_325", "pubg", "325 UC", 250.0, 2),
            ("ff_100", "freefire", "100 Diamonds", 45.0, 3),
            ("psn_10", "psn", "PSN $10 (US)", 600.0, 4),
        ]
        for pid, net, name, price, order in dummy_packages:
            _execute(
                con,
                "INSERT INTO packages(id,network,name,price,active,sort_order,description,min_qty,max_qty,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (pid, net, name, float(price), True if IS_POSTGRES else 1, order, None, 1, 10000, now_iso(), now_iso()),
            )

    default_settings = {
        "wallet_number": os.getenv("PAYMENT_WALLET_NUMBER", "01XXXXXXXXX"),
        "payment_confirmed_message": (
            "✅ تم التحقق من الدفع تلقائياً للطلب #{order_id}\n"
            "المبلغ: {amount:.2f} جنيه\n"
            "رقم المعاملة: {transaction_id}\n\n"
            "جارٍ تنفيذ الطلب (جلب الكود/الشحن)..."
        ),
        "manual_payment_confirmed_message": "✅ تم تأكيد دفع الطلب #{order_id}.\nجارٍ تنفيذ الطلب...",
        "order_completed_message": (
            "🎉 تم تنفيذ الطلب #{order_id} بنجاح.\n"
            "المنتج: {package_name}\n"
            "التفاصيل/الكود: تم الإرسال."
        ),
        "payment_rejected_message": (
            "❌ لم يتم تأكيد دفع الطلب #{order_id}.\n"
            "راجع بيانات التحويل أو تواصل مع الدعم."
        ),
    }
    for key, value in default_settings.items():
        if IS_POSTGRES:
            con.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES (%s,%s,%s) ON CONFLICT (key) DO NOTHING",
                (key, value, now_iso()),
            )
        else:
            con.execute(
                "INSERT OR IGNORE INTO settings(key,value,updated_at) VALUES (?,?,?)",
                (key, value, now_iso()),
            )


def init_db():
    with connect() as con:
        _create_schema(con)
        _seed_defaults(con)


def create_order(user_id, chat_id, username, customer_name, network, package_id, package_name, amount, service_phone, quantity=1000):
    user_id = user_id or 0
    chat_id = chat_id or 0
    username = username or "web_user"
    ts = now_iso()
    with connect() as con:
        if IS_POSTGRES:
            row = con.execute("""
                INSERT INTO orders (
                    telegram_user_id, telegram_chat_id, username, customer_name,
                    network, package_id, package_name, amount, service_phone, quantity,
                    status, created_at, updated_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'waiting_payment',%s,%s)
                RETURNING id
            """, (user_id, chat_id, username, customer_name, network, package_id, package_name, amount, service_phone, quantity, ts, ts)).fetchone()
            return int(row["id"])
        cur = con.execute("""
            INSERT INTO orders (
                telegram_user_id, telegram_chat_id, username, customer_name,
                network, package_id, package_name, amount, service_phone, quantity,
                status, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,'waiting_payment',?,?)
        """, (user_id, chat_id, username, customer_name, network, package_id, package_name, amount, service_phone, quantity, ts, ts))
        return cur.lastrowid


def get_order(order_id):
    with connect() as con:
        return _fetchone(con, "SELECT * FROM orders WHERE id = ?", (order_id,))


def list_orders(limit=10, status=None):
    with connect() as con:
        if status:
            return _fetchall(con, "SELECT * FROM orders WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        return _fetchall(con, "SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,))


def normalize_name(name):
    if not name:
        return ""
    s = name.strip().lower()
    s = re.sub(r"[،,.:'\"`]+", " ", s)
    return re.sub(r"\s+", " ", s)


def set_payment_claim(order_id, payer_name=None, transaction_id=None):
    with connect() as con:
        _execute(con, """
            UPDATE orders SET payer_name=?, claimed_transaction_id=?,
            status='awaiting_verification', updated_at=? WHERE id=?
        """, (payer_name, transaction_id, now_iso(), order_id))


def set_status(order_id, status):
    ts = now_iso()
    with connect() as con:
        if status == "paid":
            _execute(con, "UPDATE orders SET status=?,updated_at=?,paid_at=COALESCE(paid_at,?) WHERE id=?", (status, ts, ts, order_id))
        elif status == "completed":
            _execute(con, "UPDATE orders SET status=?,updated_at=?,completed_at=? WHERE id=?", (status, ts, ts, order_id))
        else:
            _execute(con, "UPDATE orders SET status=?,updated_at=? WHERE id=?", (status, ts, order_id))


def find_match_for_payment(payer_name, amount, transaction_id):
    with connect() as con:
        if transaction_id:
            rows = _fetchall(con, """
                SELECT * FROM orders WHERE status='awaiting_verification'
                AND claimed_transaction_id=? AND ABS(amount-?) < 0.001
                ORDER BY id DESC LIMIT 2
            """, (transaction_id, amount))
            if rows:
                return rows, "transaction_id"
        if payer_name:
            pending = _fetchall(con, """
                SELECT * FROM orders WHERE status='awaiting_verification'
                AND ABS(amount-?) < 0.001 AND payer_name IS NOT NULL
                ORDER BY id DESC LIMIT 20
            """, (amount,))
            target = normalize_name(payer_name)
            rows = [r for r in pending if normalize_name(r["payer_name"]) == target]
            return rows[:2], "payer_name_amount"
        return [], None


def save_sms_event(payer_name, amount, transaction_id, sms_sender, raw_message, received_at, matched_order_id=None):
    with connect() as con:
        if IS_POSTGRES:
            con.execute("""
                INSERT INTO sms_events(payer_name,amount,transaction_id,sms_sender,raw_message,received_at,created_at,matched_order_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (transaction_id) DO NOTHING
            """, (payer_name, amount, transaction_id, sms_sender, raw_message, received_at, now_iso(), matched_order_id))
        else:
            con.execute("""
                INSERT OR IGNORE INTO sms_events(payer_name,amount,transaction_id,sms_sender,raw_message,received_at,created_at,matched_order_id)
                VALUES (?,?,?,?,?,?,?,?)
            """, (payer_name, amount, transaction_id, sms_sender, raw_message, received_at, now_iso(), matched_order_id))


def transaction_exists(transaction_id):
    if not transaction_id:
        return False
    with connect() as con:
        return _fetchone(con, "SELECT 1 AS x FROM sms_events WHERE transaction_id=?", (transaction_id,)) is not None


# ----- Networks / packages -----
def list_networks(active_only=True):
    with connect() as con:
        sql = "SELECT * FROM networks"
        if active_only:
            sql += " WHERE active=" + ("TRUE" if IS_POSTGRES else "1")
        sql += " ORDER BY sort_order, name"
        return _fetchall(con, sql)


def get_network(code):
    with connect() as con:
        return _fetchone(con, "SELECT * FROM networks WHERE code=?", (code,))


def list_packages(network=None, active_only=True):
    with connect() as con:
        sql = "SELECT * FROM packages"
        conds = []
        params = []
        if network:
            conds.append("network=?")
            params.append(network)
        if active_only:
            conds.append("active=" + ("TRUE" if IS_POSTGRES else "1"))
        
        if conds:
            sql += " WHERE " + " AND ".join(conds)
            
        sql += " ORDER BY sort_order, created_at, id"
        return _fetchall(con, sql, tuple(params))


def get_package(package_id):
    with connect() as con:
        return _fetchone(con, "SELECT * FROM packages WHERE id=?", (package_id,))


def add_package(network, name, price, service_id=None, description=None, min_qty=1, max_qty=100000):
    if service_id and str(service_id).strip():
        package_id = str(service_id).strip()
    else:
        prefix = {"vodafone":"vf", "orange":"or", "etisalat":"et", "we":"we"}.get(network, network[:2])
        package_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    ts = now_iso()
    with connect() as con:
        row = _fetchone(con, "SELECT COALESCE(MAX(sort_order),0) AS m FROM packages WHERE network=?", (network,))
        order = int(row["m"] or 0) + 1
        _execute(con, "INSERT INTO packages(id,network,name,price,active,sort_order,description,min_qty,max_qty,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (package_id, network, name, float(price), True if IS_POSTGRES else 1, order, description, min_qty, max_qty, ts, ts))
    return package_id


def update_package_name(package_id, name):
    with connect() as con:
        _execute(con, "UPDATE packages SET name=?,updated_at=? WHERE id=?", (name, now_iso(), package_id))


def update_package_price(package_id, price):
    with connect() as con:
        _execute(con, "UPDATE packages SET price=?,updated_at=? WHERE id=?", (float(price), now_iso(), package_id))


def toggle_package(package_id):
    with connect() as con:
        p = _fetchone(con, "SELECT active FROM packages WHERE id=?", (package_id,))
        if not p:
            return None
        active = bool(p["active"])
        new_value = not active
        _execute(con, "UPDATE packages SET active=?,updated_at=? WHERE id=?", (new_value if IS_POSTGRES else int(new_value), now_iso(), package_id))
        return new_value


def delete_package(package_id):
    with connect() as con:
        _execute(con, "DELETE FROM packages WHERE id=?", (package_id,))

def clear_catalog():
    with connect() as con:
        _execute(con, "DELETE FROM packages")
        _execute(con, "DELETE FROM networks")


# ----- Settings -----
def get_setting(key, default=""):
    with connect() as con:
        row = _fetchone(con, "SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default


def set_setting(key, value):
    with connect() as con:
        if IS_POSTGRES:
            con.execute("""
                INSERT INTO settings(key,value,updated_at) VALUES (%s,%s,%s)
                ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at
            """, (key, value, now_iso()))
        else:
            con.execute("""
                INSERT INTO settings(key,value,updated_at) VALUES (?,?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
            """, (key, value, now_iso()))
