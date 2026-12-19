"""Kuryer smenalari mantig'i. Faqat vaqt bilan ishlaydi, tashqi kutubxona kerak emas."""
from datetime import datetime, time, timedelta

from . import config


def _window(now: datetime):
    """Hozirgi smena: (nomi, boshlanishi, tugashi)."""
    d, n = config.DAY_SHIFT_START, config.NIGHT_SHIFT_START
    today = now.date()

    def at(day, hour):
        return datetime.combine(day, time(hour), tzinfo=now.tzinfo)

    if d <= now.hour < n:
        return "DAY", at(today, d), at(today, n)
    if now.hour >= n:
        return "NIGHT", at(today, n), at(today + timedelta(days=1), d)
    return "NIGHT", at(today - timedelta(days=1), n), at(today, d)


def current_shift(now: datetime) -> str:
    return _window(now)[0]


def courier_for(shift: str) -> int:
    return config.DAY_COURIER_ID if shift == "DAY" else config.NIGHT_COURIER_ID


def shift_of_courier(courier_id) -> str:
    return "DAY" if courier_id == config.DAY_COURIER_ID else "NIGHT"


def shift_label(shift: str) -> str:
    return "Kunduzgi kuryer" if shift == "DAY" else "Tungi kuryer"


def route_delivery(now: datetime):
    """Yangi yetkazish buyurtmasi qaysi smenaga tushadi.

    Qaytaradi (smena, release_at):
      release_at None  -> buyurtma hozirgi smena kuryeriga beriladi
      release_at bor   -> oxirgi buyurtma vaqti o'tgan, buyurtma keyingi smena
                          boshlanishida (release_at) kuryerga beriladi
    """
    name, _start, end = _window(now)
    cutoff = end - timedelta(hours=config.LAST_ORDER_HOURS_BEFORE_END)
    if now < cutoff:
        return name, None
    return ("NIGHT" if name == "DAY" else "DAY"), end


def validate_config():
    d, n = config.DAY_SHIFT_START, config.NIGHT_SHIFT_START
    if not (0 <= d < n <= 23):
        raise SystemExit("DAY_SHIFT_START va NIGHT_SHIFT_START noto'g'ri (masalan 7 va 19)")
    if not (0 <= config.LAST_ORDER_HOURS_BEFORE_END < 12):
        raise SystemExit("LAST_ORDER_HOURS_BEFORE_END 0 dan 11 gacha bo'lishi kerak")
