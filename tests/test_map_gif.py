"""Анимация карты тревог за сутки (GIF), без сети."""

import asyncio
import io
from types import SimpleNamespace

from PIL import Image

from bot import alertmap, main
from bot.db import DB

OD, KH = "Одеська область", "Харківська область"
H = 3600


def oblast(name):
    return {"location_title": name, "location_oblast": name, "location_type": "oblast",
            "alert_type": "air_raid"}


def test_frame_times_and_active_at():
    since, until = 10 * H + 600, 13 * H + 300
    assert alertmap.frame_times(since, until) == [11 * H, 12 * H, 13 * H, until]
    rows = [(oblast(OD), 0, 11 * H), (oblast(KH), 11 * H, None)]
    assert [a["location_title"] for a in alertmap.active_at(rows, 10 * H)] == [OD]
    assert [a["location_title"] for a in alertmap.active_at(rows, 11 * H)] == [KH]   # конец не включаем


def test_animate_frames_and_legend_colors():
    raion = dict(oblast(KH), location_title="Харківський район", location_type="raion",
                 location_raion="Харківський район")
    rows = [(oblast(OD), 0, 2 * H), (raion, H, None)]
    gif = alertmap.animate(rows, 0, 3 * H, [OD], None, lambda t: str(int(t // H)))
    im = Image.open(io.BytesIO(gif))
    assert im.format == "GIF" and im.n_frames == 3        # 1:00, 2:00, 3:00 (= сейчас)
    im.seek(1)
    colors = {c for _, c in im.convert("RGB").getcolors(1 << 16)}
    assert alertmap.WHOLE in colors and alertmap.PART in colors   # жёлтый не слился с красным


def test_send_history_gif_cached(monkeypatch):
    db = DB(":memory:")
    monkeypatch.setattr(main, "db", db, raising=False)
    db.ensure(1, "t")
    db.update(1, oblast=OD)
    sent, calls = [], []
    real = alertmap.animate

    def counting(*a, **kw):
        calls.append(1)
        return real(*a, **kw)

    async def send_animation(chat_id, f, caption, message_thread_id, reply_markup):
        sent.append((chat_id, len(f.data), caption))
    monkeypatch.setattr(alertmap, "animate", counting)
    monkeypatch.setattr(main, "bot", SimpleNamespace(send_animation=send_animation), raising=False)
    main._gif_cache.clear()
    asyncio.run(main.send_history_gif(1, db.get(1)))
    asyncio.run(main.send_history_gif(1, db.get(1)))
    assert len(sent) == 2 and sent[0][2].startswith("🎞 Тривоги за добу по годинах")
    assert len(calls) == 1                                  # второй раз — из кэша
    for k, (made, gif) in list(main._gif_cache.items()):    # кэш старше 2 мин — рисуем заново
        main._gif_cache[k] = (made - main.GIF_CACHE_SECONDS, gif)
    asyncio.run(main.send_history_gif(1, db.get(1)))
    assert len(calls) == 2
