"""Карта тревог: картинка Украины, области закрашены по текущим тревогам.

Рисуется на сервере из последнего снимка тревог (alerts_loop) — без новых
запросов к API. Контуры областей — bot/geo/ukraine.json (Natural Earth),
громад с районами — bot/geo/hromadas.json.gz (KSE Loc Data Hub); оба файла
готовит tools/make_map_data.py. Нужен только Pillow.

🔴 красная область — тревога на всю область; 🟡 жёлтым закрашены районы и
громады, где тревога только в части области; серая — тревоги нет. Если район
или громаду не удалось найти на карте, область светло-жёлтая целиком.
Области чата обведены синим.
"""
import gzip
import io
import json
from typing import NamedTuple
from functools import lru_cache
from pathlib import Path

from . import alerts, i18n, places

DATA = Path(__file__).resolve().parent / "geo" / "ukraine.json"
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


@lru_cache(maxsize=1)
def hromadas() -> list[Hromada]:
    """Громады с районом и контурами (в пикселях карты, как в geometry())."""
    try:
        data = json.loads(gzip.decompress(HROMADAS.read_bytes()))
    except OSError:
        return []
    k = data["scale"]
    return [Hromada(h["o"], h["r"], h["n"], [[(x / k, y / k) for x, y in p] for p in h["p"]])
            for h in data["hromadas"]]


@lru_cache(maxsize=1)
def _by_oblast() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for i, h in enumerate(hromadas()):
        out.setdefault(_key(h.oblast), []).append(i)
    return out


def _key(name: str | None) -> str:
    return alerts._norm(name).replace("’", "'").replace("ʼ", "'")


def _stem(name: str | None) -> str:
    return places.stem(name or "").lower()


def find_area(a: dict) -> list[int]:
    """Громады (индексы в hromadas()), которые покрывает тревога на район или громаду.
    Пустой список — не нашли (или тревога на всю область)."""
    if alerts.is_whole_oblast(a):
        return []
    hs = hromadas()
    cands = _by_oblast().get(_key(a.get("location_oblast")), [])
    title = a.get("location_title") or ""
    st = _stem(title)
    if not st or not cands:
        return []
    if a.get("location_type") == "raion" or title.lower().endswith(" район"):
        return [i for i in cands if _stem(hs[i].raion) == st]
    # громада: точное совпадение основы, иначе основа громады в названии
    # («м. Харків та Харківська територіальна громада»), иначе название — начало
    # основы («м. Чернігів» → «Чернігівська»)
    for test in (lambda n: n == st,
                 lambda n: places._has(n, title),
                 lambda n: len(st) >= 4 and n.startswith(st)):
        found = [i for i in cands if test(_stem(hs[i].name))]
        if len(found) > 1 and a.get("location_raion"):
            rs = _stem(a["location_raion"])
            found = [i for i in found if _stem(hs[i].raion) == rs] or found
        if len(found) == 1:
            return found
        if found:   # несколько одноимённых — не угадываем
            return []
    return []


class Picture(NamedTuple):
    states: dict[str, str]     # {область: "whole" | "part"}
    areas: frozenset[int]      # громады под тревогой (части областей)
    loose: frozenset[str]      # области с тревогой в части, место которой не нашли


def analyze(items) -> Picture:
    items = list(items)
    states = oblast_states(items)
    names = {_key(n): n for n in geometry()["oblasts"]}
    areas: set[int] = set()
    loose: set[str] = set()
    for a in items:
        if alerts.is_whole_oblast(a):
            continue
        ob = names.get(_key(a.get("location_oblast")))
        if not ob or states.get(ob) == "whole":
            continue
        found = find_area(a)
        if found:
            areas.update(found)
        else:
            loose.add(ob)
    return Picture(states, frozenset(areas), frozenset(loose))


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


def _font(size: int):
    from PIL import ImageFont
    for path in FONTS:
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
           areas=frozenset(), loose=None) -> bytes:
    """PNG карты. states, areas, loose — из analyze() (без areas/loose области
    с тревогой в части закрашиваются целиком), mine — области чата (обводка)."""
    from PIL import Image, ImageDraw

    g = geometry()
    w, h = g["width"] + 2 * PAD, g["height"] + 2 * PAD
    img = Image.new("RGB", (w * SS, h * SS), BG)
    d = ImageDraw.Draw(img)

    def px(poly):
        return [((x + PAD) * SS, (y + PAD) * SS) for x, y in poly]

    def color(name):
        st = states.get(name)
        if st == "whole":
            return WHOLE
        if st == "part":
            if loose is None:
                return PART
            return PART_LIGHT if name in loose else NONE
        return NONE

    # Київ рисуем поверх области; Севастополь — поверх Криму
    order = sorted(g["oblasts"], key=lambda n: n.startswith("м. "))
    for name in order:
        for poly in g["oblasts"][name]:
            d.polygon(px(poly), fill=color(name))
    hs = hromadas()
    for i in areas:
        for poly in hs[i].polys:
            d.polygon(px(poly), fill=PART, outline=PART, width=SS)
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
            fill = TEXT_ON_RED if states.get(name) == "whole" else TEXT
            d.text((x, y), _short(name, lang), font=font, fill=fill, anchor="mm")

    img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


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
