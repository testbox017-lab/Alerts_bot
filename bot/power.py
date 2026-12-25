"""Графики отключений: разбор JSON источников, интервалы, напоминания."""

import json
import re
from datetime import date, datetime, time, timedelta, timezone

import aiohttp

from . import config, i18n
from .config import TZ

Interval = list[str]  # ["06:00", "09:30"]


def _slot_map() -> dict[str, tuple[int, int]]:
    p = int(config.POSSIBLE_AS_OFF)
    # слот "k" = час (k-1):00–k:00 -> (выкл. 1-я половина, выкл. 2-я половина)
    return {"yes": (0, 0), "no": (1, 1), "first": (1, 0), "second": (0, 1),
            "maybe": (p, p), "mfirst": (p, 0), "msecond": (0, p)}


def slots_to_intervals(slots: dict) -> list[Interval]:
    smap = _slot_map()
    halves: list[int] = []
    for h in range(1, 25):
        halves += smap.get(slots.get(str(h), "yes"), (0, 0))
    return halves_to_intervals(halves)


def halves_to_intervals(halves: list[int]) -> list[Interval]:
    """48 получасов (1 = нет света) -> интервалы ["HH:MM", "HH:MM"]."""

    def hm(x: int) -> str:
        return f"{x // 2:02d}:{30 * (x % 2):02d}"

    out, start = [], None
    for i, off in enumerate(halves + [0]):
        if off and start is None:
            start = i
        elif not off and start is not None:
            out.append([hm(start), hm(i)])
            start = None
    return out


def parse_source(d: dict) -> tuple[dict[str, dict[str, list[Interval]]], str]:
    """JSON источника -> ({queue: {iso_day: intervals}}, время обновления)."""
    res: dict[str, dict[str, list[Interval]]] = {}
    for ts, queues in d.get("fact", {}).get("data", {}).items():
        day = datetime.fromtimestamp(int(ts), TZ).date().isoformat()
        for gpv, slots in queues.items():
            q = gpv.removeprefix("GPV")
            res.setdefault(q, {})[day] = slots_to_intervals(slots)
    return res, d.get("fact", {}).get("update", "")


def queue_sort_key(q: str) -> list[int]:
    return [int(x) for x in q.split(".") if x.isdigit()]


# стандартные очереди 1.1–6.2: их показываем, даже если графика на сегодня ещё нет
STANDARD_QUEUES = [f"{a}.{b}" for a in range(1, 7) for b in (1, 2)]


# ---------- Миколаївобленерго: официальный API off.energy.mk.ua ----------
MYKOLAIV_API = "https://off.energy.mk.ua/api"
_MK_TYPES = {"OFF": 1, "SURE_OFF": 1, "PROBABLY_OFF": None, "ENABLE": 0}


def parse_mykolaiv(queues: list, series: list, active: list) -> dict[str, dict[str, list[Interval]]]:
    """Очереди (type 3), получасовые слоты и активные графики -> {queue: {iso_day: intervals}}."""
    group_by_id = {q["id"]: q["name"] for q in queues if re.fullmatch(r"\d+\.\d+", str(q.get("name")))}
    slot_by_id = {}
    for it in series:
        mt = re.match(r"(\d{2}):(\d{2})", str(it.get("start")))
        if mt:
            slot_by_id[it["id"]] = (int(mt[1]) * 60 + int(mt[2])) // 30
    if not group_by_id or not slot_by_id:
        raise ValueError("mykolaiv: no queues or time slots")
    possible = int(config.POSSIBLE_AS_OFF)
    res: dict[str, dict[str, list[Interval]]] = {g: {} for g in group_by_id.values()}
    for sch in active:
        start = datetime.fromisoformat(str(sch.get("from")).replace("Z", "+00:00"))
        day = start.astimezone(TZ).date().isoformat()
        halves = {g: [0] * 48 for g in group_by_id.values()}
        for cell in sch.get("series", []):
            g = group_by_id.get(cell.get("outage_queue_id"))
            i = slot_by_id.get(cell.get("time_series_id"))
            t = cell.get("type")
            if g is None or i is None or t not in _MK_TYPES or not 0 <= i < 48:
                continue
            halves[g][i] = possible if _MK_TYPES[t] is None else _MK_TYPES[t]
        for g, h in halves.items():
            res.setdefault(g, {})[day] = halves_to_intervals(h)
    return res


# off.energy.mk.ua (Cloudflare) отвечает 403 на User-Agent aiohttp/urllib
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; alerts-bot)"}


# ---------- Koly Ye (vkardin/koly): нормализованные графики, в т.ч. Сумы, Волынь, Кировоград ----------
KOLY_URL = "https://vkardin.github.io/koly/v1/regions/{}.json"


def parse_koly(d: dict) -> dict[str, dict[str, list[Interval]]]:
    """{"days": [{"date", "groups": {q: [{"from", "to", "type": off|maybe}]}}]} -> {queue: {day: intervals}}."""
    res: dict[str, dict[str, list[Interval]]] = {q: {} for q in STANDARD_QUEUES}
    for day in d.get("days") or []:
        for q, items in (day.get("groups") or {}).items():
            iv = [[i["from"], i["to"]] for i in items or []
                  if i.get("type") == "off" or (i.get("type") == "maybe" and config.POSSIBLE_AS_OFF)]
            res.setdefault(str(q), {})[str(day["date"])] = sorted(iv)
    return res


def _aware(dt: datetime) -> datetime:
    """Время без часового пояса считаем UTC: иначе сравнение с datetime.now(TZ)
    падает с TypeError и останавливает цикл графиков."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _koly_stamp(d: dict, key: str) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(d[key].replace("Z", "+00:00")))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


# ---------- Світлячок (ABovsh/svitlyachok-data): Чернівецька область, групи 1–12 ----------
SVITLYACHOK_URL = "https://raw.githubusercontent.com/ABovsh/svitlyachok-data/main/data/{}.json"


def parse_svitlyachok(d: dict) -> dict[str, dict[str, list[Interval]]]:
    """{"days": {day: {group: "48 символів"}}} -> {queue: {day: intervals}}.

    Символ на кожні півгодини від опівночі: 1 — світло є, 0 — відключення, 3 — можливе заживлення
    (рахуємо як відключення, якщо POSSIBLE_AS_OFF).
    """
    days = d.get("days") if isinstance(d, dict) else None
    if not isinstance(days, dict):
        raise ValueError("svitlyachok: no days")
    possible = int(config.POSSIBLE_AS_OFF)
    res: dict[str, dict[str, list[Interval]]] = {}
    for day, groups in days.items():
        for q, line in (groups or {}).items():
            if not isinstance(line, str) or len(line) != 48:
                continue
            halves = [1 if c == "0" else possible if c == "3" else 0 for c in line]
            res.setdefault(str(q), {})[str(day)] = halves_to_intervals(halves)
    if not res:
        raise ValueError("svitlyachok: no groups")
    return res


# ---------- Довідкові графіки без щоденних даних (Херсонобленерго) ----------
# Херсонобленерго не публікує графік на кожен день: на ksoe.com.ua є лише сталий ГПВ
# (gpv.xls від 03.12.2026, PDF «Графік екстрених відключень… Херсонського енерговузла»),
# тільки для Херсона й найближчих сіл. Коли його застосовувати, вирішує диспетчер.
# Тому бот показує ці години як довідку: без напоминань і без «графік оновлено».
STATIC_SCHEDULES: dict[str, dict[str, list[Interval]]] = {
    "kherson": {
        "1": [["08:00", "11:00"], ["14:00", "17:00"]],
        "2": [["02:00", "05:00"], ["11:00", "14:00"], ["20:00", "23:00"]],
        "3": [["00:00", "02:00"], ["05:00", "08:00"], ["17:00", "20:00"], ["23:00", "24:00"]],
        "4": [["00:00", "03:00"], ["06:00", "09:00"], ["12:00", "15:00"], ["18:00", "21:00"]],
        "5": [["03:00", "06:00"], ["09:00", "12:00"], ["15:00", "18:00"], ["21:00", "24:00"]],
    },
}
# підчерги (години в усіх підчергах однієї черги однакові)
STATIC_SUBQUEUES = {"kherson": {"1": 3, "2": 3, "3": 3, "4": 2, "5": 2}}


def is_static(url: str) -> bool:
    return url.startswith("static:")


def static_schedule(region: str, today: date) -> dict[str, dict[str, list[Interval]]]:
    """Сталий графік -> {підчерга: {сьогодні, завтра: intervals}}."""
    days = [(today + timedelta(days=i)).isoformat() for i in (0, 1)]
    res: dict[str, dict[str, list[Interval]]] = {}
    for q, iv in STATIC_SCHEDULES[region].items():
        for n in range(1, STATIC_SUBQUEUES[region][q] + 1):
            res[f"{q}.{n}"] = {d: [list(x) for x in iv] for d in days}
    return res


async def _get_json(session: aiohttp.ClientSession, url: str):
    async with session.get(url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as r:
        r.raise_for_status()
        return json.loads(await r.text())


async def fetch_source(session: aiohttp.ClientSession, url: str):
    """-> (расписание, текст времени обновления, lastUpdated как datetime или None).

    url — либо ссылка на JSON в формате OE_OUTAGE_DATA/outage-data-ua,
    либо "koly:<id>" (Koly Ye), "svitlyachok:<id>" (Світлячок), "mykolaiv:" (API Миколаївобленерго),
    либо "static:<id>" (сталий довідковий графік из STATIC_SCHEDULES, без сети).
    У mykolaiv нет поля lastUpdated, поэтому время обновления — момент загрузки.
    """
    now_txt = f"{datetime.now(TZ):%d.%m.%Y %H:%M}"
    if is_static(url):
        # без мережі; «оновлено» = зараз, щоб не було попереджень «графік застарів»
        return static_schedule(url.removeprefix("static:"), datetime.now(TZ).date()), now_txt, datetime.now(TZ)
    if url.startswith("koly:"):
        d = await _get_json(session, KOLY_URL.format(url.removeprefix("koly:")))
        upd = _koly_stamp(d, "updatedAt")
        # fetchedAt — когда сборщик последний раз сходил к облэнерго: по нему видно, что он жив
        return parse_koly(d), (f"{upd.astimezone(TZ):%d.%m.%Y %H:%M}" if upd else now_txt), _koly_stamp(d, "fetchedAt")
    if url.startswith("svitlyachok:"):
        d = await _get_json(session, SVITLYACHOK_URL.format(url.removeprefix("svitlyachok:")))
        upd = _koly_stamp(d, "updated")
        # checked — последнее удачное чтение сайта облэнерго (минимум раз в час)
        return parse_svitlyachok(d), (f"{upd.astimezone(TZ):%d.%m.%Y %H:%M}" if upd else now_txt), _koly_stamp(d, "checked")
    if url == "mykolaiv:":
        queues = await _get_json(session, f"{MYKOLAIV_API}/outage-queue/by-type/3")
        series = await _get_json(session, f"{MYKOLAIV_API}/schedule/time-series")
        active = await _get_json(session, f"{MYKOLAIV_API}/v2/schedule/active")
        return parse_mykolaiv(queues, series, active), now_txt, None
    d = await _get_json(session, url)
    data, upd = parse_source(d)
    return data, upd, last_updated(d)


def last_updated(d: dict) -> datetime | None:
    """Поле lastUpdated источника (ISO, UTC). Источники обновляют его минимум раз в сутки
    (около 00:05 переходят на новый день), поэтому по нему видно, что сборщик жив."""
    v = d.get("lastUpdated") if isinstance(d, dict) else None
    if isinstance(v, (int, float)):  # у gpv-voe-vinnytsia это unix-время
        return datetime.fromtimestamp(v, TZ)
    try:
        return _aware(datetime.fromisoformat(v.replace("Z", "+00:00")))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def health_problem(now: datetime, last_ok: datetime, updated_at: datetime | None) -> str | None:
    """Что не так с источником графика: "unreachable", "stale" или None.

    unreachable — дольше POWER_UNREACHABLE_MIN не удаётся загрузить JSON;
    stale — lastUpdated старше POWER_STALE_HOURS (сборщик перестал работать).
    """
    if now - last_ok >= timedelta(minutes=config.POWER_UNREACHABLE_MIN):
        return "unreachable"
    if updated_at and now - updated_at >= timedelta(hours=config.POWER_STALE_HOURS):
        return "stale"
    return None


def fmt_health(problem: str | None, name: str, updated_at: datetime | None, site: str | None,
               lang: str | None = None) -> str:
    check = "\n" + (i18n.t(lang, "health_site", site=site) if site else i18n.t(lang, "health_site_any"))
    if problem == "unreachable":
        return i18n.t(lang, "health_unreachable", name=name, min=config.POWER_UNREACHABLE_MIN) + check
    if problem == "stale":
        when = i18n.t(lang, "health_last", x=f"{updated_at.astimezone(TZ):%d.%m %H:%M}") if updated_at else ""
        return i18n.t(lang, "health_stale", name=name, hours=config.POWER_STALE_HOURS, when=when) + check
    return i18n.t(lang, "health_ok", name=name)


# ---------- ручной ввод ----------
INTERVAL_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?[-–](\d{1,2})(?::(\d{2}))?$")


def parse_intervals(parts: list[str]) -> list[Interval]:
    out = []
    for p in parts:
        mt = INTERVAL_RE.match(p)
        if not mt:
            raise ValueError(p)
        h1, m1, h2, m2 = (int(x or 0) for x in mt.groups())
        if h1 > 23 or h2 > 24 or m1 > 59 or m2 > 59:
            raise ValueError(p)
        start = f"{h1:02d}:{m1:02d}"
        end = "24:00" if h2 == 24 else f"{h2:02d}:{m2:02d}"
        if end <= start:   # «22-02» — через полночь: надо двумя записями, сегодня и завтра
            raise ValueError(p)
        out.append([start, end])
    return sorted(out)


# ---------- время ----------
def to_dt(day: str, hhmm: str) -> datetime:
    d = date.fromisoformat(day)
    if hhmm == "24:00":
        return datetime.combine(d + timedelta(days=1), time(0), TZ)
    h, mi = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, mi), TZ)


def outage_minutes(intervals: list[Interval]) -> int:
    """Сколько минут без света за день по интервалам графика (пересечения не двоятся)."""
    day = "2000-01-01"
    return round(sum((e - s).total_seconds() for s, e in outage_periods({day: intervals})) / 60)


def outage_periods(by_day: dict[str, list[Interval]]) -> list[tuple[datetime, datetime]]:
    """Склеивает интервалы всех дней в непрерывные отрезки (23:00–24:00 + 00:00–02:00)."""
    spans = sorted((to_dt(d, a), to_dt(d, b)) for d, iv in by_day.items() for a, b in iv)
    merged: list[list[datetime]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def end_known(by_day: dict[str, list[Interval]], end: datetime) -> bool:
    """Известно ли, что свет дадут в этот момент. Отключение до полуночи, а графика на следующий
    день ещё нет — неизвестно: оно может продолжиться."""
    return end.time() != time(0) or end.date().isoformat() in by_day


def due_reminders(by_day: dict[str, list[Interval]], now: datetime, before_min: int,
                  on_min: int | None = None):
    """События (ключ, kind, момент), о которых пора предупредить: отключение (kind "off")
    за 0..before_min минут, включение ("on") — за 0..on_min (None — как before_min).
    0 — об этом событии не предупреждать."""
    on_min = before_min if on_min is None else on_min
    out = []
    for s, e in outage_periods(by_day):
        for kind, t in (("off", s), ("on", e)):
            lead = before_min if kind == "off" else on_min
            if not lead or (kind == "on" and not end_known(by_day, t)):
                continue
            left = (t - now).total_seconds() / 60
            if 0 <= left <= lead:
                out.append((f"{kind}|{t.isoformat()}", kind, t))
    return out


def fmt_day(day: str, iv: list[Interval], lang: str | None = None) -> str:
    d = date.fromisoformat(day)
    body = ", ".join(f"{a}–{b}" for a, b in iv) if iv else i18n.t(lang, "no_outages")
    return f"{d:%d.%m}: {body}"
