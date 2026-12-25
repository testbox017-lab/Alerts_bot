"""Тревоги alerts.in.ua: загрузка и фильтр под подписчика (чистые функции)."""

import logging
import time

import aiohttp

from . import config, health, i18n, places, ukrainealarm

ACTIVE_URL = "https://api.alerts.in.ua/v1/alerts/active.json"

# типы тревог; тексты — в i18n под теми же ключами
ALERT_TYPES = ("air_raid", "artillery_shelling", "urban_fights", "chemical", "nuclear")


SOURCE_NAMES = {"ukrainealarm": "ukrainealarm.com", "alertsinua": "alerts.in.ua",
                "mirror": "ukrainealarm.com ({mirror} siren.pp.ua)"}


log = logging.getLogger("bot")

FAILS_TO_SWITCH = 3   # столько ошибок подряд — переходим на следующий источник цепочки
RETRY_PRIMARY = 300   # раз в столько секунд пробуем вернуться на более приоритетный


class _State:
    idx = 0                # индекс текущего источника в config.ALERTS_CHAIN
    fails = 0              # ошибок текущего источника подряд
    next_retry = 0.0


state = _State()
# последний запрос к каждому источнику (код, время ответа) — для проверки связи (/ping)
probes: dict[str, health.Probe] = {}


def current_source() -> str:
    chain = config.ALERTS_CHAIN
    return chain[min(state.idx, len(chain) - 1)]


def set_first(source: str):
    """Поставить источник первым в цепочке (кнопка в боте) и сразу перейти на него."""
    config.ALERTS_CHAIN = config.make_chain(source)
    state.idx, state.fails, state.next_retry = 0, 0, 0.0


def poll_seconds() -> int:
    """Пауза между опросами: с ключом ukrainealarm не чаще раза в минуту (иначе 429)."""
    if current_source() == "ukrainealarm":
        return max(config.ALERTS_POLL_SECONDS, config.UKRAINEALARM_POLL_SECONDS)
    return config.ALERTS_POLL_SECONDS


def err_text(e: BaseException) -> str:
    """Текст ошибки для лога без заголовков запроса: repr() ошибки aiohttp
    содержит Authorization, то есть ключ API."""
    if isinstance(e, aiohttp.ClientResponseError):
        return f"HTTP {e.status} {e.message}"
    return f"{type(e).__name__}: {str(e)[:200]}"


def source_name(source: str | None = None, lang: str | None = None) -> str:
    """Человекочитаемое название источника (по умолчанию — того, что работает сейчас)."""
    src = source or current_source()
    return SOURCE_NAMES.get(src, src).replace("{mirror}", i18n.t(lang, "mirror"))


async def _fetch_from(session: aiohttp.ClientSession, source: str) -> dict[str, dict]:
    t0 = time.perf_counter()
    try:
        if source == "alertsinua":
            raw = await fetch_alertsinua(session)
        else:
            token = config.UKRAINEALARM_TOKEN if source == "ukrainealarm" else ""
            raw = await ukrainealarm.fetch_active(session, token)
    except Exception as e:
        probes[source] = health.failed(t0, e)
        raise
    probes[source] = health.passed(t0)
    # единый ключ (название + тип) — чтобы при смене источника не было ложных тревог/відбоїв
    return {alert_key(a): a for a in raw.values()}


async def fetch_active(session: aiohttp.ClientSession) -> dict[str, dict]:
    """Все активные тревоги по Украине: {ключ: alert}.

    Источники идут по цепочке config.ALERTS_CHAIN (например alerts.in.ua →
    ukrainealarm.com → зеркало siren.pp.ua). После FAILS_TO_SWITCH ошибок подряд
    переходим на следующий, раз в RETRY_PRIMARY секунд пробуем вернуться на
    более приоритетные.
    """
    chain = config.ALERTS_CHAIN
    state.idx = min(state.idx, len(chain) - 1)
    if state.idx > 0 and time.monotonic() >= state.next_retry:
        state.next_retry = time.monotonic() + RETRY_PRIMARY
        for i in range(state.idx):
            try:
                res = await _fetch_from(session, chain[i])
            except Exception:  # noqa: BLE001
                continue
            log.warning("источник %s снова работает — переключаюсь на него", source_name(chain[i]))
            state.idx, state.fails = i, 0
            return res
    cur = chain[state.idx]
    try:
        res = await _fetch_from(session, cur)
    except Exception as e:
        state.fails += 1
        if state.fails < FAILS_TO_SWITCH or state.idx == len(chain) - 1:
            raise
        state.idx, state.fails = state.idx + 1, 0
        state.next_retry = time.monotonic() + RETRY_PRIMARY
        log.warning("источник %s недоступен (%s ошибок подряд, последняя: %s) — переключаюсь на %s",
                    source_name(cur), FAILS_TO_SWITCH, err_text(e), source_name(chain[state.idx]))
        return await _fetch_from(session, chain[state.idx])
    state.fails = 0
    return res


async def ping(session: aiohttp.ClientSession, source: str) -> health.Probe:
    """Один лёгкий запрос к источнику для проверки связи; результат — и в probes."""
    t0 = time.perf_counter()
    try:
        if source == "alertsinua":
            await fetch_alertsinua(session, timeout=10)
        else:
            token = config.UKRAINEALARM_TOKEN if source == "ukrainealarm" else ""
            await ukrainealarm.ping(session, token)
    except Exception as e:  # noqa: BLE001
        probes[source] = health.failed(t0, e)
    else:
        probes[source] = health.passed(t0)
    return probes[source]


async def fetch_alertsinua(session: aiohttp.ClientSession, timeout: float = 15) -> dict[str, dict]:
    headers = {"Authorization": f"Bearer {config.ALERTS_TOKEN}"}
    async with session.get(ACTIVE_URL, headers=headers,
                           timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        r.raise_for_status()
        data = await r.json()
    # ответ 200 без списка тревог (заглушка, сообщение об ошибке) — это сбой источника, а не
    # «тревог нет»: иначе всем ушёл бы ложный «відбій»
    items = data.get("alerts") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("alerts.in.ua: в ответе нет списка тревог")
    return {alert_key(a): a for a in items}


def alert_key(a: dict) -> str:
    """Ключ тревоги, одинаковый для всех источников: область + название локации + тип.
    Область нужна: громады с одинаковым названием есть в разных областях
    («Іванівська територіальна громада» — в Одеській і Херсонській), и без неё
    одновременные тревоги в них склеивались в одну — одна область тревогу не получала."""
    def n(s):
        return _norm(s).replace("’", "'").replace("ʼ", "'")
    title = n(a.get("location_title"))
    oblast = n(a.get("location_oblast")) or title
    return f'{oblast}|{title}|{a.get("alert_type")}'


def _norm(s: str | None) -> str:
    return (s or "").replace(" ", "").lower()


def is_muted(a: dict, mute: set[str] | str | None) -> bool:
    """Тип тревоги отключён в чате (⚙ → 🏷 Типи тривог)? mute — множество или
    строка через запятую. Неизвестные типы не отключаются никогда."""
    if isinstance(mute, str) or mute is None:
        mute = {m for m in (mute or "").split(",") if m}
    typ = a.get("alert_type")
    return typ in ALERT_TYPES and typ in mute


def split_oblasts(oblast: str | None) -> list[str]:
    """Области чата хранятся через запятую: «Чернігівська область,Київська область»."""
    return [o.strip() for o in (oblast or "").split(",") if o.strip()]


def matches(a: dict, oblast: str | None, raion: str | None) -> bool:
    """Тревога касается подписчика?

    oblast — одна или несколько областей через запятую. raion — фильтр
    районов/громад (формат — в places.py). Тревоги на всю область приходят
    всегда; область без фильтра получает все свои тревоги.
    """
    obs = split_oblasts(oblast)
    if len(obs) > 1:
        return any(matches(a, o, raion) for o in obs)
    if not obs:
        return False
    title = a.get("location_title", "")
    ob = _norm(obs[0])
    if _norm(a.get("location_oblast")) != ob and _norm(title) != ob:
        return False
    entries = places.for_oblast(places.parse(raion), obs[0])
    if not entries or a.get("location_type") == "oblast" or _norm(title) == ob:
        return True
    return any(places.match_entry(e, a) for e in entries)


def place(a: dict, with_oblast: bool = False, lang: str | None = None) -> str:
    """Название локации; при нескольких областях у чата — с областью в скобках.
    Области переводятся на язык чата, районы и громады — как в источнике."""
    title = a.get("location_title") or ""
    ob = a.get("location_oblast") or ""
    if with_oblast and ob and _norm(ob) != _norm(title):
        return f'{title} ({i18n.oblast_short(ob, lang)})'
    return i18n.oblast(title, lang)


def is_whole_oblast(a: dict) -> bool:
    """Тревога на всю область (в том числе м. Київ / м. Севастополь)?
    Иначе — только часть области: район или громада."""
    title = a.get("location_title") or ""
    return a.get("location_type") == "oblast" or _norm(title) == _norm(a.get("location_oblast"))


def level_mark(a: dict) -> str:
    """🔴 — вся область, 🟡 — часть области (как цвета на картах тревог)."""
    return "🔴" if is_whole_oblast(a) else "🟡"


def fmt_alert(a: dict, with_oblast: bool = False, lang: str | None = None,
              legend: bool = False) -> str:
    """«🚨 Повітряна тривога: 🔴 Чернігівська область».
    legend=True (уведомление о начале) — ещё строка с расшифровкой метки."""
    typ = a.get("alert_type")
    kind = i18n.t(lang, typ) if typ in ALERT_TYPES else (typ or i18n.t(lang, "alert_other"))
    text = f'{kind}: {level_mark(a)} {place(a, with_oblast, lang)}'
    if legend:
        text += "\n" + i18n.t(lang, "level_whole" if is_whole_oblast(a) else "level_part")
    return text


def fmt_clear(a: dict, with_oblast: bool = False, lang: str | None = None) -> str:
    return i18n.t(lang, "clear", x=place(a, with_oblast, lang))


def _sort_key(a: dict) -> tuple:
    """Внутри области: сначала вся область, затем районы по алфавиту,
    громады — сразу под своим районом."""
    title = a.get("location_title") or ""
    if is_whole_oblast(a):
        return (0, "", 0, "", a.get("alert_type") or "")
    raion = a.get("location_raion") or title
    return (1, raion.lower(), 0 if _norm(raion) == _norm(title) else 1,
            title.lower(), a.get("alert_type") or "")


def in_order(items, oblasts: list[str]) -> list[dict]:
    """Тревоги в том же порядке, что и в fmt_list, — списком для приложения."""
    order = {_norm(o): i for i, o in enumerate(oblasts)}

    def key(a: dict) -> tuple:
        ob = a.get("location_oblast") or a.get("location_title") or ""
        return (order.get(_norm(ob), len(order)), ob, _sort_key(a))
    return sorted(items, key=key)


def fmt_list(items, oblasts: list[str], lang: str | None = None) -> str:
    """Список текущих тревог чата, сгруппированный по областям.

    Области — в порядке, выбранном в чате (главная первая); при одной
    области заголовков нет. Пустая строка, если тревог нет.
    """
    order = {_norm(o): i for i, o in enumerate(oblasts)}
    groups: dict[str, list[dict]] = {}
    for a in items:
        ob = a.get("location_oblast") or a.get("location_title") or ""
        groups.setdefault(ob, []).append(a)
    keys = sorted(groups, key=lambda o: (order.get(_norm(o), len(order)), o))
    many = len(oblasts) > 1
    blocks = []
    for ob in keys:
        lines = [fmt_alert(a, lang=lang) for a in sorted(groups[ob], key=_sort_key)]
        if many:
            lines.insert(0, f"📍 {i18n.oblast(ob, lang)}")
        blocks.append("\n".join(lines))
    return ("\n\n" if many else "\n").join(blocks)
