import asyncio
from types import SimpleNamespace

from bot import main, places
from bot.alerts import matches
from bot.db import DB
from bot.regions import OBLASTS
from bot.ukrainealarm import parse_regions

CH = "Чернігівська область"
KY = "Київська область"


def a(title, typ, raion=None, oblast=CH):
    return {"location_title": title, "location_type": typ, "location_oblast": oblast,
            "location_raion": raion, "alert_type": "air_raid"}


OBL = a(CH, "oblast")
NIZH = a("Ніжинський район", "raion", "Ніжинський район")
BAKH = a("Бахмацька територіальна громада", "hromada", "Ніжинський район")
NOSIV = a("Носівська територіальна громада", "hromada", "Ніжинський район")
KOR = a("Корюківський район", "raion", "Корюківський район")
BUCHA = a("Бучанський район", "raion", "Бучанський район", KY)


def test_scoped_raion_and_hromada():
    whole = places.toggle(None, CH, "Ніжинський район")
    assert whole == "Чернігівська область/Ніжинський район"
    assert all(matches(x, CH, whole) for x in (OBL, NIZH, BAKH, NOSIV))
    assert not matches(KOR, CH, whole)
    one = places.toggle(None, CH, "Ніжинський район", "Бахмацька територіальна громада")
    assert matches(BAKH, CH, one) and matches(OBL, CH, one)
    assert matches(NIZH, CH, one)          # тревога на весь район, где громада
    assert not matches(NOSIV, CH, one) and not matches(KOR, CH, one)
    assert places.toggle(one, CH, "Ніжинський район", "Бахмацька територіальна громада") is None


def test_filter_only_for_its_oblast():
    obs = f"{CH},{KY}"
    f = places.toggle(None, CH, "Ніжинський район")
    assert matches(BUCHA, obs, f)          # в Київській нічого не вибрано — все тривоги
    assert not matches(KOR, obs, f)
    # ручной фильтр по-прежнему действует на все области
    assert not matches(BUCHA, obs, "Ніжинський")
    mixed = places.dump(places.parse(f) + [places.Entry(None, "Бучанський")])
    assert matches(BUCHA, obs, mixed) and matches(NIZH, obs, mixed) and not matches(KOR, obs, mixed)


def test_stem_word_start_and_apostrophes():
    assert places.stem("Бахмацька територіальна громада") == "бахмацька"
    assert places.stem("м. Харків та Харківська територіальна громада") == "харків та харківська"
    f = places.toggle(None, CH, "Ніжинський район", "Іванівська територіальна громада")
    assert not matches(a("Новоіванівська територіальна громада", "hromada", "Ніжинський район"), CH, f)
    g = places.toggle(None, CH, "Ніжинський район", "Мʼякишівська громада")
    assert matches(a("М'якишівська територіальна громада", "hromada", "Ніжинський район"), CH, g)


def test_keep_and_clear_oblast():
    f = places.toggle(None, CH, "Ніжинський район")
    f = places.toggle(f, KY, "Бучанський район")
    f = places.dump(places.parse(f) + [places.Entry(None, "Бахмацька")])
    assert places.keep_oblasts(f, [KY]) == f"{KY}/Бучанський район,Бахмацька"
    assert places.clear_oblast(f, KY) == f"{CH}/Ніжинський район,Бахмацька"
    assert places.describe(f, [CH, KY], "uk") == \
        "Чернігівська обл.: Ніжинський район; Київська обл.: Бучанський район; вручну: Бахмацька"


TREE = {"states": [
    {"regionId": "25", "regionName": CH, "regionType": "State", "regionChildIds": [
        {"regionId": "140", "regionName": "Ніжинський район", "regionType": "District", "regionChildIds": [
            {"regionId": "2", "regionName": "Носівська територіальна громада", "regionType": "Community"},
            {"regionId": "1", "regionName": "Бахмацька територіальна громада", "regionType": "Community"}]},
        {"regionId": "141", "regionName": "Корюківський район", "regionType": "District",
         "regionChildIds": []}]},
    {"regionId": "31", "regionName": "м. Київ", "regionType": "State", "regionChildIds": []}]}


def test_build_tree():
    tree = places.build_tree(parse_regions(TREE), OBLASTS)
    assert tree[CH] == {"Ніжинський район": ["Бахмацька територіальна громада",
                                              "Носівська територіальна громада"],
                        "Корюківський район": []}
    assert places.raion_list(tree, CH) == ["Корюківський район", "Ніжинський район"]
    assert places.raion_list(tree, "м. Київ") == []


def test_screens(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=CH)
    tree = places.build_tree(parse_regions(TREE), OBLASTS)
    oi = OBLASTS.index(CH)
    text, mk = main.raion_oblast(main.db.get(1), tree, oi)
    labels = [b.text for row in mk.inline_keyboard for b in row]
    assert labels == ["Корюківський район", "Ніжинський район", "⬅️ Назад"]
    main.db.update(1, raion=places.toggle(None, CH, "Ніжинський район", "Бахмацька територіальна громада"))
    sub = main.db.get(1)
    _, mk = main.raion_oblast(sub, tree, oi)
    assert mk.inline_keyboard[1][0].text == "🔹 Ніжинський район (1)"
    _, mk = main.raion_hromadas(sub, tree, oi, 1, 0)
    labels = [b.text for row in mk.inline_keyboard for b in row]
    assert labels == ["▫️ Весь район", "✅ Бахмацька", "Носівська", "⬅️ Назад"]
    assert all(len(b.callback_data) <= 64 for row in mk.inline_keyboard for b in row)
    assert "Бахмацька громада" in main.describe(sub)


class FakeCb:
    def __init__(self, data):
        self.data = data
        self.from_user = SimpleNamespace(id=7)
        self.edits, self.answers = [], []
        chat = SimpleNamespace(id=1, type="private")

        async def edit_text(text, reply_markup=None):
            self.edits.append((text, reply_markup))
        self.message = SimpleNamespace(chat=chat, edit_text=edit_text)

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)


def test_callback_flow(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    tree = places.build_tree(parse_regions(TREE), OBLASTS)

    async def fake_tree():
        return tree
    monkeypatch.setattr(main, "region_tree", fake_tree)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=f"{CH},{KY}")
    oi = OBLASTS.index(CH)

    def press(data):
        c = FakeCb(data)
        asyncio.run(main.cb_raion(c))
        return c

    c = press("rn:home")
    assert [b.text for row in c.edits[0][1].inline_keyboard for b in row] == \
        ["Чернігівська: вся область", "Київська: вся область", "✏️ Змінити області", "Готово ✔️"]
    press(f"rn:h:{oi}:1:0:0")                       # Бахмацька
    assert main.db.get(1).raion == f"{CH}/Ніжинський район/Бахмацька територіальна громада"
    c = press("rn:home")
    assert c.edits[0][1].inline_keyboard[0][0].text == "Чернігівська: Бахмацька громада"
    press(f"rn:t:{oi}:1:0")                         # весь район вместо отдельных громад
    assert main.db.get(1).raion == f"{CH}/Ніжинський район"
    c = press(f"rn:h:{oi}:1:1:0")                   # громада при выбранном районе — подсказка
    assert c.answers == [main.T(None, "rn_whole_selected")]
    press(f"rn:c:{oi}")
    assert main.db.get(1).raion is None
    c = press(f"rn:r:{oi}:9:0")                     # устаревший индекс — назад к районам
    assert "Ніжинський район" in [b.text for row in c.edits[0][1].inline_keyboard for b in row]


def test_settings_single_button_for_oblasts_and_raions(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=CH)
    datas = [b.callback_data for row in main.settings_kb().inline_keyboard for b in row]
    assert "set:ob" in datas and "set:rn" not in datas
    c = FakeCb("rn:ob")                              # ✏️ Змінити області
    asyncio.run(main.cb_raion(c))
    mk = c.edits[0][1]
    assert mk.inline_keyboard[-1][0].callback_data == "obd:s"
    c = FakeCb("obd:s")                              # Готово — назад к областям и районам
    asyncio.run(main.cb_oblast_done(c))
    assert c.edits[0][1].inline_keyboard[0][0].text == "Чернігівська: вся область"
