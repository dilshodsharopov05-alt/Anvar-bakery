# Anvar Bakery: Telegram bot, kuryer va admin paneli

Bitta GitHub reposi, bitta Render xizmati. Bot, API va uchala Mini App (mijoz, kuryer, admin) shu yerdan ishlaydi.

| Sahifa | Manzil |
|---|---|
| Mijoz | `https://<render-manzil>/app/` |
| Kuryer | `https://<render-manzil>/app/kuryer/` |
| Admin | `https://<render-manzil>/app/admin/` |
| UptimeRobot uchun | `https://<render-manzil>/health` |

Botdagi tugmalar manzillarni o'zi oladi, qo'lda hech narsa yozish shart emas.

## O'rnatish

**1. GitHub.** Yangi repo oching (Private tavsiya qilinadi) va shu papkadagi hamma fayllarni yuklang (`Add file` > `Upload files`). `.env` faylini yuklamang.

**2. Render.** `New` > `Web Service` > shu reponi tanlang.
- Build Command: `pip install -r requirements.txt`
- Start Command: `python main.py`
- Health Check Path: `/health`
- `Environment` bo'limiga ikkita qiymat kiriting:
  - `BOT_TOKEN`: @BotFather bergan token
  - `DATABASE_URL`: PostgreSQL manzili (`postgresql://...`)

Eski `anvarbakerymain-py` xizmatingiz bo'lsa, yangisini ochmasdan `Settings` > `Build & Deploy` > `Repository` ni shu repoga almashtirsangiz ham bo'ladi.

**3. UptimeRobot.** `Add New Monitor` > `HTTP(s)`, URL: `https://<render-manzil>/health`, interval: 5 minut. Render'ning bepul xizmati 15 daqiqa jim tursa uxlab qoladi, monitor uni uyg'oq ushlaydi.

**4. Tekshirish.** Botga `/start` yozing. Admin akkauntida `👑 Admin Panel`, kuryer akkauntida `🚚 Kuryer Paneli`, oddiy akkauntda `🥖 Buyurtma berish` tugmasi chiqadi.

> PostgreSQL shart. Render'ning bepul xizmatida fayl tizimi har qayta ishga tushganda o'chadi, `DATABASE_URL` bo'lmasa buyurtmalar yo'qoladi.

## Smenalar

- Kunduzgi kuryer 07:00 dan 19:00 gacha, tungi kuryer 19:00 dan 07:00 gacha.
- Kuryer oxirgi buyurtmani smena tugashidan 3 soat oldin oladi: kunduzgi 16:00 gacha, tungi 04:00 gacha.
- Shundan keyin kelgan yetkazish buyurtmasi qabul qilinadi, lekin keyingi smena boshlanganda (19:00 yoki 07:00) kuryerga beriladi. Mijozga shu haqda aytiladi, adminda `⏳` belgisi bilan ko'rinadi.
- Olib ketish buyurtmalariga bu qoida tegmaydi.

## Sozlamalar (ixtiyoriy, Render > Environment)

| Nom | Standart | Nima qiladi |
|---|---|---|
| `ADMIN_IDS` | 1264738478 | Adminlar Telegram ID si (vergul bilan) |
| `DAY_COURIER_ID` | 8319522689 | Kunduzgi kuryer ID si |
| `NIGHT_COURIER_ID` | 7114374623 | Tungi kuryer ID si |
| `DAY_SHIFT_START` / `NIGHT_SHIFT_START` | 7 / 19 | Smena almashadigan soatlar |
| `LAST_ORDER_HOURS_BEFORE_END` | 3 | Oxirgi buyurtma smena tugashidan necha soat oldin |
| `MIN_DELIVERY_ITEMS` | 2 | Bepul yetkazish uchun eng kam mahsulot soni |

Yangi kuryer qo'shish: uning Telegram ID sini yuqoridagi nomlarga yozing va u botga `/start` bossin.

## Eski koddan nima o'zgardi

- **Xavfsizlik.** `ADMIN_KEY` kaliti ochiq sahifalar ichida turgan edi, uni har kim ko'rib admin bo'lib olishi mumkin edi. Endi bu kalit umuman ishlatilmaydi, Render'dagi `ADMIN_KEY` ni o'chirib tashlashingiz mumkin. Endi hamma so'rov Telegramning imzolangan ma'lumoti bilan tekshiriladi: admin faqat `ADMIN_IDS` dagilar, kuryer faqat o'z buyurtmalarini ko'radi.
- **Bot tokeni.** Eski kod mahsulot rasmi havolasiga bot tokenini yozib qo'ygan, uni ilovani ochgan har kim ko'ra olardi. Endi rasm server orqali beriladi. Eski tokenni @BotFather da `/revoke` qilib, yangisini faqat Render'ga kiriting.
- **Narx.** Jami summa serverda bazadagi narxlardan hisoblanadi, ilovadan kelgan narxga ishonilmaydi.
- **Ruxsatlar.** Mijoz faqat o'z buyurtmasini ko'radi va bekor qiladi, holatni faqat admin yoki buyurtma kuryeri o'zgartiradi. Z-Achot yopilgan buyurtmaga hech kim tegolmaydi.
- **Excel.** Admin paneldagi tugma faylni botga yuboradi (kalitli havola olib tashlandi).
- **GitHub Pages.** Uchta eski repo (`Anvarbakeryklent`, `Anvarbakerykuryer`, `Anvarbakeryadmin`) endi kerak emas.

## Muammo bo'lsa

- Ilovada "Ilovani Telegram bot orqali qayta oching": ilovani brauzerdan emas, bot tugmasidan oching.
- Bot jim: Render > `Logs` ni oching. `BOT_TOKEN o'rnatilmagan` yozuvi bo'lsa, tokenni Environment'ga kiriting.
- Kuryerga xabar bormayapti: kuryer botga bir marta `/start` bosishi kerak.
- Testlar: `pip install pytest` va `python -m pytest tests`.
