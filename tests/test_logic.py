from datetime import datetime

from bakery import config, security, shifts
from bakery.config import TZ_UZ

TOKEN = "123456:TEST-TOKEN"


def at(day, h, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=TZ_UZ)


def test_current_shift():
    assert shifts.current_shift(at(20, 7)) == "DAY"
    assert shifts.current_shift(at(20, 18, 59)) == "DAY"
    assert shifts.current_shift(at(20, 19)) == "NIGHT"
    assert shifts.current_shift(at(20, 3)) == "NIGHT"
    assert shifts.current_shift(at(20, 6, 59)) == "NIGHT"


def test_route_delivery_day_shift():
    assert shifts.route_delivery(at(20, 10)) == ("DAY", None)
    assert shifts.route_delivery(at(20, 15, 59)) == ("DAY", None)
    # 16:00 dan keyin kunduzgi kuryer olmaydi -> tungi smena 19:00 da
    assert shifts.route_delivery(at(20, 16)) == ("NIGHT", at(20, 19))
    assert shifts.route_delivery(at(20, 18, 59)) == ("NIGHT", at(20, 19))


def test_route_delivery_night_shift():
    assert shifts.route_delivery(at(20, 19)) == ("NIGHT", None)
    assert shifts.route_delivery(at(20, 23)) == ("NIGHT", None)
    assert shifts.route_delivery(at(21, 3, 59)) == ("NIGHT", None)
    # 04:00 dan keyin tungi kuryer olmaydi -> kunduzgi smena 07:00 da
    assert shifts.route_delivery(at(21, 4)) == ("DAY", at(21, 7))
    assert shifts.route_delivery(at(21, 6, 59)) == ("DAY", at(21, 7))


def test_couriers():
    assert shifts.courier_for("DAY") == config.DAY_COURIER_ID
    assert shifts.courier_for("NIGHT") == config.NIGHT_COURIER_ID
    assert shifts.shift_of_courier(config.DAY_COURIER_ID) == "DAY"


def test_init_data_ok():
    data = security.make_init_data({"id": 42, "first_name": "Ali"}, TOKEN)
    assert security.verify_init_data(data, TOKEN, 3600)["id"] == 42


def test_init_data_rejects_tampering():
    data = security.make_init_data({"id": 42, "first_name": "Ali"}, TOKEN)
    assert security.verify_init_data(data.replace("42", "43"), TOKEN, 3600) is None
    assert security.verify_init_data(data, "999:OTHER", 3600) is None
    assert security.verify_init_data("", TOKEN, 3600) is None
    assert security.verify_init_data("hash=abc", TOKEN, 3600) is None


def test_init_data_expired():
    old = security.make_init_data({"id": 42}, TOKEN, auth_date=1_000_000)
    assert security.verify_init_data(old, TOKEN, 3600) is None
