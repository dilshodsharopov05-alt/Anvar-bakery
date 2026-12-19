"""Z-Achot, statistika va Excel hisobot."""
import io
import json
from datetime import timedelta

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from . import config, shifts
from .db import DB
from .services import ApiError, format_sum, now, stamp


def close_z(courier_id):
    """Smena Z-Achoti: kuryer topshirgan buyurtmalar va shu smenada olib ketilgan buyurtmalar
    (hali yopilmaganlari). Hech narsa bo'lmasa {"empty": True} qaytaradi."""
    shift = shifts.shift_of_courier(courier_id)
    label = "☀️ Kunduzgi smena" if shift == "DAY" else "🌙 Tungi smena"
    with DB() as db:
        rows = db.all("SELECT * FROM orders WHERE status='DELIVERED' AND z_closed=0 AND"
                      " (courier_id=? OR (delivery_type='pickup' AND courier_id IS NULL AND shift=?))",
                      (courier_id, shift))
        if not rows:
            return {"empty": True, "label": label}
        total = sum(int(r["total_amount"]) for r in rows)
        pickup = [r for r in rows if r["delivery_type"] == "pickup"]
        pickup_total = sum(int(r["total_amount"]) for r in pickup)
        items = {}
        for r in rows:
            for it in json.loads(r["items_json"] or "[]"):
                items[it["name"]] = items.get(it["name"], 0) + int(it["qty"])
        marks = ",".join("?" * len(rows))
        changed = db.run(f"UPDATE orders SET z_closed=1 WHERE z_closed=0 AND id IN ({marks})", tuple(r["id"] for r in rows))
        if changed != len(rows):
            raise ApiError("Z-Achot bir vaqtda ikki marta bosildi. Qayta urinib ko'ring.")
        summary = "\n".join(f"• {k}: {v} ta" for k, v in items.items())
        closed_at = stamp(now())
        db.run("INSERT INTO z_reports (shift, courier_id, courier_name, order_count, total_cash, items_summary, closed_at)"
               " VALUES (?,?,?,?,?,?,?)", (shift, courier_id, label, len(rows), total, summary, closed_at))
    return {"empty": False, "label": label, "count": len(rows), "total": total,
            "courier_total": total - pickup_total, "pickup_total": pickup_total, "pickup_count": len(pickup),
            "summary": summary, "closed_at": closed_at}


def z_text(rep, html=True):
    """Z-Achot matni. html=True Telegram uchun, False oddiy matn (Mini App oynasi uchun)."""
    from html import escape
    b = (lambda s: f"<b>{s}</b>") if html else (lambda s: str(s))
    if rep["empty"]:
        return f"ℹ️ {b(rep['label'])} bo'yicha yopilmagan topshirilgan buyurtmalar topilmadi."
    summary = escape(rep["summary"]) if html else rep["summary"]
    pickup = ""
    if rep.get("pickup_count"):
        pickup = (f"🏃 Olib ketish, do'kon kassasida ({rep['pickup_count']} ta): {b(format_sum(rep['pickup_total']))}\n"
                  f"💰 Smena jami: {b(format_sum(rep['total']))}\n")
    return (f"🧾 {b('Z-ACHOT (' + rep['label'] + ')')}\n"
            f"🕒 Yopildi: {rep['closed_at']}\n"
            f"📦 Topshirilgan buyurtmalar: {b(str(rep['count']) + ' ta')}\n"
            f"💵 TOPSHIRILADIGAN NAQD PUL (kuryer): {b(format_sum(rep.get('courier_total', rep['total'])))}\n"
            f"{pickup}\n"
            f"{b('Sotilgan mahsulotlar:')}\n{summary}")


def list_z_reports(limit=50):
    with DB() as db:
        return db.all("SELECT * FROM z_reports ORDER BY id DESC LIMIT ?", (limit,))


def admin_stats():
    """Admin paneli yuqoridagi raqamlar: kuryerlardagi yopilmagan naqd pul, ochiq va kechikkan buyurtmalar."""
    ref_limit = stamp(now() - timedelta(hours=1))
    with DB() as db:
        cash = {r["courier_id"]: int(r["s"]) for r in db.all(
            "SELECT courier_id, COALESCE(SUM(total_amount),0) AS s FROM orders"
            " WHERE status='DELIVERED' AND z_closed=0 AND courier_id IS NOT NULL GROUP BY courier_id")}
        open_n = db.one("SELECT COUNT(*) AS c FROM orders WHERE status IN ('NEW','COLLECTING','ON_WAY')")["c"]
        late = db.one(
            "SELECT COUNT(*) AS c FROM orders WHERE status IN ('NEW','COLLECTING','ON_WAY')"
            " AND COALESCE(release_at, created_at) <= ?", (ref_limit,))["c"]
    return {"cash_day": cash.get(config.DAY_COURIER_ID, 0), "cash_night": cash.get(config.NIGHT_COURIER_ID, 0),
            "open": open_n, "late": late}


def day_report():
    """Bugungi hisobot (botdagi "Smenalar hisoboti" tugmasi uchun)."""
    today = now().strftime("%Y-%m-%d")
    with DB() as db:
        rows = db.all("SELECT shift, status, total_amount FROM orders WHERE created_at LIKE ? AND status != 'CANCELLED'",
                      (today + "%",))
    out = {"date": today, "count": len(rows), "total": sum(r["total_amount"] for r in rows),
           "day": sum(r["total_amount"] for r in rows if r["shift"] == "DAY"),
           "night": sum(r["total_amount"] for r in rows if r["shift"] == "NIGHT"),
           "delivered": sum(r["total_amount"] for r in rows if r["status"] == "DELIVERED")}
    return out


def build_excel() -> bytes:
    with DB() as db:
        orders = db.all("SELECT * FROM orders ORDER BY id DESC")
        zs = db.all("SELECT * FROM z_reports ORDER BY id DESC")
        users = db.all("SELECT * FROM users ORDER BY created_at DESC")
    wb = Workbook()
    fill, font = PatternFill(start_color="2B1A12", end_color="2B1A12", fill_type="solid"), Font(color="FFFFFF", bold=True)

    def sheet(ws, head, rows):
        ws.append(head)
        for c in ws[1]:
            c.fill, c.font = fill, font
        for r in rows:
            ws.append(r)
            # Mijoz ismi yoki manzili "=" bilan boshlansa, Excel uni formula deb bajarib yubormasin
            for c in ws[ws.max_row]:
                if isinstance(c.value, str) and c.value.startswith("="):
                    c.data_type = "s"
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(48, max(10, max(len(str(c.value or "")) for c in col) + 2))

    s1 = wb.active
    s1.title = "Buyurtmalar"
    sheet(s1, ["ID", "Sana/Vaqt", "Mijoz", "Telefon", "Turi", "Manzil", "Mahsulotlar", "Summa", "Holat", "Smena"],
          [[o["id"], o["created_at"], o["client_name"], o["phone"], "Dostavka" if o["delivery_type"] == "delivery" else "Olib ketish",
            o["address"], (o["items_text"] or "").replace("\n", "; "), o["total_amount"], o["status"],
            "Kunduzgi" if o["shift"] == "DAY" else "Tungi"] for o in orders])
    sheet(wb.create_sheet("Smena Z-Achotlari"), ["Z-ID", "Smena", "Buyurtmalar soni", "Jami naqd pul", "Mahsulotlar", "Yopilgan vaqt"],
          [[z["id"], z["courier_name"], z["order_count"], z["total_cash"], (z["items_summary"] or "").replace("\n", "; "), z["closed_at"]] for z in zs])
    sheet(wb.create_sheet("Mijozlar Bazasi"), ["User ID", "Ism", "Username", "Telefon", "Oxirgi manzil", "Ro'yxatdan o'tgan"],
          [[u["user_id"], u["full_name"], u["username"], u["phone"], u["last_address"], u["created_at"]] for u in users])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
