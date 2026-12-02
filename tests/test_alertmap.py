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
