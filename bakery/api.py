"""REST API (aiohttp). Har bir so'rovda Telegram initData tekshiriladi:
kim ekanligi (mijoz, kuryer yoki admin) faqat shundan olinadi."""
import asyncio
import io
import logging
import time
from pathlib import Path

from aiohttp import web
from aiogram.types import BufferedInputFile

from . import botapp, config, reports, shifts
from . import services as sv
from .security import verify_init_data

run = asyncio.to_thread
WEB = Path(__file__).resolve().parent.parent / "webapp"
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Tg-Init-Data"}
_tasks = set()
_img_cache = {}  # {kalit: (bytes, content_type)}
_file_paths = {}  # {file_id: (path, vaqt)}


def bg(coro):
    """Javobni kutdirmasdan Telegram xabarini yuborish."""
    def done(t):
        _tasks.discard(t)
        if not t.cancelled() and t.exception():
            logging.error("Fon vazifasi xatosi", exc_info=t.exception())
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(done)


@web.middleware
async def errors(request, handler):
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=CORS)
    try:
        resp = await handler(request)
    except sv.ApiError as e:
        resp = web.json_response({"ok": False, "error": e.message}, status=e.status)
    except web.HTTPException as e:
        resp = e
    except Exception:
        logging.exception("API xatosi: %s %s", request.method, request.path)
        resp = web.json_response({"ok": False, "error": "Server xatosi. Birozdan keyin qayta urinib ko'ring."}, status=500)
    resp.headers.update(CORS)
    return resp


# ---------------- kirish huquqi ----------------
def actor(request) -> sv.Actor:
    u = verify_init_data(request.headers.get("X-Tg-Init-Data", ""), config.BOT_TOKEN, config.INITDATA_MAX_AGE)
    if not u:
        raise sv.ApiError("Ilovani Telegram bot orqali qayta oching", 401)
    uid = int(u["id"])
    return sv.Actor(uid, uid in config.ADMIN_IDS, uid in config.COURIER_IDS)


def need_admin(request) -> sv.Actor:
    a = actor(request)
    if not a.is_admin:
        raise sv.ApiError("Faqat admin uchun", 403)
    return a


def need_staff(request) -> sv.Actor:
    a = actor(request)
    if not (a.is_admin or a.is_courier):
        raise sv.ApiError("Faqat kuryer yoki admin uchun", 403)
    return a


async def body(request) -> dict:
    try:
        d = await request.json()
    except Exception:
        raise sv.ApiError("So'rov noto'g'ri")
    if not isinstance(d, dict):
        raise sv.ApiError("So'rov noto'g'ri")
    return d


def base_url(request) -> str:
    return config.PUBLIC_URL or f"{request.headers.get('X-Forwarded-Proto', request.scheme)}://{request.host}"


def ok(**kw):
    return web.json_response({"ok": True, **kw})


# ---------------- ochiq ----------------
async def health(request):
    return web.Response(text="Anvar Bakery OK")


async def info(request):
    shift, release = shifts.route_delivery(sv.now())
    return ok(min_delivery=config.MIN_DELIVERY_ITEMS, delivery_now=release is None,
              delivery_from=release.strftime("%H:%M") if release else None, shift=shift)


async def products(request):
    return ok(products=await run(sv.list_products, base_url(request)))


async def product_image(request):
    ref = await run(sv.product_image_ref, int(request.match_info["id"]))
    if not ref:
        raise web.HTTPNotFound()
    file_id, path = ref.get("tg_file_id"), ref.get("tg_file_path")
    if not file_id and not path:
        if ref.get("image_url"):
            raise web.HTTPFound(ref["image_url"])
        raise web.HTTPNotFound()
    key = file_id or path
    if key not in _img_cache:
        try:
            if file_id:
                hit = _file_paths.get(file_id)
                if not hit or time.time() - hit[1] > 1800:
                    hit = ((await botapp.bot.get_file(file_id)).file_path, time.time())
                    _file_paths[file_id] = hit
                path = hit[0]
            buf = io.BytesIO()
            await botapp.bot.download_file(path, destination=buf)
        except Exception as e:
            logging.warning("Rasm olinmadi: %s", e)
            raise web.HTTPNotFound()
        ctype = "image/png" if path.endswith(".png") else "image/webp" if path.endswith(".webp") else "image/jpeg"
        if len(_img_cache) >= 40:
            _img_cache.pop(next(iter(_img_cache)))
        _img_cache[key] = (buf.getvalue(), ctype)
    data, ctype = _img_cache[key]
    return web.Response(body=data, content_type=ctype, headers={"Cache-Control": "public, max-age=86400"})


# ---------------- mijoz ----------------
async def me_get(request):
    a = actor(request)
    role = "admin" if a.is_admin else "courier" if a.is_courier else "client"
    return ok(profile=await run(sv.get_profile, a.uid), role=role)


async def me_post(request):
    a = actor(request)
    await run(sv.update_profile, a.uid, await body(request))
    return ok()


async def my_orders(request):
    return ok(orders=await run(sv.orders_of_user, actor(request).uid))


async def create_order(request):
    a = actor(request)
    d = await body(request)
    phone_order = a.is_admin and d.get("source") == "phone"
    o = await run(sv.create_order, 0 if phone_order else a.uid, d, phone_order)
    bg(botapp.notify_new_order(o))
    return ok(order=o)


async def edit_order(request):
    a = actor(request)
    o = await run(sv.edit_order, a, int(request.match_info["id"]), await body(request))
    return ok(order=o)


async def set_status(request):
    a = actor(request)
    d = await body(request)
    try:
        oid = int(d.get("order_id"))
    except (TypeError, ValueError):
        raise sv.ApiError("Buyurtma raqami noto'g'ri")
    o, old = await run(sv.set_status, a, oid, d.get("status"))
    bg(botapp.after_status_change(o, old, o["status"], a.uid))
    return ok(order=o)


async def transfer(request):
    a = need_staff(request)
    d = await body(request)
    try:
        oid = int(d.get("order_id"))
    except (TypeError, ValueError):
        raise sv.ApiError("Buyurtma raqami noto'g'ri")
    o, target = await run(sv.transfer_order, a, oid)
    bg(botapp.notify_transfer(o, target))
    return ok(target_name=shifts.shift_label(shifts.shift_of_courier(target)))


# ---------------- kuryer ----------------
async def courier_orders(request):
    a = need_staff(request)
    return ok(orders=await run(sv.orders_for_courier, None if a.is_admin else a.uid))


async def courier_batch(request):
    a = need_staff(request)
    d = await body(request)
    rows = await run(sv.batch_update, None if a.is_admin else a.uid, d.get("action"))
    new = "COLLECTING" if d.get("action") == "COLLECT" else "ON_WAY"
    for o in rows:
        bg(botapp.notify_client_status(o["user_id"], o["id"], new))
    return ok(count=len(rows))


async def courier_z_close(request):
    a = need_staff(request)
    d = await body(request)
    cid = a.uid
    if a.is_admin:
        shift = d.get("shift") if d.get("shift") in ("DAY", "NIGHT") else shifts.current_shift(sv.now())
        cid = shifts.courier_for(shift)
    rep = await run(reports.close_z, cid)
    if not rep["empty"]:
        bg(botapp.send_z_report(rep))
    return ok(empty=rep["empty"], report=reports.z_text(rep, html=False))


# ---------------- admin ----------------
async def admin_orders(request):
    need_admin(request)
    orders, stats = await asyncio.gather(run(sv.orders_for_admin), run(reports.admin_stats))
    return ok(orders=orders, stats=stats)


async def admin_users(request):
    need_admin(request)
    return ok(users=await run(sv.list_users))


async def admin_z(request):
    need_admin(request)
    return ok(z_reports=await run(reports.list_z_reports))


async def admin_export(request):
    a = need_admin(request)
    await botapp.send_excel(a.uid)
    return ok()


async def save_product(request):
    need_admin(request)
    reader = await request.multipart()
    fields, image = {}, None
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "image":
            data = await part.read()
            if data:
                image = (data, part.filename or "product.jpg")
        else:
            fields[part.name] = await part.text()
    file_id = None
    if image:
        try:
            sent = await botapp.bot.send_photo(config.ADMIN_IDS[0], BufferedInputFile(image[0], filename=image[1]),
                                               caption=f"🖼 Mahsulot rasmi: {fields.get('name', '')}")
            file_id = sent.photo[-1].file_id
        except Exception as e:
            logging.error("Rasm yuklash xatosi: %s", e)
            raise sv.ApiError("Rasmni yuklab bo'lmadi. Boshqa rasm tanlang yoki havola kiriting.")
    pid = await run(sv.save_product, fields, file_id)
    return ok(id=pid)


async def delete_product(request):
    need_admin(request)
    await run(sv.delete_product, int(request.match_info["id"]))
    return ok()


# ---------------- sahifalar ----------------
def page(rel):
    async def handler(request):
        return web.FileResponse(WEB / rel, headers={"Cache-Control": "no-cache"})
    return handler


def make_app() -> web.Application:
    app = web.Application(middlewares=[errors], client_max_size=10 * 1024 * 1024)
    r = app.router
    r.add_get("/", health)
    r.add_get("/health", health)
    for path, rel in (("/app", "index.html"), ("/app/kuryer", "kuryer/index.html"), ("/app/admin", "admin/index.html")):
        r.add_get(path, page(rel))
        r.add_get(path + "/", page(rel))

    r.add_get("/api/info", info)
    r.add_get("/api/products", products)
    r.add_get(r"/api/products/{id:\d+}/image", product_image)
    r.add_post("/api/products", save_product)
    r.add_delete(r"/api/products/{id:\d+}", delete_product)

    r.add_get("/api/me", me_get)
    r.add_post("/api/me", me_post)
    r.add_get("/api/my/orders", my_orders)
    r.add_post("/api/orders", create_order)
    r.add_put(r"/api/orders/{id:\d+}", edit_order)
    r.add_post("/api/orders/status", set_status)
    r.add_post("/api/orders/transfer", transfer)

    r.add_get("/api/courier/orders", courier_orders)
    r.add_post("/api/courier/batch", courier_batch)
    r.add_post("/api/courier/z-close", courier_z_close)

    r.add_get("/api/admin/orders", admin_orders)
    r.add_get("/api/admin/users", admin_users)
    r.add_get("/api/admin/z-reports", admin_z)
    r.add_post("/api/admin/export", admin_export)
    return app
