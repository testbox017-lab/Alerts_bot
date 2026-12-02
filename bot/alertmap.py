"""Карта тревог: картинка Украины, области закрашены по текущим тревогам.

Рисуется на сервере из последнего снимка тревог (alerts_loop) — без новых
запросов к API. Контуры областей — bot/geo/ukraine.json (Natural Earth,
готовит tools/make_map_data.py). Нужен только Pillow.

🔴 красная — тревога на всю область, 🟡 жёлтая — только в части области
(район или громада), серая — тревоги нет. Области чата обведены синим.
"""
import io
import json
from functools import lru_cache
from pathlib import Path

from . import alerts, i18n

DATA = Path(__file__).resolve().parent / "geo" / "ukraine.json"
SS = 2            # рисуем в 2 раза крупнее и уменьшаем — сглаженные края
PAD = 20          # поля, пикс.

BG = (255, 255, 255)
NONE = (222, 226, 231)
WHOLE = (229, 57, 53)
PART = (247, 181, 0)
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


def _key(name: str | None) -> str:
    return alerts._norm(name).replace("’", "'").replace("ʼ", "'")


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


def render(states: dict[str, str], mine=(), lang: str | None = None) -> bytes:
    """PNG карты. states — из oblast_states(), mine — области чата (обводка)."""
    from PIL import Image, ImageDraw

    g = geometry()
    w, h = g["width"] + 2 * PAD, g["height"] + 2 * PAD
    img = Image.new("RGB", (w * SS, h * SS), BG)
    d = ImageDraw.Draw(img)

    def px(poly):
        return [((x + PAD) * SS, (y + PAD) * SS) for x, y in poly]

    colors = {"whole": WHOLE, "part": PART}
    # Київ рисуем поверх области; Севастополь — поверх Криму
    order = sorted(g["oblasts"], key=lambda n: n.startswith("м. "))
    for name in order:
        for poly in g["oblasts"][name]:
            d.polygon(px(poly), fill=colors.get(states.get(name), NONE),
                      outline=BORDER, width=2 * SS)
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
