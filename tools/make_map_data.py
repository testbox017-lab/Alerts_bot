"""Готовит контуры областей для карты тревог (bot/geo/ukraine.json).

Источник — Natural Earth, admin-1 10m (public domain):
https://github.com/nvkelso/natural-earth-vector (geojson/ne_10m_admin_1_states_provinces.geojson).
Крым и Севастополь берутся по коду ISO (UA-43, UA-40) — как часть Украины.

Координаты переводятся в пиксели (равнопромежуточная проекция, сжатие по
долготе cos 48.5°), упрощаются (Дуглас — Пекер) и округляются до целых —
файл получается маленьким, а боту при рисовании не нужны ни numpy, ни shapely.

    python -m tools.make_map_data путь/к/ne_10m_admin_1_states_provinces.geojson
"""
import json
import math
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "bot" / "geo" / "ukraine.json"
WIDTH = 1000          # ширина карты в пикселях (без полей)
TOLERANCE = 1.2       # допуск упрощения, пикс.
MIN_AREA = 40         # мелкие острова (пикс.²) выбрасываем

ISO = {
    "UA-05": "Вінницька область", "UA-07": "Волинська область",
    "UA-12": "Дніпропетровська область", "UA-14": "Донецька область",
    "UA-18": "Житомирська область", "UA-21": "Закарпатська область",
    "UA-23": "Запорізька область", "UA-26": "Івано-Франківська область",
    "UA-30": "м. Київ", "UA-32": "Київська область",
    "UA-35": "Кіровоградська область", "UA-09": "Луганська область",
    "UA-46": "Львівська область", "UA-48": "Миколаївська область",
    "UA-51": "Одеська область", "UA-53": "Полтавська область",
    "UA-56": "Рівненська область", "UA-59": "Сумська область",
    "UA-61": "Тернопільська область", "UA-63": "Харківська область",
    "UA-65": "Херсонська область", "UA-68": "Хмельницька область",
    "UA-71": "Черкаська область", "UA-77": "Чернівецька область",
    "UA-74": "Чернігівська область", "UA-43": "Автономна Республіка Крим",
    "UA-40": "м. Севастополь",
}
K = math.cos(math.radians(48.5))


def _dp(pts, tol):
    """Упрощение ломаной (Дуглас — Пекер), итеративно."""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        n = math.hypot(dx, dy) or 1e-9
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            x, y = pts[i]
            d = abs(dy * (x - x1) - dx * (y - y1)) / n if (dx or dy) else math.hypot(x - x1, y - y1)
            if d > best:
                best, idx = d, i
        if idx > 0 and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def _area(pts):
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def main(src: str):
    feats = [f for f in json.load(open(src, encoding="utf-8"))["features"]
             if f["properties"].get("iso_3166_2") in ISO]
    assert len(feats) == len(ISO), f"нашлось {len(feats)} областей из {len(ISO)}"
    rings = {}
    for f in feats:
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        rings[ISO[f["properties"]["iso_3166_2"]]] = [p[0] for p in polys]   # только внешние контуры
    xs = [x * K for rs in rings.values() for r in rs for x, _ in r]
    ys = [y for rs in rings.values() for r in rs for _, y in r]
    x0, y1 = min(xs), max(ys)
    scale = WIDTH / (max(xs) - x0)
    out = {}
    for name, rs in rings.items():
        polys = []
        for r in rs:
            pts = [((x * K - x0) * scale, (y1 - y) * scale) for x, y in r]
            if _area(pts) < MIN_AREA and polys:
                continue
            pts = _dp(pts, TOLERANCE if name not in ("м. Київ", "м. Севастополь") else 0.5)
            pts = [[round(x), round(y)] for x, y in pts]
            if len(pts) >= 3:
                polys.append(pts)
        out[name] = polys
    height = round((y1 - min(ys)) * scale)
    data = {"width": WIDTH, "height": height,
            "source": "Natural Earth admin-1 10m (public domain)", "oblasts": out}
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = sum(len(p) for ps in out.values() for p in ps)
    print(f"{OUT}: {len(out)} областей, {n} точек, {OUT.stat().st_size // 1024} КБ, {WIDTH}x{height}")


if __name__ == "__main__":
    main(sys.argv[1])
