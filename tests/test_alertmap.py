from bot import alertmap
from bot.regions import OBLASTS


def A(title, oblast, typ="raion"):
    return {"location_title": title, "location_oblast": oblast, "location_type": typ,
            "alert_type": "air_raid"}


def test_geometry_has_all_oblasts():
    names = set(alertmap.geometry()["oblasts"])
    assert set(OBLASTS) <= names
    assert "м. Севастополь" in names


def test_states_whole_beats_part():
    items = [A("Ніжинський район", "Чернігівська область"),
             A("Чернігівська область", "Чернігівська область", "oblast"),
             A("Нікопольська територіальна громада", "Дніпропетровська область", "hromada"),
             A("м. Київ", "м. Київ", "city"),
             A("Щось", "Невідома область")]
    st = alertmap.oblast_states(items)
    assert st == {"Чернігівська область": "whole", "Дніпропетровська область": "part",
                  "м. Київ": "whole"}


def test_states_normalized_names():
    st = alertmap.oblast_states([A("Київська  область", "Київська область", "oblast")])
    assert st == {"Київська область": "whole"}


def test_render_png():
    png = alertmap.render({"Харківська область": "whole", "Сумська область": "part"},
                          ["Чернігівська область"], "ru")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image
    import io
    img = Image.open(io.BytesIO(png))
    g = alertmap.geometry()
    assert img.size == (g["width"] + 2 * alertmap.PAD, g["height"] + 2 * alertmap.PAD)


def test_caption():
    st = {"Харківська область": "whole", "Сумська область": "whole", "Одеська область": "part"}
    uk = alertmap.caption(st, ["Одеська область"], "uk", "21:40")
    assert "21:40" in uk and "(2): Сумська, Харківська" in uk and "(1): Одеська" in uk
    assert "синім" in uk
    ru = alertmap.caption({}, [], "ru", "08:00")
    assert "Тревог нет нигде" in ru and "синим" not in ru
    assert "Крым" in alertmap.caption({"Автономна Республіка Крим": "whole"}, [], "ru")


def H(title, oblast, typ, raion=None):
    return {"location_title": title, "location_oblast": oblast, "location_type": typ,
            "location_raion": raion, "alert_type": "air_raid"}


def test_hromadas_loaded():
    hs = alertmap.hromadas()
    assert len(hs) > 1400
    raions = {(h.oblast, h.raion) for h in hs}
    assert ("Чернігівська область", "Ніжинський район") in raions
    assert len(raions) > 120


def test_find_area_raion_and_hromada():
    hs = alertmap.hromadas()
    r = alertmap.find_area(H("Ніжинський район", "Чернігівська область", "raion"))
    assert len(r) > 5 and all(hs[i].raion == "Ніжинський район" for i in r)
    b = alertmap.find_area(H("Бахмацька територіальна громада", "Чернігівська область",
                             "hromada", "Ніжинський район"))
    assert len(b) == 1 and hs[b[0]].name.startswith("Бахмацьк")
    z = alertmap.find_area(H("м. Запоріжжя та Запорізька територіальна громада",
                             "Запорізька область", "city"))
    assert len(z) == 1 and hs[z[0]].name.startswith("Запорізьк")
    assert alertmap.find_area(H("Чернігівська область", "Чернігівська область", "oblast")) == []
    assert alertmap.find_area(H("Вигадана громада", "Львівська область", "hromada")) == []


def test_analyze():
    p = alertmap.analyze([H("Ніжинський район", "Чернігівська область", "raion"),
                          H("Вигадана громада", "Львівська область", "hromada"),
                          H("Бучанський район", "Київська область", "raion"),
                          H("Київська область", "Київська область", "oblast")])
    assert p.states == {"Чернігівська область": "part", "Львівська область": "part",
                        "Київська область": "whole"}
    assert p.loose == {"Львівська область"}
    hs = alertmap.hromadas()
    assert p.areas and all(hs[i].oblast == "Чернігівська область" for i in p.areas)
    png = alertmap.render(p.states, [], "uk", p.areas, p.loose)
    assert png[:4] == b"\x89PNG"


def test_same_name_hromadas_city_vs_village():
    # в Нікопольському районі дві «Покровські»: міська (м. Покров) і сільська
    hs = alertmap.hromadas()
    city = alertmap.find_area(H("м. Покров та Покровська територіальна громада",
                                "Дніпропетровська область", "hromada", "Нікопольський район"))
    vil = alertmap.find_area(H("Покровська територіальна громада",
                               "Дніпропетровська область", "hromada", "Нікопольський район"))
    assert len(city) == 1 and len(vil) == 1 and city != vil
    assert hs[city[0]].city and not hs[vil[0]].city


def test_renamed_hyphen_and_typos():
    hs = alertmap.hromadas()
    cases = [("м. Новомосковськ та Новомосковська територіальна громада", "Дніпропетровська область",
              "Новомосковський район", "Самарівська"),
             ("Русько-Полянська територіальна громада", "Черкаська область", "Черкаський район",
              "Руськополянська"),
             ("Карапачівська територіальна громада", "Чернівецька область", "Чернівецький район",
              "Карапчівська"),
             ("Жданівська територіальна громада", "Вінницька область", "Хмільницький район",
              "Війтівецька (Жданівська)")]
    for title, ob, raion, want in cases:
        r = alertmap.find_area(H(title, ob, "hromada", raion))
        assert len(r) == 1 and hs[r[0]].name == want, title
    r = alertmap.find_area(H("Червоноградський район", "Львівська область", "raion"))
    assert r and all(hs[i].raion == "Шептицький район" for i in r)


def test_unknown_hromada_falls_back_to_raion():
    hs = alertmap.hromadas()
    f = alertmap.locate(H("Вигадана громада", "Харківська область", "hromada", "Чугуївський район"))
    assert not f.exact and len(f.items) > 3 and all(hs[i].raion == "Чугуївський район" for i in f.items)
    # две одноимённые в одном районе, источник не различает — обе, приблизительно
    f = alertmap.locate(H("Миколаївська територіальна громада", "Сумська область", "hromada",
                          "Сумський район"))
    assert not f.exact and len(f.items) == 2
    p = alertmap.analyze([H("Вигадана громада", "Харківська область", "hromada", "Чугуївський район"),
                          H("Вигадана громада", "Львівська область", "hromada")])
    assert p.loose == {"Львівська область"} and p.approx and not p.areas
    png = alertmap.render(p.states, ["Харківська область"], "ru", p.areas, p.loose, p.approx)
    assert png[:4] == b"\x89PNG"


def test_render_with_time():
    a = alertmap.render({}, [], "uk", when="03.12.2026 09:08")
    b = alertmap.render({}, [], "uk")
    assert a[:4] == b"\x89PNG" and a != b


def test_history_hours_and_overlaps():
    h = 3600
    rows = [
        (A("Харківська область", "Харківська область", "oblast"), 0, 2 * h),
        (A("Харківська область", "Харківська область", "oblast"), h, 3 * h),      # пересечение
        (H("Ніжинський район", "Чернігівська область", "raion"), -5 * h, h / 2),   # начало до суток
        (H("Бахмацька територіальна громада", "Чернігівська область", "hromada",
           "Ніжинський район"), 0, None),                                       # идёт до сих пор
        (A("Щось", "Невідома область"), 0, h),
    ]
    hist = alertmap.history(rows, 0, 10 * h)
    assert hist.oblasts == {"Харківська область": 3 * h}
    hs = alertmap.hromadas()
    nizhyn = [i for i, x in enumerate(hs) if x.raion.startswith("Ніжин")]
    bakh = [i for i in nizhyn if hs[i].name.startswith("Бахмац")]
    assert len(bakh) == 1 and set(hist.areas) == set(nizhyn)
    assert hist.areas[bakh[0]] == 10 * h          # район 0–0,5 ч и громада 0–10 ч склеены
    other = next(i for i in nizhyn if i != bakh[0])
    assert hist.areas[other] == h / 2
    assert alertmap.hours_color(0) == alertmap.NONE
    assert alertmap.hours_color(h / 2) == alertmap.HOURS[0][1]
    assert alertmap.hours_color(13 * h) == alertmap.HOURS[-1][1]


def test_history_whole_oblast_counts_in_hromadas():
    h = 3600
    rows = [(A("Чернігівська область", "Чернігівська область", "oblast"), 0, 2 * h),
            (H("Ніжинський район", "Чернігівська область", "raion"), h, 4 * h)]
    hist = alertmap.history(rows, 0, 10 * h)
    assert set(hist.areas.values()) == {4 * h}


def test_render_history_and_caption():
    h = 3600
    rows = [(A("Харківська область", "Харківська область", "oblast"), 0, 5 * h),
            (A("Сумська область", "Сумська область", "oblast"), 0, h)]
    hist = alertmap.history(rows, 0, 24 * h)
    png = alertmap.render_history(hist, ["Чернігівська область"], "uk", "03.12 15:00 – 04.12 15:00")
    assert png[:4] == b"\x89PNG"
    uk = alertmap.history_caption(rows, 0, 24 * h, ["Чернігівська область"], None, "uk",
                                  "03.12 15:00 – 04.12 15:00", "04.12 09:00")
    assert "Найдовше: Харківська 5 год, Сумська 1 год" in uk
    assert "Ваші області:" in uk and "04.12 09:00" in uk
    ru = alertmap.history_caption([], 0, 24 * h, [], None, "ru", "x")
    assert "За сутки тревог не было" in ru and "Ваши" not in ru
