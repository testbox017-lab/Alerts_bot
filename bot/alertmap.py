"""Карта тревог: картинка Украины, области закрашены по текущим тревогам.

Рисуется на сервере из последнего снимка тревог (alerts_loop) — без новых
запросов к API. Контуры областей — bot/geo/ukraine.json (Natural Earth),
громад с районами — bot/geo/hromadas.json.gz (KSE Loc Data Hub); оба файла
готовит tools/make_map_data.py. Нужен только Pillow.

🔴 красная область — тревога на всю область; 🟡 жёлтым закрашены районы и
громады, где тревога только в части области; серая — тревоги нет. Если громаду
не удалось найти точно, светло-жёлтым закрашен весь её район, а если неизвестен
и район — вся область. Области чата обведены синим. Легенда — на самой картинке.
"""
import gzip
import io
import json
import logging
from difflib import SequenceMatcher
from typing import NamedTuple
from functools import lru_cache
from pathlib import Path

from . import alerts, i18n, places

DATA = Path(__file__).resolve().parent / "geo" / "ukraine.json"
log = logging.getLogger("bot")
HROMADAS = DATA.with_name("hromadas.json.gz")
SS = 2            # рисуем в 2 раза крупнее и уменьшаем — сглаженные края
PAD = 20          # поля, пикс.

BG = (255, 255, 255)
NONE = (222, 226, 231)
WHOLE = (229, 57, 53)
PART = (247, 181, 0)
PART_LIGHT = (252, 228, 160)   # тревога в части области, но место не нашли
BORDER = (255, 255, 255)
MINE = (25, 60, 140)
TEXT = (45, 45, 45)
TEXT_ON_RED = (255, 255, 255)

# шрифты с кириллицей: в Docker — fonts-dejavu-core; нет шрифта — карта без подписей
FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/TTF/DejaVuSans.ttf",
         "C:/Windows/Fonts/arial.ttf")
BOLD = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf")

# где ставить подпись, если центр контура неудачный (доли ширины/высоты карты)
LABEL_AT = {
    "Київська область": (0.475, 0.31),
    "Одеська область": (0.43, 0.80),
    "Херсонська область": (0.64, 0.70),
    "Хмельницька область": (0.27, 0.36),
    "Автономна Республіка Крим": (0.67, 0.87),
}
# не подписываем: мелкие, подписи бы налезали на соседей
NO_LABEL = {"м. Київ", "м. Севастополь"}


@lru_cache(maxsize=1)
def geometry() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


class Hromada(NamedTuple):
    oblast: str
    raion: str
    name: str
    polys: list
    city: bool = False    # «міська» громада (центр — город)


@lru_cache(maxsize=1)
def hromadas() -> list[Hromada]:
    """Громады с районом и контурами (в пикселях карты, как в geometry())."""
    try:
        data = json.loads(gzip.decompress(HROMADAS.read_bytes()))
    except OSError:
        return []
    k = data["scale"]
    return [Hromada(h["o"], h["r"], h["n"], [[(x / k, y / k) for x, y in p] for p in h["p"]],
                    bool(h.get("c")))
            for h in data["hromadas"]]


@lru_cache(maxsize=1)
def _by_oblast() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for i, h in enumerate(hromadas()):
        out.setdefault(_key(h.oblast), []).append(i)
    return out


def _key(name: str | None) -> str:
    return alerts._norm(name).replace("’", "'").replace("ʼ", "'")


# Переименования 2024 г.: источники тревог ещё пишут старые названия, на карте —
# новые (tools/make_map_data.py, RENAMES). Основы: старая → новая.
RENAMED = (("володимир-волинськ", "володимирськ"), ("новоград-волинськ", "звягельськ"),
           ("новомосковськ", "самарівськ"), ("сєвєродонецьк", "сіверськодонецьк"),
           ("червоноградськ", "шептицьк"), ("красноградськ", "берестинськ"))
FUZZY = 0.85      # похожесть основ для опечаток («Карапачівська» ↔ «Карапчівська»)


def _text(name: str | None) -> str:
    """Название для сравнения: нижний регистр, один апостроф, новые названия, без дефисов
    («Русько-Полянська» ↔ «Руськополянська»)."""
    t = places._apos(name or "")
    for old, new in RENAMED:
        t = t.replace(old, new)
    return t.replace("-", "")


def _stem(name: str | None) -> str:
    return places.stem(_text(name))


@lru_cache(maxsize=1)
def _names() -> list[tuple[str, ...]]:
    """Основы названий громад; «Війтівецька (Жданівська)» — обе."""
    out = []
    for h in hromadas():
        parts = h.name.replace(")", "").split("(")
        out.append(tuple(_stem(p) for p in parts if p.strip()))
    return out


class Found(NamedTuple):
    items: list[int]     # громады (индексы в hromadas())
    exact: bool          # False — точное место не нашли, это весь район или несколько громад


def locate(a: dict) -> Found:
    """Где на карте тревога на район или громаду.

    Громада: точное название → основа в названии («м. Харків та Харківська…») →
    начало основы («м. Чернігів» → «Чернігівська») → похожее название в том же районе
    (опечатки источников). Одноимённые громады разводим по району и по «м.» в названии
    (городская громада). Не нашли — весь район тревоги (exact=False), не знаем района —
    пусто (область закрасится светлым целиком)."""
    if alerts.is_whole_oblast(a):
        return Found([], True)
    hs, names = hromadas(), _names()
    cands = _by_oblast().get(_key(a.get("location_oblast")), [])
    title = a.get("location_title") or ""
    st = _stem(title)
    if not st or not cands:
        return Found([], False)
    if a.get("location_type") == "raion" or title.lower().endswith(" район"):
        found = [i for i in cands if _stem(hs[i].raion) == st]
        return Found(found, bool(found))
    rs = _stem(a.get("location_raion"))
    in_raion = [i for i in cands if _stem(hs[i].raion) == rs] if rs else []
    text = _text(title)
    city = text.startswith("м. ")

    def best(found: list[int]) -> list[int]:
        if len(found) > 1 and in_raion:
            found = [i for i in found if i in in_raion] or found
        if len(found) > 1:
            found = [i for i in found if hs[i].city == city] or found
        return found

    ambiguous: list[int] = []
    for test in (lambda n: n == st,
                 lambda n: places._has(n, text),
                 lambda n: len(st) >= 4 and n.startswith(st)):
        found = best([i for i in cands if any(test(n) for n in names[i])])
        if len(found) == 1:
            return Found(found, True)
        if found:   # несколько одноимённых — не угадываем, закрасим все (приблизительно)
            ambiguous = found
            break
    if not ambiguous:
        pool = in_raion or cands
        scores = sorted(((max(SequenceMatcher(None, st, n).ratio() for n in names[i]), i)
                         for i in pool), reverse=True)
        if scores and scores[0][0] >= FUZZY and (len(scores) == 1 or scores[1][0] < scores[0][0]):
            return Found([scores[0][1]], True)
    if ambiguous and len({hs[i].raion for i in ambiguous}) == 1:
        return Found(ambiguous, False)
    return Found(in_raion, False)


def find_area(a: dict) -> list[int]:
    """Громады, которые точно покрывает тревога на район или громаду; пусто — не нашли
    точно (или тревога на всю область)."""
    f = locate(a)
    return f.items if f.exact else []


_logged: set[str] = set()


def _log_miss(a: dict, found: Found):
    key = f"{a.get('location_oblast')}|{a.get('location_raion')}|{a.get('location_title')}"
    if key in _logged:
        return
    _logged.add(key)
    log.info("карта: место тревоги не найдено точно (%s): %s",
             "весь район" if found.items else "вся область", key)


class Picture(NamedTuple):
    states: dict[str, str]     # {область: "whole" | "part"}
    areas: frozenset[int]      # громады под тревогой (части областей)
    loose: frozenset[str]      # области с тревогой в части, место которой не нашли
    approx: frozenset[int] = frozenset()   # громады приблизительно (весь район тревоги)


def analyze(items) -> Picture:
    items = list(items)
    states = oblast_states(items)
    names = {_key(n): n for n in geometry()["oblasts"]}
    areas: set[int] = set()
    approx: set[int] = set()
    loose: set[str] = set()
    for a in items:
        if alerts.is_whole_oblast(a):
            continue
        ob = names.get(_key(a.get("location_oblast")))
        if not ob or states.get(ob) == "whole":
            continue
        found = locate(a)
        if found.exact:
            areas.update(found.items)
            continue
        _log_miss(a, found)
        if found.items:
            approx.update(found.items)
        else:
            loose.add(ob)
    return Picture(states, frozenset(areas), frozenset(loose), frozenset(approx - areas))


def oblast_states(items) -> dict[str, str]:
    """{область: "whole" | "part"} по списку тревог. Названия — как в geometry():
    тревоги из разных источников приводятся к ним по нормализованному названию."""
    names = {_key(n): n for n in geometry()["oblasts"]}
    out: dict[str, str] = {}
    for a in items:
        ob = names.get(_key(a.get("location_oblast"))) or names.get(_key(a.get("location_title")))
        if not ob:
            continue
        if alerts.is_whole_oblast(a):
            out[ob] = "whole"
        else:
            out.setdefault(ob, "part")
    return out


def _font(size: int, paths=FONTS):
    from PIL import ImageFont
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return None


def _centroid(pts) -> tuple[float, float]:
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        c = x1 * y2 - x2 * y1
        a += c
        cx += (x1 + x2) * c
        cy += (y1 + y2) * c
    if not a:
        return pts[0]
    return cx / (3 * a), cy / (3 * a)


def _short(name: str, lang: str | None) -> str:
    if name == "Автономна Республіка Крим":
        return "Крим" if i18n.norm(lang) == "uk" else "Крым"
    return i18n.oblast_btn(name, lang)


def render(states: dict[str, str], mine=(), lang: str | None = None,
           areas=frozenset(), loose=None, approx=frozenset(), when: str = "") -> bytes:
    buf = io.BytesIO()
    render_image(states, mine, lang, areas, loose, approx, when).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def render_image(states: dict[str, str], mine=(), lang: str | None = None,
                 areas=frozenset(), loose=None, approx=frozenset(), when: str = "",
                 title_key: str = "map_asof", ss: int = SS):
    """PNG карты с легендой. states, areas, loose, approx — из analyze() (без
    areas/loose области с тревогой в части закрашиваются целиком), mine — области
    чата (обводка), when — дата и время снимка («03.12.2026 09:08»), в левом верхнем углу."""
    def color(name):
        st = states.get(name)
        if st == "whole":
            return WHOLE
        if st == "part":
            if loose is None:
                return PART
            return PART_LIGHT if name in loose else NONE
        return NONE

    fills = {name: color(name) for name in geometry()["oblasts"]}
    hfills = [(i, PART_LIGHT) for i in approx] + [(i, PART) for i in areas]
    rows = [(WHOLE, "map_lg_whole"), (PART, "map_lg_part")]
    if approx or loose:
        rows.append((PART_LIGHT, "map_lg_approx"))
    rows.append((NONE, "map_lg_none"))
    title = i18n.t(lang, title_key, time=when) if when else ""
    return _image(fills, hfills, mine, lang, [(c, i18n.t(lang, k)) for c, k in rows], title, ss)


# ---------- анимация за сутки (GIF) ----------
GIF_STEP = 3600        # кадр — раз в час
GIF_FRAME_MS = 600
GIF_LAST_MS = 2500     # последний кадр (сейчас) — дольше
GIF_WIDTH = 800        # уменьшаем: файл меньше, в Telegram всё равно смотрят на телефоне


def frame_times(since: float, until: float, step: int = GIF_STEP) -> list[float]:
    """Моменты кадров: каждый час с начала суток (по ровным часам) и последний — сейчас."""
    t = (since // step + 1) * step
    out = []
    while t < until:
        out.append(t)
        t += step
    return out + [until]


def active_at(rows, t: float) -> list[dict]:
    """Тревоги, шедшие в момент t, по журналу (тревога, начало, конец или None)."""
    return [a for a, s, e in rows if s <= t and (e is None or e > t)]


def animate(rows, since: float, until: float, mine=(), lang: str | None = None,
            label=lambda t: "", step: int = GIF_STEP) -> bytes:
    """GIF: карта тревог по часам за [since, until]; label(t) — время кадра в заголовке."""
    from PIL import Image, ImageDraw
    images = []
    for t in frame_times(since, until, step):
        p = analyze(active_at(rows, t))
        img = render_image(p.states, mine, lang, p.areas, p.loose, p.approx, label(t),
                           title_key="gif_asof", ss=1)
        h = round(img.height * GIF_WIDTH / img.width)
        images.append(img.resize((GIF_WIDTH, h), Image.LANCZOS))
    # одна палитра на все кадры, в которой точно есть цвета легенды: иначе адаптивная
    # палитра кадра сливает жёлтый «район» с красным, а цвета мигают от кадра к кадру
    ref = images[-1].copy()
    d = ImageDraw.Draw(ref)
    for i, c in enumerate((WHOLE, PART, PART_LIGHT, NONE, BG, BORDER, TEXT, MINE, TEXT_ON_RED)):
        d.rectangle((i * 80, 0, i * 80 + 79, 79), fill=c)
    pal = ref.quantize(128)
    frames = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in images]
    buf = io.BytesIO()
    durations = [GIF_FRAME_MS] * (len(frames) - 1) + [GIF_LAST_MS]
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=durations, loop=0)
    return buf.getvalue()


def _dark(c) -> bool:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] < 150


def _draw(fills: dict, hfills, mine, lang: str | None, legend: list, title: str) -> bytes:
    """Нарисовать карту в PNG (см. _image)."""
    buf = io.BytesIO()
    _image(fills, hfills, mine, lang, legend, title).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _image(fills: dict, hfills, mine, lang: str | None, legend: list, title: str, ss: int = SS):
    """Нарисовать карту: fills — цвет области, hfills — [(громада, цвет)] поверх,
    legend — [(цвет, текст)], title — заголовок в левом верхнем углу. -> PIL.Image.
    ss — во сколько раз крупнее рисовать перед уменьшением (сглаживание)."""
    from PIL import Image, ImageDraw
    SS = ss  # noqa: N806  для анимации рисуем без увеличения (быстрее)

    g = geometry()
    w, h = g["width"] + 2 * PAD, g["height"] + 2 * PAD
    img = Image.new("RGB", (w * SS, h * SS), BG)
    d = ImageDraw.Draw(img)

    def px(poly):
        return [((x + PAD) * SS, (y + PAD) * SS) for x, y in poly]

    # Київ рисуем поверх области; Севастополь — поверх Криму
    order = sorted(g["oblasts"], key=lambda n: n.startswith("м. "))
    for name in order:
        for poly in g["oblasts"][name]:
            d.polygon(px(poly), fill=fills.get(name, NONE))
    hs = hromadas()
    for i, fill in hfills:
        for poly in hs[i].polys:
            d.polygon(px(poly), fill=fill, outline=fill, width=SS)
    # границы областей — поверх громад
    for name in order:
        for poly in g["oblasts"][name]:
            pts = px(poly)
            d.line(pts + pts[:1], fill=BORDER, width=2 * SS, joint="curve")
    mine_keys = {_key(o) for o in mine}
    for name in order:
        if _key(name) in mine_keys:
            for poly in g["oblasts"][name]:
                pts = px(poly)
                d.line(pts + pts[:1], fill=MINE, width=3 * SS, joint="curve")

    font = _font(12 * SS)
    if font:
        for name in order:
            if name in NO_LABEL:
                continue
            if name in LABEL_AT:
                fx, fy = LABEL_AT[name]
                x, y = (fx * g["width"] + PAD) * SS, (fy * g["height"] + PAD) * SS
            else:
                big = max(g["oblasts"][name], key=len)
                x, y = _centroid(px(big))
            fill = TEXT_ON_RED if _dark(fills.get(name, NONE)) else TEXT
            d.text((x, y), _short(name, lang), font=font, fill=fill, anchor="mm")
        rows = list(legend)
        if mine:
            rows.append((None, i18n.t(lang, "map_lg_mine")))
        _legend(d, h * SS, rows, SS)
    bold = _font(15 * SS, BOLD + FONTS)
    if title and bold:
        d.text((PAD * SS, PAD * SS), title, font=bold, fill=TEXT, anchor="lt")

    return img.resize((w, h), Image.LANCZOS) if SS > 1 else img


def _legend(d, bottom: int, rows: list, ss: int = SS):
    """Легенда в левом нижнем углу (там море и пусто): [(цвет или None — синяя рамка, текст)]."""
    SS = ss  # noqa: N806
    font = _font(12 * SS)
    box, gap, row = 14 * SS, 7 * SS, 21 * SS
    x = PAD * SS
    y = bottom - PAD * SS - row * len(rows)
    for fill, text in rows:
        rect = (x, y + (row - box) // 2, x + box * 3 // 2, y + (row + box) // 2)
        if fill:
            d.rectangle(rect, fill=fill)
        else:
            d.rectangle(rect, outline=MINE, width=2 * SS)
        d.text((rect[2] + gap, y + row // 2), text, font=font, fill=TEXT, anchor="lm")
        y += row


def caption(states: dict[str, str], mine=(), lang: str | None = None, when: str = "") -> str:
    """Подпись к карте: время, легенда, какие области под тревогой."""
    whole = sorted((o for o, s in states.items() if s == "whole"), key=lambda o: _short(o, lang))
    part = sorted((o for o, s in states.items() if s == "part"), key=lambda o: _short(o, lang))
    lines = [i18n.t(lang, "map_title", time=when)]
    if not states:
        lines.append(i18n.t(lang, "map_none"))
    if whole:
        lines.append(i18n.t(lang, "map_whole", n=len(whole),
                            x=", ".join(_short(o, lang) for o in whole)))
    if part:
        lines.append(i18n.t(lang, "map_part", n=len(part),
                            x=", ".join(_short(o, lang) for o in part)))
    if mine:
        lines.append(i18n.t(lang, "map_mine"))
    return "\n".join(lines)


# ---------- карта за сутки: сколько часов была тревога ----------
# (до скольких часов, цвет); последний — «больше»
HOURS = ((1, (255, 230, 150)), (3, (252, 184, 86)), (6, (240, 124, 50)),
         (12, (210, 50, 40)), (None, (120, 16, 28)))


class History(NamedTuple):
    oblasts: dict[str, float]    # {область: секунд тревоги на всю область}
    areas: dict[int, float]      # {громада: секунд тревоги в ней, вместе с тревогами на всю область}


def history(rows, since: float, until: float) -> History:
    """Сколько длилась тревога за [since, until] в каждой области (на всю область) и
    громаде (её собственные, её района и всей области; пересечения склеиваются).
    rows — (тревога, начало, конец или None) из журнала alert_log. Не найденные
    на карте места не считаем; район без точной громады — весь район (как на /map)."""
    from .digest import union
    names = {_key(n): n for n in geometry()["oblasts"]}
    whole: dict[str, list] = {}
    local: dict[int, list] = {}
    found: dict[tuple, list[int]] = {}
    for a, s, e in rows:
        s, e = max(s, since), min(until if e is None else e, until)
        if e <= s:
            continue
        ob = names.get(_key(a.get("location_oblast"))) or names.get(_key(a.get("location_title")))
        if not ob:
            continue
        if alerts.is_whole_oblast(a):
            whole.setdefault(ob, []).append((s, e))
            continue
        k = tuple(a.get(f) for f in ("location_oblast", "location_raion", "location_title",
                                     "location_type"))
        if k not in found:
            found[k] = locate(a).items
        for i in found[k]:
            local.setdefault(i, []).append((s, e))

    def total(spans):
        return sum(e - s for s, e in union(spans))

    hs = hromadas()
    return History({ob: total(sp) for ob, sp in whole.items()},
                   {i: total(sp + whole.get(names.get(_key(hs[i].oblast)), []))
                    for i, sp in local.items()})


def hours_color(sec: float):
    if sec <= 0:
        return NONE
    for limit, color in HOURS:
        if limit is None or sec < limit * 3600:
            return color
    return HOURS[-1][1]


def render_history(hist: History, mine=(), lang: str | None = None, period: str = "") -> bytes:
    """PNG: цвет области/громады — сколько часов за сутки была тревога; period —
    «03.12 15:10 – 04.12 15:10» в заголовке."""
    fills = {name: hours_color(hist.oblasts.get(name, 0)) for name in geometry()["oblasts"]}
    hfills = sorted(((i, hours_color(sec)) for i, sec in hist.areas.items()),
                    key=lambda x: hist.areas[x[0]])     # длинные — поверх коротких
    legend = [(c, i18n.t(lang, f"hist_lg_{n}")) for n, (_, c) in enumerate(HOURS)]
    legend.append((NONE, i18n.t(lang, "hist_lg_none")))
    return _draw(fills, hfills, mine, lang, legend, i18n.t(lang, "hist_asof", x=period))


def history_caption(rows, since: float, until: float, mine=(), raion: str | None = None,
                    lang: str | None = None, period: str = "", log_from: str = "") -> str:
    """Подпись к карте за сутки: где тревога была дольше всего и что в областях чата.
    log_from — с какого момента ведётся журнал, если позже начала суток («04.12 09:00»)."""
    from . import digest
    lines = [i18n.t(lang, "hist_title", x=period)]
    top = []
    for ob in geometry()["oblasts"]:
        n, sec = digest.oblast_stats(rows, ob, None, since, until)
        if n:
            top.append((sec, ob))
    top.sort(reverse=True)
    if not top:
        lines.append(i18n.t(lang, "hist_none"))
    else:
        lines.append(i18n.t(lang, "hist_top", x=", ".join(
            f"{_short(ob, lang)} {digest.fmt_duration(sec, lang)}" for sec, ob in top[:5])))
    if mine:
        lines.append("")
        lines.append(i18n.t(lang, "hist_mine"))
        lines += digest.stats_lines(rows, list(mine), raion, since, until, lang, by_type=True)
    if log_from:
        lines.append("")
        lines.append(i18n.t(lang, "stats_since", x=log_from))
    return "\n".join(lines)
