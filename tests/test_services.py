"""Baza bilan ishlaydigan mantiq testlari (SQLite, Telegram va internet kerak emas)."""
import json
from datetime import datetime

import pytest

from bakery import config, db, reports, services as sv
from bakery.config import TZ_UZ

ADMIN = sv.Actor(config.ADMIN_IDS[0], is_admin=True)
DAY = sv.Actor(config.DAY_COURIER_ID, is_courier=True)
NIGHT = sv.Actor(config.NIGHT_COURIER_ID, is_courier=True)
ALI, VALI = sv.Actor(1001), sv.Actor(1002)


def set_time(monkeypatch, day, h, m=0):
    t = datetime(2026, 12, day, h, m, tzinfo=TZ_UZ)
    monkeypatch.setattr(sv, "now", lambda: t)
    monkeypatch.setattr(reports, "now", lambda: t)


@pytest.fixture()
def shop(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_NAME", str(tmp_path / "t.db"))
    db.init_db()
    with db.DB() as d:
        d.run("INSERT INTO products (name, category, price, image_url) VALUES ('Hot-dog', 'hotdog', 15000, '')")
        d.run("INSERT INTO products (name, category, price, image_url) VALUES ('Burger', 'burger', 25000, '')")
    set_time(monkeypatch, 20, 10)
    return monkeypatch


def order(uid=1001, items=None, dtype="delivery", **kw):
    data = {"client_name": "Ali Valiyev", "phone": "90 123 45 67", "delivery_type": dtype, "address": "Chilonzor 5",
            "items": [{"id": 1, "qty": 2}] if items is None else items, **kw}
    return sv.create_order(uid, data)


def test_price_is_computed_on_server(shop):
    o = order(items=[{"id": 1, "qty": 2}, {"id": 2, "qty": 1}], total_amount=1, price=1)
    assert o["total_amount"] == 2 * 15000 + 25000
    assert o["phone"] == "+998 90 123 45 67"
    assert o["courier_id"] == config.DAY_COURIER_ID and o["held"] is False


@pytest.mark.parametrize("bad", [
    {"items": [{"id": 1, "qty": -3}]}, {"items": [{"id": 99, "qty": 2}]}, {"items": []},
    {"items": [{"id": 1, "qty": 1}]},  # yetkazish uchun kamida 2 ta
    {"phone": "123"}, {"address": ""}, {"delivery_type": "teleport"}])
def test_rejects_bad_orders(shop, bad):
    with pytest.raises(sv.ApiError):
        order(**bad)


def test_pickup_has_no_courier_and_min_one(shop):
    o = order(dtype="pickup", items=[{"id": 1, "qty": 1}])
    assert o["courier_id"] is None and o["address"] == "Labzak dan olib ketish"


def test_late_order_waits_for_next_shift(shop):
    set_time(shop, 20, 17)
    o = order()
    assert o["courier_id"] == config.NIGHT_COURIER_ID and o["held"] is True
    assert o["release_at"] == "2026-12-20 19:00"
    assert sv.orders_for_courier(config.NIGHT_COURIER_ID) == []          # smena boshlanmaguncha ko'rinmaydi
    assert sv.due_courier_notices() == []
    set_time(shop, 20, 19, 1)
    assert [x["id"] for x in sv.due_courier_notices()] == [o["id"]]
    assert sv.claim_courier_notice(o["id"]) is True
    assert sv.claim_courier_notice(o["id"]) is False                      # ikkinchi marta yuborilmaydi
    assert len(sv.orders_for_courier(config.NIGHT_COURIER_ID)) == 1


def test_night_cutoff(shop):
    set_time(shop, 21, 4, 30)
    o = order()
    assert o["courier_id"] == config.DAY_COURIER_ID and o["release_at"] == "2026-12-21 07:00"


def test_status_permissions(shop):
    o = order()
    oid = o["id"]
    with pytest.raises(sv.ApiError):
        sv.set_status(VALI, oid, "CANCELLED")                              # boshqa mijoz
    with pytest.raises(sv.ApiError):
        sv.set_status(NIGHT, oid, "DELIVERED")                             # boshqa smena kuryeri
    with pytest.raises(sv.ApiError):
        sv.set_status(DAY, oid, "CANCELLED")                               # kuryer bekor qila olmaydi
    with pytest.raises(sv.ApiError):
        sv.set_status(ALI, oid, "DELIVERED")                               # mijoz yetkazdi deya olmaydi
    assert sv.set_status(DAY, oid, "COLLECTING")[0]["status"] == "COLLECTING"
    with pytest.raises(sv.ApiError):
        sv.set_status(ALI, oid, "CANCELLED")                               # yig'ilayotgan buyurtmani bekor qilib bo'lmaydi
    assert sv.set_status(ADMIN, oid, "CANCELLED")[0]["status"] == "CANCELLED"


def test_client_can_cancel_and_edit_only_new(shop):
    o = order()
    assert sv.edit_order(ALI, o["id"], {"phone": "91 000 11 22", "address": "Yunusobod"})["phone"] == "+998 91 000 11 22"
    with pytest.raises(sv.ApiError):
        sv.edit_order(VALI, o["id"], {"phone": "91 000 11 22"})
    assert sv.set_status(ALI, o["id"], "CANCELLED")[0]["status"] == "CANCELLED"


def test_admin_edit_items_keeps_prices(shop):
    o = order(items=[{"id": 1, "qty": 2}, {"id": 2, "qty": 1}])
    with db.DB() as d:
        d.run("UPDATE products SET price=99999 WHERE id=1")                # narx o'zgarsa ham eski buyurtma narxi saqlanadi
    e = sv.edit_order(ADMIN, o["id"], {"items": [{"id": 1, "qty": 3}, {"id": 2, "qty": 0}, {"id": 1234, "qty": 5}]})
    assert e["total_amount"] == 3 * 15000 and [i["qty"] for i in e["items"]] == [3]
    with pytest.raises(sv.ApiError):
        sv.edit_order(ADMIN, o["id"], {"items": []})


def test_transfer(shop):
    o = order()
    with pytest.raises(sv.ApiError):
        sv.transfer_order(NIGHT, o["id"])
    o2, target = sv.transfer_order(DAY, o["id"])
    assert target == config.NIGHT_COURIER_ID and o2["shift"] == "NIGHT"


def test_batch_and_z_close(shop):
    a, _ = order(), order(uid=1002)
    assert len(sv.batch_update(config.DAY_COURIER_ID, "COLLECT")) == 2
    assert len(sv.batch_update(config.DAY_COURIER_ID, "COLLECT")) == 0
    assert len(sv.batch_update(config.DAY_COURIER_ID, "ON_WAY")) == 2
    sv.set_status(DAY, a["id"], "DELIVERED")
    assert reports.admin_stats()["cash_day"] == a["total_amount"]
    rep = reports.close_z(config.DAY_COURIER_ID)
    assert rep["count"] == 1 and rep["total"] == a["total_amount"]
    assert reports.close_z(config.DAY_COURIER_ID)["empty"] is True       # ikkinchi marta yopilmaydi
    with pytest.raises(sv.ApiError):
        sv.set_status(ADMIN, a["id"], "CANCELLED")                         # Z yopilgan buyurtmaga tegib bo'lmaydi
    assert "TOPSHIRILADIGAN NAQD PUL" in reports.z_text(rep)
    assert reports.admin_stats()["open"] == 1


def test_open_order_limit(shop):
    for _ in range(config.MAX_OPEN_ORDERS_PER_USER):
        order()
    with pytest.raises(sv.ApiError):
        order()


def test_profile_and_users(shop):
    sv.update_profile(1001, {"full_name": "Ali", "phone": "901234567", "last_address": "Sergeli"})
    p = sv.get_profile(1001)
    assert p["phone"] == "+998 90 123 45 67" and p["order_count"] == 0
    with pytest.raises(sv.ApiError):
        sv.update_profile(1001, {"phone": "12"})
    order()
    assert sv.list_users()[0]["order_count"] == 1


def test_excel_builds(shop):
    order()
    assert reports.build_excel()[:2] == b"PK"


def test_old_token_urls_are_scrubbed(shop):
    with db.DB() as d:
        d.run("INSERT INTO products (name, price, image_url) VALUES ('Eski', 5000, ?)",
              ("https://api.telegram.org/file/bot123:SECRET/photos/file_9.jpg",))
    db.init_db()
    items = sv.list_products("https://x.uz")
    assert "SECRET" not in json.dumps(items)
    assert items[-1]["image_url"].startswith("https://x.uz/api/products/3/image")
    assert sv.product_image_ref(3)["tg_file_path"] == "photos/file_9.jpg"


def test_stale_status_change_is_rejected(shop):
    o = order()
    stale = sv.get_order(o["id"])  # mijoz buyurtmani "NEW" holatida o'qidi...
    sv.set_status(DAY, o["id"], "COLLECTING")  # ...shu orada kuryer yig'ishga oldi
    shop.setattr(sv, "_need_order", lambda db, oid: dict(stale))
    with pytest.raises(sv.ApiError):
        sv.set_status(ALI, o["id"], "CANCELLED")
    assert sv.get_order(o["id"])["status"] == "COLLECTING"


def test_excel_does_not_run_formulas(shop):
    import io
    from openpyxl import load_workbook
    order(client_name="=HYPERLINK(\"http://x\",\"y\")")
    c = load_workbook(io.BytesIO(reports.build_excel()))["Buyurtmalar"].cell(row=2, column=3)
    assert c.data_type == "s" and c.value.startswith("=HYPERLINK")


def test_pickup_goes_into_shift_z_report(shop):
    d = order()                                                    # kunduzgi kuryer yetkazadi
    p = order(dtype="pickup", items=[{"id": 2, "qty": 1}])          # kunduzgi smenada olib ketish
    sv.set_status(DAY, d["id"], "DELIVERED")
    with pytest.raises(sv.ApiError):
        sv.set_status(DAY, p["id"], "DELIVERED")                    # kuryer olib ketishni belgilay olmaydi
    sv.set_status(ADMIN, p["id"], "DELIVERED")
    assert reports.close_z(config.NIGHT_COURIER_ID)["empty"] is True  # tungi smenaga tushmaydi
    rep = reports.close_z(config.DAY_COURIER_ID)
    assert rep["count"] == 2 and rep["pickup_count"] == 1
    assert rep["courier_total"] == d["total_amount"] and rep["pickup_total"] == p["total_amount"]
    assert "do'kon kassasida" in reports.z_text(rep) and "do'kon" in reports.z_text(rep, html=False)
    assert reports.admin_stats()["cash_day"] == 0
