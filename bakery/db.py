"""Baza bilan ishlash: DATABASE_URL bo'lsa PostgreSQL, bo'lmasa SQLite fayl.
Render'ning bepul tarifida fayl tizimi o'chib ketadi, shuning uchun PostgreSQL ishlating."""
import re
import sqlite3

from . import config

try:
    import psycopg2
    import psycopg2.extras
    HAS_PG = True
except ImportError:  # pragma: no cover
    HAS_PG = False

USE_PG = bool(config.DATABASE_URL and HAS_PG)


class DB:
    """with DB() as db: ... -- oxirida o'zi commit/rollback qiladi va yopadi."""

    def __init__(self):
        if USE_PG:
            self.conn = psycopg2.connect(config.DATABASE_URL, sslmode="require", connect_timeout=15)
            self.cur = self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        else:
            self.conn = sqlite3.connect(config.DB_NAME, timeout=15, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.cur = self.conn.cursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type:
                self.conn.rollback()
            else:
                self.conn.commit()
        finally:
            self.cur.close()
            self.conn.close()
        return False

    def run(self, sql, params=()):
        """So'rovni bajaradi, o'zgargan qatorlar sonini qaytaradi."""
        self.cur.execute(sql.replace("?", "%s") if USE_PG else sql, params)
        return self.cur.rowcount

    def one(self, sql, params=()):
        self.run(sql, params)
        row = self.cur.fetchone()
        return dict(row) if row else None

    def all(self, sql, params=()):
        self.run(sql, params)
        return [dict(r) for r in self.cur.fetchall()]

    def insert(self, sql, params=()):
        """INSERT qiladi va yangi qator ID sini qaytaradi."""
        if USE_PG:
            self.run(sql + " RETURNING id", params)
            return self.cur.fetchone()["id"]
        self.run(sql, params)
        return self.cur.lastrowid

    def has_column(self, table, column):
        if USE_PG:
            return bool(self.one(
                "SELECT 1 AS x FROM information_schema.columns WHERE table_name=? AND column_name=?",
                (table, column)))
        return any(r["name"] == column for r in self.all(f"PRAGMA table_info({table})"))


def init_db():
    with DB() as db:
        pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
        db.run("""CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY, full_name TEXT, username TEXT, phone TEXT,
            last_address TEXT, created_at TEXT)""")
        db.run(f"""CREATE TABLE IF NOT EXISTS products (
            id {pk}, name TEXT NOT NULL, category TEXT DEFAULT 'bread', description TEXT,
            price INTEGER NOT NULL, image_url TEXT)""")
        db.run(f"""CREATE TABLE IF NOT EXISTS orders (
            id {pk}, user_id BIGINT, client_name TEXT, phone TEXT, delivery_type TEXT,
            address TEXT, lat DOUBLE PRECISION, lng DOUBLE PRECISION, items_json TEXT,
            items_text TEXT, total_amount INTEGER, status TEXT, shift TEXT, courier_id BIGINT,
            courier_name TEXT, z_closed INTEGER DEFAULT 0, created_at TEXT)""")
        db.run(f"""CREATE TABLE IF NOT EXISTS z_reports (
            id {pk}, shift TEXT, courier_id BIGINT, courier_name TEXT, order_count INTEGER,
            total_cash INTEGER, items_summary TEXT, closed_at TEXT)""")

        # Eski bazalarga yangi ustunlarni qo'shish
        for table, col, decl in (
            ("products", "category", "TEXT DEFAULT 'bread'"),
            ("products", "tg_file_id", "TEXT"),
            ("products", "tg_file_path", "TEXT"),
            ("orders", "release_at", "TEXT"),
            ("orders", "courier_notified", "INTEGER DEFAULT 0"),
        ):
            if not db.has_column(table, col):
                db.run(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                if col == "courier_notified":  # eski buyurtmalar uchun qayta xabar yuborilmasin
                    db.run("UPDATE orders SET courier_notified=1")

        # Eski kod rasm havolasiga bot tokenini yozib qo'ygan edi: tokenni bazadan olib tashlaymiz
        pat = re.compile(r"^https://api\.telegram\.org/file/bot[^/]+/(.+)$")
        for p in db.all("SELECT id, image_url FROM products WHERE image_url LIKE ?",
                        ("https://api.telegram.org/file/bot%",)):
            m = pat.match(p["image_url"] or "")
            db.run("UPDATE products SET tg_file_path=?, image_url='' WHERE id=?",
                   (m.group(1) if m else None, p["id"]))
