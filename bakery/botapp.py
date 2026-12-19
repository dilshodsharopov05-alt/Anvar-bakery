"""Telegram bot: tugmalar va xabarnomalar."""
import asyncio
import html
import logging

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from . import config, reports
from . import services as sv
from .config import ADMIN_IDS, COURIER_IDS

dp = Dispatcher()
bot: Bot = None  # main.py da init_bot() chaqiriladi
run = asyncio.to_thread
_tasks = set()


def spawn(coro):
    """Fon vazifasi: havolasini saqlab qo'yamiz, aks holda Python uni yarim yo'lda o'chirib yuborishi mumkin."""
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)

STATUS_UZ = {"NEW": "🆕 Qabul kutilmoqda", "COLLECTING": "📦 Yig'ilmoqda", "ON_WAY": "🚚 Yo'lda",
             "DELIVERED": "✅ Topshirildi", "CANCELLED": "❌ Bekor qilindi"}


def init_bot(token: str) -> Bot:
    global bot
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    return bot


def actor_of(uid: int) -> sv.Actor:
    return sv.Actor(uid, uid in ADMIN_IDS, uid in COURIER_IDS)


async def safe_send(chat_id, text, **kw) -> bool:
    if not chat_id or chat_id < 0:
        return False
    try:
        await bot.send_message(chat_id, text, **kw)
        return True
    except Exception as e:
        logging.warning("Xabar yuborilmadi (%s): %s", chat_id, e)
        return False


async def tell_admins(text, **kw):
    for a in ADMIN_IDS:
        await safe_send(a, text, **kw)


def webapp_kb(text, url):
    kb = InlineKeyboardBuilder()
    kb.button(text=text, web_app=types.WebAppInfo(url=url))
    return kb.as_markup()


# Pastki (reply) klaviaturadan ochilgan Mini App'ga Telegram initData bermaydi, shuning uchun
# panelni faqat xabar ostidagi (inline) tugma yoki menyu tugmasi orqali ochamiz.
PANEL_BUTTONS = {"👑 Admin Panel", "🚚 Kuryer Paneli", "🥖 Buyurtma berish"}


def panel_of(uid: int):
    if uid in ADMIN_IDS:
        return "👑 Admin Panel", config.ADMIN_URL
    if uid in COURIER_IDS:
        return "🚚 Kuryer Paneli", config.COURIER_URL
    return "🥖 Buyurtma berish", config.CLIENT_URL


def panel_kb(uid: int):
    return webapp_kb(*panel_of(uid))


def main_keyboard(uid: int):
    kb = ReplyKeyboardBuilder()
    kb.button(text=panel_of(uid)[0])
    if uid in ADMIN_IDS:
        kb.button(text="📊 Smenalar hisoboti")
        kb.button(text="📥 Excel hisobot")
        kb.adjust(1, 2)
    elif uid in COURIER_IDS:
        kb.button(text="📋 Yangi buyurtmalarni yig'ish")
        kb.button(text="🏁 Smenani yakunlash (Z-Achot)")
        kb.adjust(1)
    else:
        kb.button(text="📦 Mening buyurtmalarim")
        kb.button(text="👤 Mening profilim")
        kb.adjust(1, 2)
    return kb.as_markup(resize_keyboard=True)


def order_text(o, title):
    e = html.escape
    kind = "🚚 Bepul yetkazib berish" if o["delivery_type"] == "delivery" else "🏃 Labzakdan olib ketish"
    shift = "☀️ Kunduzgi smena" if o["shift"] == "DAY" else "🌙 Tungi smena"
    return (f"{title} <b>№{o['id']}</b>\n━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 {e(o['client_name'] or '')}\n📞 <code>{e(o['phone'] or '')}</code>\n"
            f"📦 {kind}\n📍 {e(o['address'] or '')}\n🕒 {shift}\n━━━━━━━━━━━━━━━━━━━━\n"
            f"{e(o['items_text'] or '')}\n━━━━━━━━━━━━━━━━━━━━\n"
            f"💵 Naqd to'lov: <b>{sv.format_sum(o['total_amount'])}</b>")


# ---------------- xabarnomalar ----------------
async def dispatch_to_courier(o):
    """Buyurtmani kuryerga yuboradi (keyingi smenaga qoldirilgan bo'lsa, vaqti kelganda)."""
    if o["delivery_type"] != "delivery" or not o["courier_id"] or o.get("held"):
        return
    if not await run(sv.claim_courier_notice, o["id"]):
        return
    ok = await safe_send(o["courier_id"], order_text(o, "🆕 YANGI BUYURTMA"),
                         reply_markup=webapp_kb("🚚 Kuryer Paneli", config.COURIER_URL))
    if not ok:
        await tell_admins(f"⚠️ №{o['id']} buyurtma xabari kuryerga bormadi. Kuryer botga /start bosganmi?")


async def notify_new_order(o):
    note = ""
    if o.get("held"):
        note = f"\n\n⏳ Kuryer olish vaqti o'tgan. Buyurtma <b>{o['release_at']}</b> da keyingi smena kuryeriga beriladi."
    kb = InlineKeyboardBuilder()
    kb.button(text="👑 Admin Panel", web_app=types.WebAppInfo(url=config.ADMIN_URL))
    if o["delivery_type"] == "pickup":
        kb.button(text="✅ Olib ketildi", callback_data=f"picked:{o['id']}")
    kb.button(text="❌ Bekor qilish", callback_data=f"cancel_order:{o['id']}")
    kb.adjust(1)
    await tell_admins(order_text(o, "🆕 YANGI BUYURTMA") + note, reply_markup=kb.as_markup())
    await dispatch_to_courier(o)


async def notify_client_status(user_id, order_id, status):
    text = {"COLLECTING": f"📦 Buyurtmangiz <b>№{order_id}</b> Labzakda yig'ilmoqda!",
            "ON_WAY": f"🚚 Kuryer buyurtmangiz <b>№{order_id}</b> bilan yo'lga chiqdi. Tayyor turing!",
            "DELIVERED": f"✅ Buyurtmangiz <b>№{order_id}</b> topshirildi! Xaridingiz uchun rahmat!",
            "CANCELLED": f"❌ Buyurtmangiz <b>№{order_id}</b> bekor qilindi."}.get(status)
    if text and user_id and user_id > 0:
        await safe_send(user_id, text)


async def after_status_change(o, old, new, by_uid):
    """Holat o'zgargandan keyin mijozga (va kerak bo'lsa admin/kuryerga) xabar."""
    if new == old:
        return
    if by_uid != o["user_id"]:
        await notify_client_status(o["user_id"], o["id"], new)
    if new != "CANCELLED":
        return
    by_client = by_uid == o["user_id"] and by_uid not in ADMIN_IDS
    text = (f"❌ Mijoz <b>№{o['id']}</b> buyurtmani bekor qildi." if by_client
            else f"❌ <b>№{o['id']}</b> buyurtma admin tomonidan bekor qilindi. Uni yetkazmang.")
    if by_client:
        await tell_admins(text)
    # Kuryer buyurtmani olgan bo'lsagina unga aytamiz (keyingi smenaga qoldirilganini u hali ko'rmagan)
    if o.get("courier_notified") and o.get("courier_id") and o.get("courier_id") != by_uid:
        await safe_send(o["courier_id"], text)


async def notify_transfer(o, target):
    await safe_send(target, order_text(o, "🔄 SIZGA BUYURTMA UZATILDI"),
                    reply_markup=webapp_kb("🚚 Kuryer Paneli", config.COURIER_URL))


async def send_z_report(rep):
    await tell_admins(reports.z_text(rep))


async def release_loop():
    """Keyingi smenaga qoldirilgan buyurtmalarni vaqti kelganda kuryerga yuboradi."""
    while True:
        try:
            for o in await run(sv.due_courier_notices):
                await dispatch_to_courier(o)
        except Exception:
            logging.exception("release_loop xatosi")
        await asyncio.sleep(30)


async def setup_bot():
    try:
        if config.CLIENT_URL.startswith("https://"):
            await bot.set_chat_menu_button(menu_button=types.MenuButtonWebApp(
                text="Buyurtma", web_app=types.WebAppInfo(url=config.CLIENT_URL)))
    except Exception as e:
        logging.warning("Menyu tugmasi o'rnatilmadi: %s", e)


# ---------------- bot buyruqlari ----------------
@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    name = sv.clean_name(m.from_user.first_name) or "Mijoz"
    await run(sv.upsert_user, uid, name, m.from_user.username or "")
    n = html.escape(name)
    if uid in ADMIN_IDS:
        text = (f"Assalomu alaykum, <b>{n}</b>! 👑\n<b>Anvar Bakery (Labzak) — Admin</b>\n"
                f"☀️ Kunduzgi kuryer: {config.DAY_SHIFT_START:02d}:00 — {config.NIGHT_SHIFT_START:02d}:00\n"
                f"🌙 Tungi kuryer: {config.NIGHT_SHIFT_START:02d}:00 — {config.DAY_SHIFT_START:02d}:00")
    elif uid in COURIER_IDS:
        which = "☀️ Kunduzgi smena" if uid == config.DAY_COURIER_ID else "🌙 Tungi smena"
        text = (f"Assalomu alaykum, <b>{n}</b>! 🚚\n<b>Kuryer bo'limi ({which})</b>\n"
                "Buyurtmalarni yig'ish, sherigingizga uzatish va smena oxirida Z-Achot yopish uchun paneldan foydalaning.")
    else:
        text = (f"Assalomu alaykum, <b>{n}</b>! 🥖\n<b>Anvar Bakery (Labzak)</b> — yangi va issiq nonlar.\n"
                f"🚚 Yetkazib berish: <b>bepul</b> (kamida {config.MIN_DELIVERY_ITEMS} ta)\n💵 To'lov: <b>faqat naqd pul</b>")
    await m.answer(text, reply_markup=main_keyboard(uid))
    await m.answer("Panelni ochish uchun tugmani bosing 👇", reply_markup=panel_kb(uid))


@dp.message(F.text.in_(PANEL_BUTTONS))
async def open_panel(m: types.Message):
    await m.answer("Panelni ochish uchun tugmani bosing 👇", reply_markup=panel_kb(m.from_user.id))


@dp.message(F.text == "📦 Mening buyurtmalarim")
async def my_orders(m: types.Message):
    rows = (await run(sv.orders_of_user, m.from_user.id))[:5]
    if not rows:
        await m.answer("Sizda hali buyurtmalar yo'q.")
        return
    for o in rows:
        kb = InlineKeyboardBuilder()
        if o["status"] == "NEW":
            kb.button(text="❌ Bekor qilish", callback_data=f"cancel_order:{o['id']}")
        kb.button(text="✏️ Ilovada ochish", web_app=types.WebAppInfo(url=config.CLIENT_URL))
        kb.adjust(1)
        await m.answer(f"🧾 <b>Buyurtma №{o['id']}</b> — {STATUS_UZ.get(o['status'], o['status'])}\n🕒 {o['created_at']}\n"
                       f"{html.escape(o['items_text'] or '')}\n💵 Naqd: <b>{sv.format_sum(o['total_amount'])}</b>",
                       reply_markup=kb.as_markup())


@dp.message(F.text == "👤 Mening profilim")
async def my_profile(m: types.Message):
    p = await run(sv.get_profile, m.from_user.id)
    e = html.escape
    await m.answer(f"👤 <b>Mijoz profili</b>\n━━━━━━━━━━━━━━━━━━━━\n📞 Telefon: <code>{e(p.get('phone') or 'kiritilmagan')}</code>\n"
                   f"📍 Oxirgi manzil: {e(p.get('last_address') or 'kiritilmagan')}\n📦 Buyurtmalar: <b>{p['order_count']} ta</b>\n"
                   f"💵 Jami xarid: <b>{sv.format_sum(p['total_spent'])}</b>",
                   reply_markup=webapp_kb("✏️ Profilni tahrirlash", config.CLIENT_URL))


@dp.message(F.text == "📋 Yangi buyurtmalarni yig'ish")
async def courier_collect(m: types.Message):
    uid = m.from_user.id
    if uid not in COURIER_IDS and uid not in ADMIN_IDS:
        return
    rows = await run(sv.batch_update, None if uid in ADMIN_IDS else uid, "COLLECT")
    if not rows:
        await m.answer("Hozircha yig'ish uchun yangi buyurtmalar yo'q.")
        return
    totals = {}
    for o in rows:
        for it in o["items"]:
            totals[it["name"]] = totals.get(it["name"], 0) + int(it["qty"])
        spawn(notify_client_status(o["user_id"], o["id"], "COLLECTING"))
    summary = "\n".join(f"• <b>{html.escape(k)}</b>: {v} ta" for k, v in totals.items())
    await m.answer(f"📦 <b>{len(rows)} ta buyurtma yig'ishga olindi!</b>\n\n<b>Jami kerakli mahsulotlar:</b>\n{summary}",
                   reply_markup=webapp_kb("🚚 Kuryer Paneli", config.COURIER_URL))


@dp.message(F.text == "🏁 Smenani yakunlash (Z-Achot)")
async def courier_z(m: types.Message):
    if m.from_user.id not in COURIER_IDS:
        return
    rep = await run(reports.close_z, m.from_user.id)
    await m.answer(reports.z_text(rep))
    if not rep["empty"]:
        await send_z_report(rep)


@dp.message(F.text == "📊 Smenalar hisoboti")
async def day_report(m: types.Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    r = await run(reports.day_report)
    await m.answer(f"📊 <b>BUGUNGI HISOBOT ({r['date']})</b>\n━━━━━━━━━━━━━━━━━━━━\n"
                   f"☀️ Kunduzgi smena: <b>{sv.format_sum(r['day'])}</b>\n🌙 Tungi smena: <b>{sv.format_sum(r['night'])}</b>\n"
                   f"📦 Buyurtmalar: <b>{r['count']} ta</b>\n💰 Jami savdo: <b>{sv.format_sum(r['total'])}</b>\n"
                   f"✅ Shundan topshirilgan: <b>{sv.format_sum(r['delivered'])}</b>")


async def send_excel(chat_id):
    data = await run(reports.build_excel)
    name = f"Anvar_Bakery_Hisobot_{sv.now().strftime('%Y-%m-%d')}.xlsx"
    await bot.send_document(chat_id, BufferedInputFile(data, filename=name),
                            caption="📊 <b>Anvar Bakery — buyurtmalar, Z-Achot va mijozlar bazasi</b>")


@dp.message(Command("excel"))
@dp.message(F.text == "📥 Excel hisobot")
async def excel(m: types.Message):
    if m.from_user.id in ADMIN_IDS:
        await send_excel(m.chat.id)


@dp.callback_query(F.data.startswith("cancel_order:"))
async def cancel_cb(cb: types.CallbackQuery):
    oid = int(cb.data.split(":")[1])
    try:
        o, old = await run(sv.set_status, actor_of(cb.from_user.id), oid, "CANCELLED")
    except sv.ApiError as e:
        await cb.answer(e.message, show_alert=True)
        return
    await cb.answer("Bekor qilindi")
    try:
        await cb.message.edit_text(f"❌ Buyurtma <b>№{oid}</b> bekor qilindi.")
    except Exception as e:  # eski yoki o'chirilgan xabar: bekor qilish baribir amalga oshdi
        logging.info("Xabarni tahrirlab bo'lmadi: %s", e)
    await after_status_change(o, old, "CANCELLED", cb.from_user.id)


@dp.callback_query(F.data.startswith("picked:"))
async def picked_cb(cb: types.CallbackQuery):
    """Admin: mijoz olib ketish buyurtmasini do'kondan olib ketdi."""
    if cb.from_user.id not in ADMIN_IDS:
        await cb.answer("Faqat admin uchun", show_alert=True)
        return
    oid = int(cb.data.split(":")[1])
    o = await run(sv.get_order, oid)
    if not o or o["delivery_type"] != "pickup":
        await cb.answer("Buyurtma topilmadi", show_alert=True)
        return
    try:
        o, old = await run(sv.set_status, actor_of(cb.from_user.id), oid, "DELIVERED")
    except sv.ApiError as e:
        await cb.answer(e.message, show_alert=True)
        return
    await cb.answer("Topshirildi")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
        await cb.message.reply(f"✅ <b>№{oid}</b> buyurtmani mijoz olib ketdi.")
    except Exception as e:
        logging.info("Xabarni tahrirlab bo'lmadi: %s", e)
    await after_status_change(o, old, "DELIVERED", cb.from_user.id)


@dp.message()
async def fallback(m: types.Message):
    """Tanish bo'lmagan har qanday xabarga: tugmalarni qayta ko'rsatamiz."""
    await m.answer("Quyidagi tugmalardan foydalaning 👇", reply_markup=main_keyboard(m.from_user.id))
