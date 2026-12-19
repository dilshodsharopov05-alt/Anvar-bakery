"""Biznes mantiq: foydalanuvchilar, mahsulotlar, buyurtmalar.
Bu yerda Telegram yo'q, faqat baza. Funksiyalar oddiy (sinxron), API ularni alohida oqimda ishga tushiradi."""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime

from . import config, shifts
from .db import DB


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


@dataclass
class Actor:
    uid: int
    is_admin: bool = False
    is_courier: bool = False


def now() -> datetime:
    return datetime.now(config.TZ_UZ)


def stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def format_sum(v) -> str:
    return f"{int(v or 0):,}".replace(",", " ") + " so'm"


def clean_name(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("‽", "")).strip()[:60]


def normalize_phone(raw):
    d = re.sub(r"\D", "", str(raw or ""))
    if d.startswith("998") and len(d) == 12:
        d = d[3:]
    if len(d) != 9:
        return None
    return f"+998 {d[:2]} {d[2:5]} {d[5:7]} {d[7:9]}"


# ---------------- foydalanuvchilar ----------------
def upsert_user(user_id, full_name="", username="", phone="", address=""):
    if not user_id:
        return
    with DB() as db:
        u = db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
        if u:
            db.run("UPDATE users SET full_name=?, username=?, phone=?, last_address=? WHERE user_id=?",
                   (full_name or u["full_name"], username or u["username"], phone or u["phone"],
                    address or u["last_address"], user_id))
        else:
            db.run("INSERT INTO users (user_id, full_name, username, phone, last_address, created_at)"
                   " VALUES (?,?,?,?,?,?)", (user_id, full_name, username, phone, address, stamp(now())))


def get_profile(uid):
    with DB() as db:
        u = db.one("SELECT * FROM users WHERE user_id=?", (uid,)) or \
            {"user_id": uid, "full_name": "", "phone": "", "last_address": ""}
        st = db.one("SELECT COUNT(*) AS cnt, COALESCE(SUM(total_amount),0) AS tot FROM orders"
                    " WHERE user_id=? AND status!='CANCELLED'", (uid,))
    u["order_count"], u["total_spent"] = st["cnt"], st["tot"]
    if u.get("full_name") == "Mijoz":
        u["full_name"] = ""
    return u


def update_profile(uid, data):
    phone = ""
    if str(data.get("phone") or "").strip():
        phone = normalize_phone(data.get("phone"))
        if not phone:
            raise ApiError("Telefon raqamni to'liq kiriting")
    upsert_user(uid, clean_name(data.get("full_name")), "", phone,
                str(data.get("last_address") or "").strip()[:300])


def list_users():
    with DB() as db:
        return db.all("""SELECT u.user_id, u.full_name, u.phone, u.last_address, u.created_at,
                COUNT(o.id) AS order_count,
                COALESCE(SUM(CASE WHEN o.status != 'CANCELLED' THEN o.total_amount ELSE 0 END), 0) AS total_spent
            FROM users u LEFT JOIN orders o ON u.user_id = o.user_id
            GROUP BY u.user_id, u.full_name, u.phone, u.last_address, u.created_at
            ORDER BY total_spent DESC""")


# ---------------- mahsulotlar ----------------
def _product_view(p, base):
    ref = p.get("tg_file_id") or p.get("tg_file_path")
    if ref:
        url = f"{base}/api/products/{p['id']}/image?v={hashlib.md5(ref.encode()).hexdigest()[:8]}"
    else:
        url = p.get("image_url") or ""
    return {"id": p["id"], "name": p["name"], "category": p.get("category") or "bread",
            "description": p.get("description") or "", "price": p["price"], "image_url": url}


def list_products(base):
    with DB() as db:
        return [_product_view(p, base) for p in db.all("SELECT * FROM products ORDER BY id ASC")]


def product_image_ref(pid):
    with DB() as db:
        return db.one("SELECT tg_file_id, tg_file_path, image_url FROM products WHERE id=?", (pid,))


def save_product(fields, tg_file_id=None):
    name = str(fields.get("name") or "").strip()[:80]
    try:
        price = int(float(fields.get("price") or 0))
    except ValueError:
        price = 0
    if not name or price <= 0 or price > 100_000_000:
        raise ApiError("Mahsulot nomi va narxini to'g'ri kiriting")
    category = fields.get("category") if fields.get("category") in ("hotdog", "burger", "bread") else "bread"
    desc = str(fields.get("description") or "").strip()[:120]
    url = str(fields.get("image_url") or "").strip()
    if url and not re.match(r"^https?://", url):
        raise ApiError("Rasm havolasi http:// yoki https:// bilan boshlanishi kerak")
    pid = int(fields["id"]) if str(fields.get("id") or "").isdigit() else None
    with DB() as db:
        if pid:
            db.run("UPDATE products SET name=?, category=?, description=?, price=? WHERE id=?",
                   (name, category, desc, price, pid))
            if tg_file_id:
                db.run("UPDATE products SET tg_file_id=?, tg_file_path=NULL, image_url='' WHERE id=?", (tg_file_id, pid))
            elif url:
                db.run("UPDATE products SET image_url=?, tg_file_id=NULL, tg_file_path=NULL WHERE id=?", (url, pid))
            return pid
        return db.insert("INSERT INTO products (name, category, description, price, image_url, tg_file_id)"
                         " VALUES (?,?,?,?,?,?)", (name, category, desc, price, "" if tg_file_id else url, tg_file_id))


def delete_product(pid):
    with DB() as db:
        db.run("DELETE FROM products WHERE id=?", (pid,))


# ---------------- buyurtmalar ----------------
def order_view(o):
    if not o:
        return None
    o = dict(o)
    try:
        o["items"] = json.loads(o.pop("items_json", None) or "[]")
    except ValueError:
        o["items"] = []
    o["held"] = bool(o.get("release_at") and o["release_at"] > stamp(now()) and o.get("status") == "NEW")
    return o


def get_order(oid):
    with DB() as db:
        return db.one("SELECT * FROM orders WHERE id=?", (oid,))


def _items_text(items):
    return "\n".join(f"• {i['name']} — {i['qty']} ta" for i in items)


def create_order(uid, data, phone_order=False):
    """Yangi buyurtma. Narx va jami summa serverda bazadagi narxlardan hisoblanadi."""
    name = clean_name(data.get("client_name")) or ("Telefon mijoz" if phone_order else "")
    if len(name) < 2:
        raise ApiError("Ism va familiyangizni kiriting")
    phone = normalize_phone(data.get("phone"))
    if not phone:
        raise ApiError("Telefon raqamni to'liq kiriting")
    dtype = data.get("delivery_type")
    if dtype not in ("delivery", "pickup"):
        raise ApiError("Qabul qilish usulini tanlang")

    lat = lng = None
    try:
        la, ln = float(data.get("lat")), float(data.get("lng"))
        if -90 <= la <= 90 and -180 <= ln <= 180:
            lat, lng = la, ln
    except (TypeError, ValueError):
        pass
    address = str(data.get("address") or "").strip()[:300]
    if dtype == "pickup":
        address = "Labzak dan olib ketish"
        lat = lng = None
    elif not address and lat is None:
        raise ApiError("Manzilni yozing yoki GPS lokatsiya biriktiring")
    address = address or "GPS lokatsiya"

    raw = data.get("items")
    if not isinstance(raw, list) or not raw or len(raw) > 60:
        raise ApiError("Savatcha bo'sh")
    want = {}
    for it in raw:
        try:
            pid, qty = int(it.get("id")), int(it.get("qty"))
        except (TypeError, ValueError, AttributeError):
            raise ApiError("Mahsulot ma'lumoti noto'g'ri")
        if not 1 <= qty <= 500:
            raise ApiError("Mahsulot soni 1 dan 500 gacha bo'lishi kerak")
        want[pid] = want.get(pid, 0) + qty
    qty_total = sum(want.values())
    if not phone_order and dtype == "delivery" and qty_total < config.MIN_DELIVERY_ITEMS:
        raise ApiError(f"Bepul yetkazish uchun kamida {config.MIN_DELIVERY_ITEMS} ta mahsulot kerak")

    t = now()
    if dtype == "delivery":
        shift, release = shifts.route_delivery(t)
        courier_id = shifts.courier_for(shift)
    else:
        shift, release, courier_id = shifts.current_shift(t), None, None

    with DB() as db:
        marks = ",".join("?" * len(want))
        found = {p["id"]: p for p in db.all(f"SELECT id, name, price FROM products WHERE id IN ({marks})", tuple(want))}
        if len(found) != len(want):
            raise ApiError("Ba'zi mahsulotlar sotuvdan olingan. Menyuni yangilab, qayta urinib ko'ring.")
        if uid > 0:
            n = db.one("SELECT COUNT(*) AS c FROM orders WHERE user_id=? AND status IN ('NEW','COLLECTING','ON_WAY')", (uid,))["c"]
            if n >= config.MAX_OPEN_ORDERS_PER_USER:
                raise ApiError("Sizda juda ko'p yakunlanmagan buyurtma bor. Avval ularni kuting.")
        items = [{"id": pid, "name": found[pid]["name"], "qty": q, "price": found[pid]["price"]} for pid, q in want.items()]
        total = sum(i["price"] * i["qty"] for i in items)
        oid = db.insert(
            """INSERT INTO orders (user_id, client_name, phone, delivery_type, address, lat, lng, items_json,
                items_text, total_amount, status, shift, courier_id, courier_name, z_closed, created_at,
                release_at, courier_notified) VALUES (?,?,?,?,?,?,?,?,?,?,'NEW',?,?,?,0,?,?,?)""",
            (uid, name, phone, dtype, address, lat, lng, json.dumps(items, ensure_ascii=False), _items_text(items),
             total, shift, courier_id, shifts.shift_label(shift) if courier_id else None, stamp(t),
             stamp(release) if release else None, 0 if courier_id else 1))
        order = db.one("SELECT * FROM orders WHERE id=?", (oid,))
    if uid > 0:
        upsert_user(uid, name, "", phone, address if dtype == "delivery" else "")
    return order_view(order)


def orders_of_user(uid):
    with DB() as db:
        return [order_view(o) for o in db.all("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 30", (uid,))]


def orders_for_courier(courier_id):
    """courier_id None bo'lsa (admin) hammasi. Kuryer smenasi boshlanmagan buyurtmalarni ko'rmaydi."""
    base = "SELECT * FROM orders WHERE delivery_type='delivery' AND status != 'CANCELLED' AND z_closed=0"
    with DB() as db:
        if courier_id is None:
            rows = db.all(base + " ORDER BY id DESC LIMIT 100")
        else:
            rows = db.all(base + " AND courier_id=? AND (release_at IS NULL OR release_at <= ?) ORDER BY id DESC LIMIT 100",
                          (courier_id, stamp(now())))
    return [order_view(o) for o in rows]


def orders_for_admin():
    with DB() as db:
        return [order_view(o) for o in db.all("SELECT * FROM orders ORDER BY id DESC LIMIT 200")]


def _need_order(db, oid):
    o = db.one("SELECT * FROM orders WHERE id=?", (oid,))
    if not o:
        raise ApiError("Buyurtma topilmadi", 404)
    if o["z_closed"]:
        raise ApiError("Z-Achot yopilgan buyurtmani o'zgartirib bo'lmaydi")
    return o


def set_status(actor: Actor, oid, new_status):
    """Holatni o'zgartiradi. Qaytaradi: (buyurtma, eski_holat)."""
    if new_status not in config.STATUSES:
        raise ApiError("Noto'g'ri holat")
    with DB() as db:
        o = _need_order(db, oid)
        old = o["status"]
        if not actor.is_admin:
            if actor.is_courier and o["courier_id"] == actor.uid:
                ok = (new_status == "COLLECTING" and old == "NEW") or \
                     (new_status == "ON_WAY" and old in ("NEW", "COLLECTING")) or \
                     (new_status == "DELIVERED" and old in ("NEW", "COLLECTING", "ON_WAY"))
                if not ok and new_status != old:
                    raise ApiError("Bu holatga o'tib bo'lmaydi")
            elif o["user_id"] == actor.uid and new_status == "CANCELLED":
                if old != "NEW":
                    raise ApiError("Buyurtma allaqachon yig'ilmoqda, bekor qilib bo'lmaydi")
            else:
                raise ApiError("Ruxsat yo'q", 403)
        if new_status != old:
            # Holat shu orada boshqa birov tomonidan o'zgargan bo'lsa, ustidan yozib yubormaymiz
            if db.run("UPDATE orders SET status=? WHERE id=? AND status=? AND z_closed=0",
                      (new_status, oid, old)) != 1:
                raise ApiError("Buyurtma holati hozirgina o'zgardi. Ro'yxatni yangilab, qayta urinib ko'ring.", 409)
        o["status"] = new_status
    return order_view(o), old


def edit_order(actor: Actor, oid, data):
    with DB() as db:
        o = _need_order(db, oid)
        if not actor.is_admin:
            if o["user_id"] != actor.uid:
                raise ApiError("Ruxsat yo'q", 403)
            if o["status"] != "NEW":
                raise ApiError("Buyurtma yig'ilmoqda, tahrirlab bo'lmaydi")
        phone = o["phone"]
        if data.get("phone") is not None:
            phone = normalize_phone(data.get("phone"))
            if not phone:
                raise ApiError("Telefon raqamni to'liq kiriting")
        address = o["address"]
        if data.get("address") is not None and o["delivery_type"] == "delivery":
            address = str(data["address"]).strip()[:300] or address
        items_json, items_text, total = o["items_json"], o["items_text"], o["total_amount"]
        if actor.is_admin and isinstance(data.get("items"), list):
            old_items = {i["id"]: i for i in json.loads(o["items_json"] or "[]")}
            items = []
            for it in data["items"]:
                try:
                    pid, qty = int(it["id"]), int(it["qty"])
                except (KeyError, TypeError, ValueError):
                    raise ApiError("Mahsulot ma'lumoti noto'g'ri")
                if pid in old_items and 0 < qty <= 500:
                    items.append({**old_items[pid], "qty": qty})
            if not items:
                raise ApiError("Kamida bitta mahsulot qolishi kerak. Butunlay olib tashlash uchun buyurtmani bekor qiling.")
            items_json, items_text = json.dumps(items, ensure_ascii=False), _items_text(items)
            total = sum(i["price"] * i["qty"] for i in items)
        db.run("UPDATE orders SET phone=?, address=?, items_json=?, items_text=?, total_amount=? WHERE id=?",
               (phone, address, items_json, items_text, total, oid))
        return order_view(db.one("SELECT * FROM orders WHERE id=?", (oid,)))


def transfer_order(actor: Actor, oid):
    """Buyurtmani sherigiga uzatadi. Qaytaradi: (buyurtma, yangi_kuryer_id)."""
    with DB() as db:
        o = _need_order(db, oid)
        if not actor.is_admin and o["courier_id"] != actor.uid:
            raise ApiError("Ruxsat yo'q", 403)
        if o["delivery_type"] != "delivery" or o["status"] in ("DELIVERED", "CANCELLED"):
            raise ApiError("Bu buyurtmani uzatib bo'lmaydi")
        cur = o["courier_id"] or actor.uid
        target_shift = "NIGHT" if cur == config.DAY_COURIER_ID else "DAY"
        target = shifts.courier_for(target_shift)
        db.run("UPDATE orders SET courier_id=?, shift=?, courier_name=?, release_at=NULL, courier_notified=1 WHERE id=?",
               (target, target_shift, shifts.shift_label(target_shift), oid))
        return order_view(db.one("SELECT * FROM orders WHERE id=?", (oid,))), target


def claim_courier_notice(oid) -> bool:
    """Kuryerga xabar yuborish huquqini oladi (ikki marta yuborilib ketmasligi uchun)."""
    with DB() as db:
        return db.run("UPDATE orders SET courier_notified=1 WHERE id=? AND courier_notified=0 AND status='NEW'", (oid,)) == 1


def due_courier_notices():
    """Vaqti kelgan, lekin kuryerga hali xabar yuborilmagan buyurtmalar."""
    with DB() as db:
        return [order_view(o) for o in db.all(
            "SELECT * FROM orders WHERE courier_notified=0 AND status='NEW' AND delivery_type='delivery'"
            " AND (release_at IS NULL OR release_at <= ?)", (stamp(now()),))]


def batch_update(courier_id, action):
    """Kuryerning barcha buyurtmalarini birdaniga yig'ishga olish / yo'lga chiqarish.
    courier_id None bo'lsa (admin) hammasi. Qaytaradi: o'zgargan buyurtmalar ro'yxati."""
    if action not in ("COLLECT", "ON_WAY"):
        raise ApiError("Noto'g'ri amal")
    src, dst = ("NEW", "COLLECTING") if action == "COLLECT" else ("COLLECTING", "ON_WAY")
    sql = "SELECT * FROM orders WHERE delivery_type='delivery' AND z_closed=0 AND status=? AND (release_at IS NULL OR release_at <= ?)"
    args = [src, stamp(now())]
    if courier_id is not None:
        sql, args = sql + " AND courier_id=?", args + [courier_id]
    with DB() as db:
        rows = db.all(sql, tuple(args))
        if rows:
            marks = ",".join("?" * len(rows))
            db.run(f"UPDATE orders SET status=? WHERE id IN ({marks})", (dst, *[r["id"] for r in rows]))
    return [order_view(r) for r in rows]
