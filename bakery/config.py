"""Barcha sozlamalar shu yerda. Maxfiy narsalar (token, baza manzili) faqat
Render'dagi Environment bo'limida turadi, GitHub'ga yozilmaydi."""
import os
from datetime import timedelta, timezone


def _ids(name: str, default: str) -> list:
    raw = os.getenv(name, default)
    return [int(x) for x in raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()]


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_NAME = os.getenv("SQLITE_PATH", "anvar_bakery.db")  # DATABASE_URL bo'lmasa shu fayl ishlatiladi

# --- Odamlar (Telegram ID) ---
ADMIN_IDS = _ids("ADMIN_IDS", "1264738478")
DAY_COURIER_ID = _int("DAY_COURIER_ID", 8319522689)      # kunduzgi kuryer
NIGHT_COURIER_ID = _int("NIGHT_COURIER_ID", 7114374623)  # tungi kuryer
COURIER_IDS = [DAY_COURIER_ID, NIGHT_COURIER_ID]

# --- Smenalar: har biri 12 soat, smena 07:00 va 19:00 da almashadi ---
DAY_SHIFT_START = _int("DAY_SHIFT_START", 7)
NIGHT_SHIFT_START = _int("NIGHT_SHIFT_START", 19)
# Kuryer oxirgi buyurtmani smena tugashidan shuncha soat oldin oladi (16:00 va 04:00)
LAST_ORDER_HOURS_BEFORE_END = _int("LAST_ORDER_HOURS_BEFORE_END", 3)

# --- Buyurtma qoidalari ---
MIN_DELIVERY_ITEMS = _int("MIN_DELIVERY_ITEMS", 2)  # bepul yetkazish uchun eng kam mahsulot
MAX_OPEN_ORDERS_PER_USER = 8
INITDATA_MAX_AGE = 3 * 24 * 3600  # Telegram initData necha soniya amal qiladi

TZ_UZ = timezone(timedelta(hours=5))  # Toshkent

# --- Mini App manzillari ---
PORT = _int("PORT", 10000)
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
CLIENT_URL = os.getenv("CLIENT_URL") or f"{PUBLIC_URL}/app/"
COURIER_URL = os.getenv("COURIER_URL") or f"{PUBLIC_URL}/app/kuryer/"
ADMIN_URL = os.getenv("ADMIN_URL") or f"{PUBLIC_URL}/app/admin/"

STATUSES = ("NEW", "COLLECTING", "ON_WAY", "DELIVERED", "CANCELLED")
