"""Faqat sinov uchun: haqiqiy servis qatlamini oddiy HTTP orqali beradi (aiohttp va Telegram kerak emas).
Ishga tushirish: SQLITE_PATH=/tmp/dev.db python tests/devserver.py 8099
Kirish: X-Tg-Init-Data: mock:<telegram_id>. FAKE_NOW="2026-12-20 17:00" vaqtni qotiradi."""
import json
import os
import re
import sys
from datetime import datetime
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bakery import config, db, reports, shifts  # noqa: E402
from bakery import services as sv  # noqa: E402

if os.environ.get("FAKE_NOW"):
    fixed = datetime.strptime(os.environ["FAKE_NOW"], "%Y-%m-%d %H:%M").replace(tzinfo=config.TZ_UZ)
    sv.now = lambda: fixed
    reports.now = lambda: fixed

PAGES = {"/app": "index.html", "/app/kuryer": "kuryer/index.html", "/app/admin": "admin/index.html"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def actor(self):
        h = self.headers.get("X-Tg-Init-Data", "")
        if not h.startswith("mock:"):
            raise sv.ApiError("Ilovani Telegram bot orqali qayta oching", 401)
        uid = int(h[5:])
        return sv.Actor(uid, uid in config.ADMIN_IDS, uid in config.COURIER_IDS)

    def staff(self, admin_only=False):
        a = self.actor()
        if admin_only and not a.is_admin:
            raise sv.ApiError("Faqat admin uchun", 403)
        if not (a.is_admin or a.is_courier):
            raise sv.ApiError("Faqat kuryer yoki admin uchun", 403)
        return a

    def reply(self, status, ctype, data):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            if self.command == "GET" and path in PAGES:
                return self.reply(200, "text/html; charset=utf-8", (ROOT / "webapp" / PAGES[path]).read_bytes())
            if self.command == "GET" and path == "/telegram-web-app.js":
                return self.reply(200, "application/javascript", b"")
            out = self.api(self.command, path, raw)
            self.reply(200, "application/json", json.dumps({"ok": True, **out}).encode())
        except sv.ApiError as e:
            self.reply(e.status, "application/json", json.dumps({"ok": False, "error": e.message}).encode())

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def json(self, raw):
        return json.loads(raw or b"{}")

    def api(self, m, p, raw):
        if (m, p) == ("GET", "/api/info"):
            shift, rel = shifts.route_delivery(sv.now())
            return {"min_delivery": config.MIN_DELIVERY_ITEMS, "delivery_now": rel is None,
                    "delivery_from": rel.strftime("%H:%M") if rel else None, "shift": shift}
        if (m, p) == ("GET", "/api/products"):
            return {"products": sv.list_products("")}
        if (m, p) == ("GET", "/api/me"):
            a = self.actor()
            return {"profile": sv.get_profile(a.uid), "role": "admin" if a.is_admin else "courier" if a.is_courier else "client"}
        if (m, p) == ("POST", "/api/me"):
            sv.update_profile(self.actor().uid, self.json(raw))
            return {}
        if (m, p) == ("GET", "/api/my/orders"):
            return {"orders": sv.orders_of_user(self.actor().uid)}
        if (m, p) == ("POST", "/api/orders"):
            a, d = self.actor(), self.json(raw)
            phone = a.is_admin and d.get("source") == "phone"
            return {"order": sv.create_order(0 if phone else a.uid, d, phone)}
        mm = re.fullmatch(r"/api/orders/(\d+)", p)
        if m == "PUT" and mm:
            return {"order": sv.edit_order(self.actor(), int(mm.group(1)), self.json(raw))}
        if (m, p) == ("POST", "/api/orders/status"):
            d = self.json(raw)
            o, _ = sv.set_status(self.actor(), int(d["order_id"]), d.get("status"))
            return {"order": o}
        if (m, p) == ("POST", "/api/orders/transfer"):
            o, t = sv.transfer_order(self.staff(), int(self.json(raw)["order_id"]))
            return {"target_name": shifts.shift_label(shifts.shift_of_courier(t))}
        if (m, p) == ("GET", "/api/courier/orders"):
            a = self.staff()
            return {"orders": sv.orders_for_courier(None if a.is_admin else a.uid)}
        if (m, p) == ("POST", "/api/courier/batch"):
            a, d = self.staff(), self.json(raw)
            return {"count": len(sv.batch_update(None if a.is_admin else a.uid, d.get("action")))}
        if (m, p) == ("POST", "/api/courier/z-close"):
            a, d = self.staff(), self.json(raw)
            cid = a.uid
            if a.is_admin:
                cid = shifts.courier_for(d.get("shift") if d.get("shift") in ("DAY", "NIGHT") else shifts.current_shift(sv.now()))
            rep = reports.close_z(cid)
            return {"empty": rep["empty"], "report": reports.z_text(rep, html=False)}
        if (m, p) == ("GET", "/api/admin/orders"):
            self.staff(True)
            return {"orders": sv.orders_for_admin(), "stats": reports.admin_stats()}
        if (m, p) == ("GET", "/api/admin/users"):
            self.staff(True)
            return {"users": sv.list_users()}
        if (m, p) == ("GET", "/api/admin/z-reports"):
            self.staff(True)
            return {"z_reports": reports.list_z_reports()}
        if (m, p) == ("POST", "/api/admin/export"):
            self.staff(True)
            return {"bytes": len(reports.build_excel())}
        if (m, p) == ("POST", "/api/products"):
            self.staff(True)
            msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            fields = {x.get_param("name", header="content-disposition"): x.get_content() for x in msg.iter_parts()
                      if x.get_param("name", header="content-disposition") != "image"}
            return {"id": sv.save_product(fields)}
        mm = re.fullmatch(r"/api/products/(\d+)", p)
        if m == "DELETE" and mm:
            self.staff(True)
            sv.delete_product(int(mm.group(1)))
            return {}
        raise sv.ApiError("Topilmadi", 404)


if __name__ == "__main__":
    db.init_db()
    with db.DB() as d:
        if not d.one("SELECT id FROM products LIMIT 1"):
            for name, cat, desc, price in (("Hot-dog non (katta)", "hotdog", "10 dona", 15000), ("Hot-dog mini", "hotdog", "20 dona", 22000),
                                           ("Gamburger non", "burger", "8 dona", 25000), ("Gamburger sezam", "burger", "8 dona", 28000),
                                           ("Baton non", "bread", "1 dona", 6000), ("Qolipli non", "bread", "1 dona", 9000)):
                d.run("INSERT INTO products (name, category, description, price, image_url) VALUES (?,?,?,?,'')", (name, cat, desc, price))
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1] if len(sys.argv) > 1 else 8099)), Handler).serve_forever()
