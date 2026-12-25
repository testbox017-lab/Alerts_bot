"""Проверка связи (/ping, ⚙️ → 📶 Зв'язок): замеры запросов, статусы, текст отчёта.

Здесь только чистые функции и маленький класс Probe; сами запросы делает main.py.
Чтобы не тратить лимиты API (ключ ukrainealarm — ~1 запрос в минуту), берём
результат последнего опроса, если он свежий, и спрашиваем источник заново только
когда его давно не опрашивали.
"""

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import aiohttp

from . import i18n, power
from .config import TZ

GREEN, YELLOW, RED, GREY = "🟢", "🟡", "🔴", "⚪"
SLOW_MS = 3000        # источник отвечает медленнее — жёлтый
TG_SLOW_MS = 1500     # Telegram API медленнее — жёлтый


@dataclass
class Probe:
    """Результат одного запроса к внешнему источнику."""
    ok: bool
    ms: int
    at: datetime                 # когда сделан запрос (TZ)
    status: int | None = None    # HTTP-код, если он был
    err: str = ""                # кратко: «HTTP 503», «timeout», «ClientConnectorError»


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def passed(t0: float, status: int = 200) -> Probe:
    """Удачный запрос, начатый в t0 = time.perf_counter()."""
    return Probe(True, _ms(t0), datetime.now(TZ), status)


def failed(t0: float, e: BaseException) -> Probe:
    """Неудачный запрос. Текст ошибки — без заголовков запроса (там ключи API)."""
    if isinstance(e, aiohttp.ClientResponseError):
        return Probe(False, _ms(t0), datetime.now(TZ), e.status, f"HTTP {e.status}")
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return Probe(False, _ms(t0), datetime.now(TZ), None, "timeout")
    return Probe(False, _ms(t0), datetime.now(TZ), None, type(e).__name__)


def fresh(p: Probe | None, now: datetime, max_age: float) -> bool:
    return p is not None and (now - p.at).total_seconds() <= max_age


# ---------- форматирование ----------
def fmt_age(sec: float, lang: str | None) -> str:
    """«12 с», «4 хв», «3 год», «2 дн»."""
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec} {i18n.t(lang, 'u_s')}"
    if sec < 3600:
        return f"{sec // 60} {i18n.t(lang, 'u_min')}"
    if sec < 2 * 86400:
        return f"{sec // 3600} {i18n.t(lang, 'u_h')}"
    return f"{sec // 86400} {i18n.t(lang, 'u_d')}"


def fmt_uptime(sec: float, lang: str | None) -> str:
    """«5 хв», «12 год 15 хв», «3 дн 4 год»."""
    m = int(sec) // 60
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    if d:
        return f"{d} {i18n.t(lang, 'u_d')} {h} {i18n.t(lang, 'u_h')}"
    if h:
        return f"{h} {i18n.t(lang, 'u_h')} {m} {i18n.t(lang, 'u_min')}"
    return f"{m} {i18n.t(lang, 'u_min')}"


def probe_line(name: str, p: Probe | None, now: datetime, lang: str | None,
               stale_after: float | None = None) -> tuple[str, str]:
    """(метка, «назва: HTTP 200, 180 мс · 12 с тому»).

    🟢 ответ 200 вовремя; 🟡 медленно, 429 (лимит запросов) или данные старше
    stale_after секунд; 🔴 ошибка; ⚪ ещё не проверялось.
    """
    if p is None:
        return GREY, f"{name}: {i18n.t(lang, 'hc_never')}"
    age = (now - p.at).total_seconds()
    ago = f" · {i18n.t(lang, 'hc_ago', x=fmt_age(age, lang))}" if age >= 5 else ""
    if p.ok:
        mark = YELLOW if p.ms >= SLOW_MS else GREEN
        text = i18n.t(lang, "hc_http", status=p.status or 200, ms=p.ms)
        if stale_after is not None and age > stale_after:
            mark = YELLOW
            text += " · " + i18n.t(lang, "hc_no_fresh", x=fmt_age(age, lang))
            ago = ""
        return mark, f"{name}: {text}{ago}"
    mark = YELLOW if p.status == 429 else RED
    text = i18n.t(lang, "hc_limit") if p.status == 429 else i18n.t(lang, "hc_fail", x=p.err or "?")
    return mark, f"{name}: {text}{ago}"


def power_line(name: str, p: Probe | None, problem: str | None, updated_at: datetime | None,
               last_ok: datetime | None, now: datetime, lang: str | None) -> tuple[str, str]:
    """Строка источника графика: состояние из power_loop (без нового запроса)."""
    if problem == "unreachable":
        since = fmt_age((now - last_ok).total_seconds(), lang) if last_ok else "?"
        err = f" ({p.err})" if p and not p.ok and p.err else ""
        return RED, f"{name}: {i18n.t(lang, 'hc_power_down', x=since)}{err}"
    if problem == "stale":
        when = f"{updated_at.astimezone(TZ):%d.%m %H:%M}" if updated_at else "?"
        return YELLOW, f"{name}: {i18n.t(lang, 'hc_power_stale', x=when)}"
    mark, line = probe_line(name, p, now, lang)
    if p is not None and not p.ok and mark == RED:
        mark = YELLOW   # одна ошибка — ещё не беда: предупреждаем после POWER_UNREACHABLE_MIN
    return mark, line


def title(marks: list[str], lang: str | None) -> str:
    if RED in marks:
        return i18n.t(lang, "hc_title_bad")
    if YELLOW in marks:
        return i18n.t(lang, "hc_title_warn")
    return i18n.t(lang, "hc_title_ok")


def fmt_version(version: str, build_date: str, lang: str | None) -> str:
    """«🏷 Версія бота: 2929180 (29.11.2026)»; build_date — ISO с часовым поясом."""
    ver = version[:7]
    try:
        d = datetime.fromisoformat(build_date.replace("Z", "+00:00"))
        ver += f" ({(d if d.tzinfo else d.replace(tzinfo=TZ)).astimezone(TZ):%d.%m.%Y})"
    except ValueError:
        pass
    return i18n.t(lang, "hc_version", x=ver)


# ---------- ближайшая рассылка ----------
def next_reminder(by_day: dict, now: datetime, before_min: int,
                  on_min: int | None = None) -> datetime | None:
    """Когда уйдёт следующее напоминание: за before_min до отключения или за on_min
    до включения (None — как before_min, 0 — не предупреждать)."""
    on_min = before_min if on_min is None else on_min
    best = None
    for s, e in power.outage_periods(by_day):
        for t, lead in ((s, before_min), (e, on_min if power.end_known(by_day, e) else 0)):
            if not lead:
                continue
            r = t - timedelta(minutes=lead)
            if r > now and (best is None or r < best):
                best = r
    return best


def next_summary(at: str | None, now: datetime) -> datetime | None:
    """Следующая утренняя сводка «07:00»: сегодня, если время ещё не прошло, иначе завтра."""
    if not at:
        return None
    h, m = map(int, at.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)
