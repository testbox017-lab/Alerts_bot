"""API для Android-приложения и привязка телефонов (/app): без сети, на aiohttp TestClient."""

import asyncio
from datetime import datetime

from aiohttp.test_utils import TestClient, TestServer

from bot import api, applink, main
from bot.config import TZ
from bot.db import DB

CH = "Чернігівська область"
KY = "Київська область"
ALERTS = {
    "a": {"location_title": CH, "location_oblast": CH, "location_type": "oblast",
          "alert_type": "air_raid", "started_at": "2026-12-18T05:00:00Z"},
    "b": {"location_title": KY, "location_oblast": KY, "location_type": "oblast",
          "alert_type": "air_raid"},
}
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=TZ)


def make_db():
    db = DB(":memory:")
    db.ensure(-1, "Сім'я")
    db.update(-1, oblast=CH, power="chernihiv", queue="chernihiv:1.1")
    db.sched_put("chernihiv", "1.1", "2026-12-18", [["09:00", "12:00"], ["18:00", "21:00"]])
    db.sched_put("chernihiv", "1.1", "2026-12-19", [["00:00", "03:00"]])
    db.commit()
    db.ensure(-2, "Інший чат")
    db.update(-2, oblast=KY)
    return db


def make_deps(db, fail_alerts=False):
    async def cur():
        if fail_alerts:
            raise RuntimeError("down")
        return ALERTS

    async def png(*_):
        return b"\x89PNG fake"

    return api.Deps(db=db, current_alerts=cur, source_name=lambda lang: "alerts.in.ua",
                    schedule_text=lambda sub: "графік", stats_text=lambda sub, d: f"stats {d}",
                    describe=lambda sub: "налаштування", map_png=png, map24_png=png,
                    power_name=lambda s: "Чернігівобленерго",
                    power_oblast=lambda s, lang: CH, version="abc123", now=lambda: NOW)


def add_device(db, chat_id=-1, name="Телефон"):
    token = applink.new_token()
    db.app_add(chat_id, name, applink.token_hash(token), 1.0)
    return token


def call(deps, path, token=None, times=1):
    async def go():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        try:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            for _ in range(times):
                r = await client.get(path, headers=headers)
                body = await (r.json() if r.content_type == "application/json" else r.read())
            return r.status, r.content_type, body
        finally:
            await client.close()
    return asyncio.run(go())


# ---------- applink ----------

def test_token_and_hash():
    t = applink.new_token()
    assert len(t) >= 43 and t != applink.new_token()
    assert applink.token_hash(t) == applink.token_hash(t) and len(applink.token_hash(t)) == 64


def test_clean_name():
    assert applink.clean_name("  Мій   телефон ") == "Мій телефон"
    assert applink.clean_name("Pixel-9.Pro") == "Pixel-9.Pro"
    assert applink.clean_name("") is None
    assert applink.clean_name("x" * 33) is None
    assert applink.clean_name("<script>") is None


def test_link_uri_and_qr():
    assert applink.link_uri("TOK") == "alertsvitlo://link?t=TOK"
    uri = applink.link_uri("TOK", "http://ovh.tailnet.ts.net:8081")
    assert uri.startswith("alertsvitlo://link?t=TOK&u=http%3A%2F%2Fovh")
    assert applink.qr_png(uri).startswith(b"\x89PNG")


def test_kind_of():
    assert applink.kind_of("✅ Відбій: Чернігівська область") == "clear"
    assert applink.kind_of("🔌 Через 30 хв (18:00) вимкнуть світло") == "power"
    assert applink.kind_of("💡 Через 15 хв мають дати світло") == "power"
    assert applink.kind_of("📋 Графік черги 1.1 оновлено") == "schedule"
    assert applink.kind_of("☀️ Доброго ранку!") == "report"
    assert applink.kind_of("🚨 Повітряна тривога: 🔴 Чернігівська область") == "alert"
    assert applink.kind_of("щось без значка") == "alert"   # без пометки — тревога


# ---------- база ----------

def test_db_devices_replace_revoke_delete():
    db = make_db()
    add_device(db, name="Телефон")
    t2 = add_device(db, name="Телефон")          # тот же телефон, новый QR — старый код не действует
    devs = db.app_devices(-1)
    assert len(devs) == 1 and db.app_by_hash(applink.token_hash(t2))["chat_id"] == -1
    assert db.app_chats() == {-1}
    assert db.app_revoke(-1, "Телефон") and not db.app_revoke(-1, "Телефон")
    add_device(db)
    db.app_msg_put(-1, 1.0, "alert", "x", 10)
    db.delete(-1)                                  # бота выгнали из чата — телефоны тоже отключены
    assert db.app_devices(-1) == [] and db.app_msgs(-1) == []


def test_db_moves_devices_with_supergroup():
    db = make_db()
    add_device(db)
    db.move_chat(-1, -100)
    assert db.app_devices(-100) and not db.app_devices(-1)


def test_db_msgs_keep_last():
    db = make_db()
    for i in range(7):
        db.app_msg_put(-1, float(i), "alert", f"m{i}", 5)
    items = db.app_msgs(-1)
    assert [m["text"] for m in items] == ["m6", "m5", "m4", "m3", "m2"]
    assert [m["text"] for m in db.app_msgs(-1, after=items[1]["id"])] == ["m6"]


# ---------- API ----------

def test_health_without_token():
    assert call(make_deps(make_db()), "/api/v1/health")[0] == 200


def test_bad_token_rejected_then_limited():
    deps = make_deps(make_db())
    assert call(deps, "/api/v1/me")[0] == 401
    assert call(deps, "/api/v1/me", token="wrong")[0] == 401
    status, _, body = call(deps, "/api/v1/me", token="wrong", times=api.FAIL_LIMIT + 1)
    assert status == 429 and body["error"] == "too_many_attempts"


def test_me_and_last_seen():
    db = make_db()
    token = add_device(db)
    status, _, body = call(make_deps(db), "/api/v1/me", token)
    assert status == 200
    assert body["device"] == "Телефон" and body["chat"]["id"] == -1 and body["version"] == "abc123"
    assert body["level"] == "read" and body["lang"] == "uk"
    assert db.app_devices(-1)[0]["last_seen"] is not None


def test_alerts_only_for_this_chat():
    db = make_db()
    token = add_device(db)
    status, _, body = call(make_deps(db), "/api/v1/alerts", token)
    assert status == 200
    assert [a["oblast"] for a in body["items"]] == [CH]   # Київщина — не этого чата
    assert body["items"][0]["level"] == "whole" and body["source"] == "alerts.in.ua"
    other = add_device(db, chat_id=-2)
    assert [a["oblast"] for a in call(make_deps(db), "/api/v1/alerts", other)[2]["items"]] == [KY]


def test_alerts_source_down_is_not_500():
    db = make_db()
    token = add_device(db)
    status, _, body = call(make_deps(db, fail_alerts=True), "/api/v1/alerts", token)
    assert status == 200 and body["items"] == [] and body["error"]


def test_power_days():
    db = make_db()
    token = add_device(db)
    body = call(make_deps(db), "/api/v1/power?day=today", token)[2]
    (q,) = body["queues"]
    assert q["src"] == "chernihiv" and q["queue"] == "1.1" and q["oblast"] == CH
    assert q["days"] == {"2026-12-18": [["09:00", "12:00"], ["18:00", "21:00"]]}
    body = call(make_deps(db), "/api/v1/power", token)[2]
    assert set(body["queues"][0]["days"]) == {"2026-12-18", "2026-12-19"} and body["text"] == "графік"


def test_summary_power_now():
    db = make_db()
    token = add_device(db)
    body = call(make_deps(db), "/api/v1/summary", token)[2]
    (p,) = body["power"]
    assert p["off_now"] and p["on_at"].startswith("2026-12-18T12:00")       # 10:00 — без света до 12
    assert p["next_off"].startswith("2026-12-18T18:00") and p["next_on"].startswith("2026-12-18T21:00")
    assert [a["oblast"] for a in body["alerts"]["items"]] == [CH]


def test_power_now_glues_midnight():
    q = {"src": "x", "queue": "1", "oblast": None,
         "days": {"2026-12-18": [["23:00", "24:00"]], "2026-12-19": [["00:00", "02:00"]]}}
    (p,) = api.power_now([q], NOW)
    assert not p["off_now"] and p["next_on"].startswith("2026-12-19T02:00")


def test_settings_stats_messages_maps():
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)
    s = call(deps, "/api/v1/settings", token)[2]
    assert s["oblasts"] == [CH] and s["power"] == {"chernihiv": ["1.1"]} and s["text"] == "налаштування"
    assert call(deps, "/api/v1/stats?days=7", token)[2] == {"days": 7, "text": "stats 7"}
    db.app_msg_put(-1, 1.0, "alert", "🚨 тривога", 300)
    assert call(deps, "/api/v1/messages", token)[2]["items"][0]["text"] == "🚨 тривога"
    assert call(deps, "/api/v1/messages?after=x", token)[0] == 400
    status, ctype, data = call(deps, "/api/v1/map.png", token)
    assert status == 200 and ctype == "image/png" and data.startswith(b"\x89PNG")
    assert call(deps, "/api/v1/map24.png?type=air_raid", token)[0] == 200


def test_revoked_token_stops_working():
    db = make_db()
    token = add_device(db)
    db.app_revoke(-1, "Телефон")
    assert call(make_deps(db), "/api/v1/me", token)[0] == 401


# ---------- бот: лента сообщений для приложения ----------

class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))


def test_send_copies_to_app_feed_only_for_linked_chats(monkeypatch):
    db = make_db()
    monkeypatch.setattr(main, "bot", FakeBot(), raising=False)
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "app_chats", {-1})
    asyncio.run(main.send(-1, "✅ Відбій: Чернігівська область"))
    asyncio.run(main.send(-2, "✅ Відбій: Київська область"))
    (m,) = db.app_msgs(-1)
    assert m["kind"] == "clear" and m["text"].startswith("✅")
    assert db.app_msgs(-2) == []


def test_app_list_text(monkeypatch):
    db = make_db()
    monkeypatch.setattr(main, "db", db, raising=False)
    assert "/app add" in main.app_list_text(-1, None)
    add_device(db, name="Pixel")
    assert "Pixel" in main.app_list_text(-1, None) and "ще не підключався" in main.app_list_text(-1, None)


def test_qr_delete_survives_restart(monkeypatch):
    """QR-код удаляется и после перезапуска бота: очередь удалений лежит в базе."""
    db = DB(":memory:")
    db.del_add(-1, 10, 100.0)
    db.del_add(-1, 11, 200.0)
    db.del_add(-1, 10, 150.0)          # тот же message_id — заменяет, не дублирует
    assert db.del_queue() == [(-1, 11, 200.0), (-1, 10, 150.0)]

    deleted = []

    class FakeBot:
        async def delete_message(self, chat_id, message_id):
            deleted.append((chat_id, message_id))
            if message_id == 11:
                raise RuntimeError("message to delete not found")

    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "bot", FakeBot(), raising=False)

    async def run():
        main.resume_deletes()           # как при запуске: срок уже прошёл — удаляем сразу
        await asyncio.gather(*list(main._bg_tasks))

    asyncio.run(run())
    assert sorted(deleted) == [(-1, 10), (-1, 11)]
    assert db.del_queue() == []         # ошибка удаления тоже убирает запись


# ---------- изменение настроек из приложения (этап 5) ----------

def post(deps, path, token, body):
    async def go():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        try:
            r = await client.post(path, headers={"Authorization": f"Bearer {token}"},
                                  data=body if isinstance(body, str) else None,
                                  json=None if isinstance(body, str) else body)
            return r.status, await r.json()
        finally:
            await client.close()
    return asyncio.run(go())


def test_settings_fields_validation():
    db = make_db()
    sub = db.get(-1)
    f = main.settings_fields(sub, {"oblasts": [CH, KY], "remind": 30, "remind_up": 0,
                                   "summary": "8:00", "quiet": "23-7", "mute": ["urban_fights", "air_raid"],
                                   "power": {"chernihiv": ["2.1", "1.1", "1.1"], "kyiv": ["3.2"]}})
    assert f["oblast"] == f"{CH},{KY}" and f["remind"] == 30 and f["remind_up"] == 0
    assert f["summary"] == "08:00" and f["quiet"] == "23:00-07:00"
    assert f["mute"] == "air_raid,urban_fights"            # порядок как у кнопок
    assert f["power"] == "chernihiv,kyiv" and f["queue"] == "chernihiv:1.1,chernihiv:2.1,kyiv:3.2"
    assert main.settings_fields(sub, {"summary": None, "quiet": None}) == {"summary": None, "quiet": None}
    assert main.settings_fields(sub, {"oblasts": []}) == {"oblast": None, "raion": None}
    bad = [({"oblasts": ["Марс"]}, "bad_oblasts"), ({"oblasts": [CH] * 2}, "bad_oblasts"),
           ({"oblasts": main.OBLASTS[:6]}, "bad_oblasts"), ({"remind": 500}, "bad_remind"),
           ({"remind_up": "5"}, "bad_remind_up"), ({"remind": True}, "bad_remind"),
           ({"summary": "25:99"}, "bad_summary"), ({"mute": ["drones"]}, "bad_mute"),
           ({"power": {"nowhere": ["1"]}}, "bad_power"), ({"power": {"chernihiv": []}}, "bad_power"),
           ({"power": {"chernihiv": ["1;DROP"]}}, "bad_power"), ({"lang": "en"}, "bad_field")]
    for body, code in bad:
        try:
            main.settings_fields(sub, body)
        except ValueError as e:
            assert str(e) == code, body
        else:
            raise AssertionError(body)


def test_settings_post_needs_full_level():
    db = make_db()
    token = add_device(db)
    seen = []

    async def change(sub, body, device):
        seen.append((sub.chat_id, body, device))
        db.update(sub.chat_id, remind=body["remind"])
        return db.get(sub.chat_id)

    deps = make_deps(db)
    deps.change = change
    status, body = post(deps, "/api/v1/settings", token, {"remind": 45})
    assert (status, body) == (403, {"error": "read_only"}) and not seen
    assert db.app_level(-1, "Телефон", "full") and not db.app_level(-1, "Нема", "full")
    status, body = post(deps, "/api/v1/settings", token, {"remind": 45})
    assert status == 200 and body["remind"] == 45 and seen == [(-1, {"remind": 45}, "Телефон")]
    assert post(deps, "/api/v1/settings", token, "{не json")[0] == 400


def test_app_change_applies_and_reports(monkeypatch):
    db = make_db()
    sent = []

    async def fake_send(chat_id, text):
        sent.append((chat_id, text))
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "send", fake_send)

    def change(sub, body):
        async def run():
            res = await main.app_change(sub, body, "POCO")
            await asyncio.gather(*list(main._bg_tasks))      # сообщение в чат уходит в фоне
            return res
        return asyncio.run(run())
    body = {"remind": 15, "quiet": "22:00-07:00"}
    new = change(db.get(-1), body)
    assert new.remind == 15 and new.quiet == "22:00-07:00"
    assert len(sent) == 1 and sent[0][0] == -1 and sent[0][1].startswith("📱 З додатку «POCO»")
    change(new, {})         # без изменений — сообщения нет
    change(new, body)       # повтор того же запроса — тоже
    assert len(sent) == 1


def test_options_and_queues():
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)
    deps.options = main.app_options

    async def queues(src):
        return ["1.1", "1.2"]
    deps.queues = queues
    status, _, body = call(deps, "/api/v1/options", token)
    assert status == 200 and len(body["oblasts"]) == len(main.OBLASTS) and body["max"]["queues"] == 5
    assert 0 in body["remind"] and body["types"][0]["id"] == "air_raid"
    assert call(deps, "/api/v1/queues?src=chernihiv", token)[2] == {"src": "chernihiv", "queues": ["1.1", "1.2"]}
    assert call(deps, "/api/v1/queues?src=nowhere", token)[0] == 400


# ---------- push через Firebase (этап 6) ----------

def test_push_payload_and_jwt():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    import base64
    import json as js

    from bot import push
    p = push.payload(7, "alert", "🚨 Повітряна тривога!\nЧернігівська область\n", "Сім'я")
    assert p == {"id": "7", "kind": "alert", "title": "🚨 Повітряна тривога!",
                 "body": "Чернігівська область", "chat": "Сім'я", "key": "", "silent": "0"}
    q = push.payload(8, "clear", "✅ Відбій", None, key="Чернігівська|x|air_raid", silent=True)
    assert q["key"] == "Чернігівська|x|air_raid" and q["silent"] == "1"
    assert all(isinstance(v, str) for v in push.payload(1, "power", "x", None).values())

    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    key = {"client_email": "bot@p.iam.gserviceaccount.com", "private_key": pem, "project_id": "p"}
    head, claims, sig = push.make_jwt(key, 1000).split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    c = js.loads(pad(claims))
    assert c["iss"] == key["client_email"] and c["exp"] == 4600 and c["scope"] == push.SCOPE
    priv.public_key().verify(pad(sig), f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_fcm_send_statuses():
    from aiohttp import web as w

    from bot import push
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    seen = []

    async def token(r):
        return w.json_response({"access_token": "AT", "expires_in": 3600})

    async def send(r):
        body = await r.json()
        seen.append((r.headers["Authorization"], body["message"]["android"]["priority"]))
        t = body["message"]["token"]
        if t == "gone":
            return w.json_response({"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}},
                                   status=404)
        if t == "bad":
            return w.json_response({"error": {"status": "INTERNAL"}}, status=500)
        return w.json_response({"name": "m/1"})

    async def go():
        app = w.Application()
        app.router.add_post("/token", token)
        app.router.add_post("/send", send)
        srv = TestServer(app)
        await srv.start_server()
        base = str(srv.make_url(""))
        fcm = push.FCM({"client_email": "a@b", "private_key": pem, "project_id": "p",
                        "token_uri": base + "/token"}, api=base + "/send")
        import aiohttp
        async with aiohttp.ClientSession() as http:
            res = [await fcm.send(http, t, {"kind": k}) for t, k in (("ok", "alert"), ("gone", "power"),
                                                                     ("bad", "report"))]
            fcm.api = "http://127.0.0.1:1/send"          # нет связи с Google
            res.append(await fcm.send(http, "ok", {"kind": "alert"}))
        await srv.close()
        return res

    assert asyncio.run(go()) == ["ok", "gone", "retry", "retry"]
    # напоминание о свете — тоже срочное, иначе спящий телефон покажет его с опозданием
    assert [p for _, p in seen] == ["HIGH", "HIGH", "NORMAL"] and seen[0][0] == "Bearer AT"


def push_setup(monkeypatch, fcm):
    db = make_db()
    token = add_device(db)
    post(make_deps(db), "/api/v1/fcm", token, {"token": "f" * 40})
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "fcm", fcm)
    monkeypatch.setattr(main, "http", None, raising=False)
    monkeypatch.setattr(main, "app_chats", {-1})
    monkeypatch.setattr(main.push, "RETRY_DELAYS", (0, 0))
    return db


class SeqFCM:
    """Отвечает по очереди заданными итогами, дальше — ok."""
    def __init__(self, *results):
        self.results, self.sent = list(results), []

    async def send(self, http, t, data):
        self.sent.append(data)
        return self.results.pop(0) if self.results else "ok"


def test_push_retries_temporary_failure(monkeypatch):
    for results, tries in ((["retry", "retry"], 3), (["retry"] * 9, 3), (["error"], 1), ([], 1)):
        fcm = SeqFCM(*results)
        db = push_setup(monkeypatch, fcm)
        asyncio.run(main.push_out(-1, {"id": "1"}))
        assert len(fcm.sent) == tries
        assert len(db.app_push_targets(-1)) == 1        # сбой Google телефон не отключает


def test_push_does_not_wait_for_telegram(monkeypatch):
    """Telegram завис: push уходит сразу, и следующая пачка тревог не ждёт предыдущую."""
    fcm = SeqFCM()
    push_setup(monkeypatch, fcm)

    async def run():
        stuck = asyncio.Event()

        class StuckBot:
            sent = 0

            async def send_message(self, *a, **kw):
                self.sent += 1
                await stuck.wait()
        bot = StuckBot()
        monkeypatch.setattr(main, "bot", bot, raising=False)
        monkeypatch.setattr(main, "_alerts_lock", asyncio.Lock())
        batches = [asyncio.create_task(main._send_alerts([(-1, main.tagged(t, k, "key"))]))
                   for t, k in (("🚨 Тривога", "alert"), ("✅ Відбій", "clear"))]
        for _ in range(20):
            await asyncio.sleep(0)
        assert [d["kind"] for d in fcm.sent] == ["alert", "clear"] and bot.sent == 1
        assert int(fcm.sent[0]["id"]) < int(fcm.sent[1]["id"])
        stuck.set()
        await asyncio.gather(*batches)
        await main.send_many([(-1, "💡 Світло")])
        await asyncio.gather(*list(main._bg_tasks))
        assert len(fcm.sent) == 3 and bot.sent == 3      # каждое — ровно один раз
    asyncio.run(run())


def test_fcm_token_endpoint_and_feed_push(monkeypatch):
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)
    deps.push_on = True
    status, body = post(deps, "/api/v1/fcm", token, {"token": "f" * 40})
    assert status == 200 and body == {"ok": True, "push": True}
    assert db.app_push_targets(-1)[0][1] == "f" * 40
    assert post(deps, "/api/v1/fcm", token, {"token": 5})[0] == 400

    pushed = []

    class FakeFCM:
        async def send(self, http, t, data):
            pushed.append((t, data))
            return "gone"
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "fcm", FakeFCM())
    monkeypatch.setattr(main, "http", None, raising=False)
    monkeypatch.setattr(main, "app_chats", {-1})

    async def run():
        main.app_feed(-1, "✅ Відбій тривоги\nЧернігівська область")
        await asyncio.gather(*list(main._bg_tasks))
    asyncio.run(run())
    assert pushed[0][0] == "f" * 40 and pushed[0][1]["kind"] == "clear" and pushed[0][1]["title"] == "✅ Відбій тривоги"
    assert db.app_push_targets(-1) == []                     # «gone» — токен забыт
    post(deps, "/api/v1/fcm", token, {"token": None})


def test_push_probe_only_to_asking_phone(monkeypatch):
    """«Проверить push»: пробный push с меткой — только на этот телефон, не чаще раза в 5 с."""
    fcm = SeqFCM("ok", "gone")
    db = push_setup(monkeypatch, fcm)
    token = add_device(db, name="Другий")
    deps = make_deps(db)
    deps.push_on, deps.push_probe = True, main.push_probe
    body = {"id": "p1"}
    assert post(deps, "/api/v1/push/test", token, body) == (409, {"error": "no_push"})   # FCM-токена ещё нет
    post(deps, "/api/v1/fcm", token, {"token": "g" * 40})
    for bad in ({}, {"id": ""}, {"id": "x" * 65}, {"id": "p", "delay": 61}, {"id": "p", "delay": "a"}, "[]"):
        assert post(deps, "/api/v1/push/test", token, bad)[0] == 400
    assert post(deps, "/api/v1/push/test", token, body) == (200, {"ok": True})
    assert len(fcm.sent) == 1
    d = fcm.sent[0]
    assert d["probe"] == "p1" and d["test"] == "1" and d["kind"] == "alert" and "id" not in d
    assert db.app_msgs(-1) == []                                         # в ленту проверка не попадает
    assert post(deps, "/api/v1/push/test", token, body)[0] == 409        # «gone»: телефон пришлёт новый токен
    assert [t for _, t in db.app_push_targets(-1)] == ["f" * 40]         # другого телефона это не касается

    async def often():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        db.app_fcm(db.app_by_hash(applink.token_hash(token))["id"], "g" * 40)
        h = {"Authorization": f"Bearer {token}"}
        codes = [(await client.post("/api/v1/push/test", json=body, headers=h)).status for _ in range(2)]
        await client.close()
        return codes
    assert asyncio.run(often()) == [200, 429]


def test_push_probe_with_delay(monkeypatch):
    """С паузой ответ приходит сразу, а push — потом, в фоне."""
    fcm = SeqFCM()
    push_setup(monkeypatch, fcm)
    waits, real = [], asyncio.sleep

    async def sleep(sec):
        waits.append(sec)
        await real(0)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)

    async def run():
        assert await main.push_probe({"id": 1, "chat_id": -1, "fcm": "f" * 40}, "p2", 30) == "ok"
        assert not fcm.sent
        await asyncio.gather(*list(main._bg_tasks))
    asyncio.run(run())
    assert waits[0] == 30 and fcm.sent[0]["probe"] == "p2"


def test_test_command_pushes_as_alert(monkeypatch):
    """/test (кнопка «Тестове сповіщення») приходит и push в приложение, громким каналом."""
    db = make_db()
    fed = []

    class FakeBot:
        async def send_message(self, *a, **kw):
            return None
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "bot", FakeBot(), raising=False)
    monkeypatch.setattr(main, "TEST_DELAY", 0)
    monkeypatch.setattr(main, "app_feed", lambda chat_id, text, kind=None, test=False: fed.append((chat_id, kind, test)))
    asyncio.run(main.send_test(-1, None))
    assert fed == [(-1, "alert", True)]


def test_app_test_command(monkeypatch):
    """/app test — пробный push на телефоны чата; без push-токенов — подсказка."""
    db = make_db()
    token = add_device(db)
    replies, fed = [], []

    async def fake_reply(m, text, **kw):
        replies.append(text)

    class M:
        class chat:
            id = -1

    async def ok(m):
        return True
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "reply", fake_reply)
    monkeypatch.setattr(main, "guard", ok)
    monkeypatch.setattr(main.config, "API_PORT", 8081)
    monkeypatch.setattr(main, "fcm", object())
    monkeypatch.setattr(main, "app_feed", lambda chat_id, text, kind=None, test=False: fed.append((chat_id, kind, test)))
    cmd = type("C", (), {"args": "test"})()
    asyncio.run(main.cmd_app(M(), cmd))
    assert fed == [] and "🔕" in replies[-1]
    deps = make_deps(db)
    deps.push_on = True
    post(deps, "/api/v1/fcm", token, {"token": "f" * 40})
    asyncio.run(main.cmd_app(M(), cmd))
    assert fed == [(-1, "alert", True)] and replies[-1].startswith("🔔")


# ---------- Tailscale Funnel и одноразовый QR ----------

def req(deps, path, token=None, method="GET", headers=None, times=1):
    async def go():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        try:
            h = dict(headers or {})
            if token:
                h["Authorization"] = f"Bearer {token}"
            for _ in range(times):
                r = await client.request(method, path, headers=h)
                body = await (r.json() if r.content_type == "application/json" else r.read())
            return r.status, body
        finally:
            await client.close()
    return asyncio.run(go())


def funnel_hdr(ip="203.0.113.5"):
    return {api.FUNNEL_HEADER: "?1", "X-Forwarded-For": ip}


def test_link_uri_funnel():
    uri = applink.link_uri("TOK", "http://100.1.2.3:8081", "https://ovh.tail.ts.net")
    assert "&u=http%3A%2F%2F100.1.2.3%3A8081" in uri and uri.endswith("&f=https%3A%2F%2Fovh.tail.ts.net")
    assert applink.link_uri("TOK", "", "https://x.ts.net") == "alertsvitlo://link?t=TOK&f=https%3A%2F%2Fx.ts.net"


def test_funnel_off_by_default():
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)
    assert req(deps, "/api/v1/health", headers=funnel_hdr()) == (403, {"error": "funnel_off"})
    assert req(deps, "/api/v1/me", token, headers=funnel_hdr())[0] == 403
    assert req(deps, "/api/v1/me", token)[0] == 200          # tailnet как раньше


def test_link_exchange_over_funnel(monkeypatch):
    db = make_db()
    qr = add_device(db)
    deps = make_deps(db)
    deps.funnel = True
    monkeypatch.setattr(api.time, "time", lambda: 100.0)
    # токен из QR через интернет — только для обмена
    assert req(deps, "/api/v1/me", qr, headers=funnel_hdr()) == (401, {"error": "link_required"})
    status, body = req(deps, "/api/v1/link", qr, method="POST", headers=funnel_hdr())
    assert status == 200 and body["token"] != qr
    new = body["token"]
    assert req(deps, "/api/v1/me", new, headers=funnel_hdr())[0] == 200
    assert req(deps, "/api/v1/me", qr, headers=funnel_hdr())[0] == 401      # QR больше не действует
    assert req(deps, "/api/v1/me", qr)[0] == 401
    # повторный обмен постоянного токена ничего не меняет
    assert req(deps, "/api/v1/link", new, method="POST", headers=funnel_hdr()) == (200, {"token": new})
    assert db.app_devices(-1)[0]["name"] == "Телефон"


def test_link_expires_over_funnel_but_not_tailnet(monkeypatch):
    db = make_db()
    qr = add_device(db)                 # created = 1.0
    deps = make_deps(db)
    deps.funnel = True
    monkeypatch.setattr(api.time, "time", lambda: 1.0 + applink.LINK_TTL + 1)
    assert req(deps, "/api/v1/link", qr, method="POST", headers=funnel_hdr())[0] == 401
    # через tailnet старое приложение может пользоваться токеном из QR как раньше и обменять его
    assert req(deps, "/api/v1/me", qr)[0] == 200
    status, body = req(deps, "/api/v1/link", qr, method="POST")
    assert status == 200 and body["token"] != qr


def test_old_devices_count_as_linked(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE app_devices (id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, name TEXT NOT NULL,"
              " token_hash TEXT NOT NULL UNIQUE, level TEXT NOT NULL DEFAULT 'read', fcm TEXT,"
              " created REAL NOT NULL, last_seen REAL)")
    c.execute("INSERT INTO app_devices(chat_id,name,token_hash,created) VALUES(-1,'POCO','h',1.0)")
    c.commit()
    c.close()
    assert DB(path).app_by_hash("h")["linked"] == 1


def test_funnel_limits_per_client_ip():
    db = make_db()
    deps = make_deps(db)
    deps.funnel = True
    status, body = req(deps, "/api/v1/me", "wrong", headers=funnel_hdr("198.51.100.1"),
                       times=api.FAIL_LIMIT + 1)
    assert status == 429 and body["error"] == "too_many_attempts"

    async def go():
        # неудачи одного адреса не мешают другому (через Funnel все приходят от tailscaled)
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        try:
            bad = funnel_hdr("198.51.100.1") | {"Authorization": "Bearer wrong"}
            for _ in range(api.FAIL_LIMIT):
                await client.get("/api/v1/me", headers=bad)
            r1 = await client.get("/api/v1/me", headers=bad)
            r2 = await client.get("/api/v1/me", headers=funnel_hdr("198.51.100.2") | {"Authorization": "Bearer x"})
            return r1.status, r2.status
        finally:
            await client.close()
    assert asyncio.run(go()) == (429, 401)


def test_funnel_rate_limit(monkeypatch):
    db = make_db()
    deps = make_deps(db)
    deps.funnel = True
    monkeypatch.setattr(api, "PUBLIC_RATE", 5)
    assert req(deps, "/api/v1/health", headers=funnel_hdr(), times=5)[0] == 200
    assert req(deps, "/api/v1/health", headers=funnel_hdr(), times=6) == (429, {"error": "too_many_requests"})
    assert req(deps, "/api/v1/health", times=10)[0] == 200    # tailnet без ограничения частоты


def test_link_deletes_qr_message_at_once():
    db = make_db()
    qr = add_device(db)
    db.app_qr_msg(-1, "Телефон", 555)
    deps = make_deps(db)
    gone = []
    deps.linked = lambda chat_id, msg: gone.append((chat_id, msg))
    status, body = req(deps, "/api/v1/link", qr, method="POST")
    assert status == 200 and gone == [(-1, 555)]
    # повторный обмен (уже подключён) — удалять нечего
    req(deps, "/api/v1/link", body["token"], method="POST")
    assert gone == [(-1, 555)]
    assert db.app_by_hash(applink.token_hash(body["token"]))["qr_msg"] is None


def test_qr_caption_has_copyable_link():
    uri = applink.link_uri("T<K", "http://100.1.2.3:8081", "https://x.ts.net")
    cap = applink.qr_caption("📱 «Мій телефон»", "Той самий телефон?", uri)
    assert cap.endswith("</code>") and "<code>alertsvitlo://link?t=T%3CK&amp;u=" in cap
    assert len(cap) < 1024        # лимит подписи к фото в Telegram


# ---------- надёжность: повтор обмена, путь доступа, выход, размер push ----------

def test_link_repeat_gives_same_token(monkeypatch):
    """Ответ на обмен потерялся — телефон повторяет запрос со старым токеном."""
    db = make_db()
    qr = add_device(db)
    deps = make_deps(db)
    deps.funnel = True
    monkeypatch.setattr(api.time, "time", lambda: 100.0)

    async def go():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()

        async def link(ip):
            r = await client.post("/api/v1/link", headers=funnel_hdr(ip) | {"Authorization": f"Bearer {qr}"})
            return r.status, (await r.json()).get("token")
        try:
            first = await link("203.0.113.5")
            again = await link("203.0.113.5")
            other = await link("203.0.113.6")           # чужой адрес с тем же QR — нет
            monkeypatch.setattr(api, "LINK_REPEAT", 0)
            late = await link("203.0.113.5")
            return first, again, other, late
        finally:
            await client.close()
    first, again, other, late = asyncio.run(go())
    assert first[0] == 200 and again == first
    assert other[0] == 401 and late[0] == 401


def test_good_token_passes_from_blocked_address():
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)

    async def go():
        client = TestClient(TestServer(api.make_app(deps)))
        await client.start_server()
        try:
            for _ in range(api.FAIL_LIMIT + 1):
                bad = await client.get("/api/v1/me", headers={"Authorization": "Bearer wrong"})
            good = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
            return bad.status, good.status
        finally:
            await client.close()
    assert asyncio.run(go()) == (429, 200)


def test_tailscale_token_refused_over_funnel(monkeypatch):
    db = make_db()
    monkeypatch.setattr(api.time, "time", lambda: 100.0)
    deps = make_deps(db)
    deps.funnel = True
    main_app = req(deps, "/api/v1/link", add_device(db, name="main"), method="POST")[1]["token"]
    assert db.app_by_hash(applink.token_hash(main_app))["via"] == "net"
    assert req(deps, "/api/v1/me", main_app, headers=funnel_hdr())[0] == 401
    assert req(deps, "/api/v1/me", main_app)[0] == 200
    # сборка Funnel с включённым Tailscale: без признака Funnel, но через tailscaled
    qr = add_device(db, name="fun")
    fun = req(deps, "/api/v1/link", qr, method="POST", headers={"X-Forwarded-Host": "x.ts.net"})[1]["token"]
    assert db.app_by_hash(applink.token_hash(fun))["via"] == "web"
    assert req(deps, "/api/v1/me", fun, headers=funnel_hdr())[0] == 200


def test_funnel_actions_switch():
    db = make_db()
    token = add_device(db)
    db.app_level(-1, "Телефон", "full")
    db.app_via(db.app_devices(-1)[0]["id"], "web")
    deps = make_deps(db)

    async def change(sub, body, device):
        return sub
    deps.change = change
    assert call(deps, "/api/v1/me", token)[2]["level"] == "full"
    assert post(deps, "/api/v1/settings", token, {"remind": 5})[0] == 200
    deps.funnel_actions = False
    assert call(deps, "/api/v1/me", token)[2]["level"] == "read"
    assert post(deps, "/api/v1/settings", token, {"remind": 5}) == (403, {"error": "read_only"})


def test_logout_revokes_and_reports(monkeypatch):
    db = make_db()
    token = add_device(db)
    sent = []

    async def fake_send(chat_id, text):
        sent.append((chat_id, text))
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main, "app_chats", {-1})
    deps = make_deps(db)
    deps.logout = main.app_logout
    assert post(deps, "/api/v1/logout", token, {}) == (200, {"ok": True})
    assert db.app_devices(-1) == [] and main.app_chats == set()
    assert len(sent) == 1 and sent[0][0] == -1 and "Телефон" in sent[0][1]
    assert call(deps, "/api/v1/me", token)[0] == 401


def test_push_payload_fits_fcm_limit():
    from bot import push
    text = "📊 " + "Ї" * 500 + "\n" + "Довгий текст зведення 🚨 " * 400
    p = push.payload(123456, "report", text, "Ч" * 300, key="Область|" + "г" * 200 + "|air_raid",
                     ts=1766390000.7, test=True)
    size = sum(len(k.encode()) + len(v.encode()) for k, v in p.items())
    assert push.DATA_MAX - 5 <= size <= push.DATA_MAX < 4096
    assert p["body"].endswith("…") and p["ts"] == "1766390000" and p["test"] == "1"
    assert push.cut_bytes("коротко", 100) == "коротко"


# ---------- карта по часам, типы за сутки, порядок тревог, справочный график ----------

def test_map_gif_and_types_endpoints():
    db = make_db()
    token = add_device(db)
    deps = make_deps(db)
    assert call(deps, "/api/v1/map.gif", token)[0] == 404        # бот собран без анимации

    async def gif(sub):
        return b"GIF89a " + str(sub.chat_id).encode()
    deps.map_gif = gif
    deps.map24_types = lambda: ["air_raid", "artillery_shelling"]
    assert call(deps, "/api/v1/map.gif", token) == (200, "image/gif", b"GIF89a -1")
    types = call(deps, "/api/v1/map24/types", token)[2]["types"]
    assert [t["id"] for t in types] == ["air_raid", "artillery_shelling"] and all(t["name"] for t in types)
    assert call(deps, "/api/v1/map.gif")[0] == 401


def test_map24_types_from_log(monkeypatch):
    now = 1_000_000.0
    rows = [({"alert_type": "artillery_shelling"}, now - 200_000, now - 90_000),   # кончилась раньше суток
            ({"alert_type": "air_raid"}, now - 200_000, now - 80_000),
            ({"alert_type": "chemical"}, now - 200_000, None)]                     # ещё идёт
    assert main.types_since(rows, now - 86_400) == [t for t in main.alerts.ALERT_TYPES
                                                     if t in ("air_raid", "chemical")]


def test_alerts_in_same_order_as_text():
    def a(title, oblast, typ="raion"):
        return {"location_title": title, "location_oblast": oblast, "location_type": typ,
                "location_raion": title if typ == "raion" else None, "alert_type": "air_raid"}
    items = [a("Ніжинський район", CH), a(KY, KY, "oblast"), a("Бориспільський район", KY), a("Корюківський район", CH)]
    got = [x["location_title"] for x in main.alerts.in_order(items, [KY, CH])]
    assert got == [KY, "Бориспільський район", "Корюківський район", "Ніжинський район"]
    text = main.alerts.fmt_list(items, [KY, CH])
    assert [text.index(t.split()[0]) for t in got[1:]] == sorted(text.index(t.split()[0]) for t in got[1:])


def test_reference_schedule_is_marked():
    db = make_db()
    token = add_device(db)
    db.update(-1, power="chernihiv,kherson", queue="chernihiv:1.1,kherson:1.1")
    db.sched_put("kherson", "1.1", "2026-12-18", [["08:00", "10:00"]])
    db.commit()
    qs = call(make_deps(db), "/api/v1/power", token)[2]["queues"]
    assert {q["src"]: q["reference"] for q in qs} == {"chernihiv": False, "kherson": True}


# ---------- районы и ручные правки графика из приложения ----------

NI, BA, KR = "Ніжинський район", "Бахмацька територіальна громада", "Крутівська територіальна громада"
TREE = {CH: {NI: [BA, KR], "Чернігівський район": [], "": ["м. Чернігів"]}, KY: {"Бучанський район": ["Ірпінська громада"]}}


def test_raions_from_app():
    db = make_db()
    db.update(-1, raion=f"Мена,{CH}/{NI}/{BA}")
    sub = db.get(-1)

    def raion(body, tree=TREE):
        return main.settings_fields(sub, body, tree)["raion"]
    # весь район заменяет свои громады, ручной фильтр остаётся
    assert raion({"raions": {CH: [[NI, BA], [NI, ""], ["", "м. Чернігів"]]}}) == f"Мена,{CH}/{NI},{CH}//м. Чернігів"
    assert raion({"raions": {CH: []}}) == "Мена"                            # пусто — вся область
    assert raion({"raions": {CH: [[NI, BA]]}}) == sub.raion                 # то же самое — без изменений
    assert raion({"raions": {CH: [[NI, BA]]}}, tree=None) == sub.raion      # справочника нет: прежний выбор можно
    assert raion({"raion_typed": []}) == f"{CH}/{NI}/{BA}"
    assert raion({"raions": {CH: []}, "raion_typed": []}) is None
    # область добавлена этим же запросом; убранная — вместе со своим выбором
    f = main.settings_fields(sub, {"raions": {KY: [["Бучанський район", ""]]}, "oblasts": [KY]}, TREE)
    assert f["oblast"] == KY and f["raion"] == f"Мена,{KY}/Бучанський район"
    bad = [{"raions": {KY: []}}, {"raions": []}, {"raions": {CH: [["Марсіанський район", ""]]}},
           {"raions": {CH: [[NI, "Ірпінська громада"]]}}, {"raions": {CH: [["", ""]]}}, {"raions": {CH: [[NI]]}},
           {"raions": {CH: "x"}}, {"raions": {CH: [[NI, None]]}}, {"raion_typed": ["Київ"]}]
    for body in bad:
        try:
            main.settings_fields(sub, body, TREE)
        except ValueError as e:
            assert str(e).startswith("bad_raion"), body
        else:
            raise AssertionError(body)
    try:        # справочника нет — новое название проверить нечем
        main.settings_fields(sub, {"raions": {CH: [[NI, ""]]}}, None)
    except ValueError:
        pass
    else:
        raise AssertionError


def test_raions_api(monkeypatch):
    db = make_db()
    token = add_device(db)
    db.update(-1, raion=f"Мена,{CH}/{NI}/{BA}")
    deps = make_deps(db)
    deps.options, deps.raions = main.app_options, main.app_raions
    trees = [TREE]

    async def tree():
        return trees[0]
    monkeypatch.setattr(main, "region_tree", tree)
    q = "/api/v1/raions?oblast="
    status, _, body = call(deps, q + CH, token)
    assert status == 200 and [r["name"] for r in body["raions"]] == [NI, "Чернігівський район", ""]
    assert body["raions"][0]["hromadas"][0] == {"name": BA, "title": "Бахмацька"}
    assert call(deps, q + "Марс", token)[0] == 400
    trees[0] = None
    assert call(deps, q + CH, token)[0] == 503
    st = call(deps, "/api/v1/settings", token)[2]
    assert st["raions"] == {CH: [[NI, BA]]} and st["raion_typed"] == ["Мена"]
    assert call(deps, "/api/v1/options", token)[2]["raions"] is True


def test_svet_from_app(monkeypatch):
    db = make_db()
    token = add_device(db)
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main, "datetime", Clock)
    deps = make_deps(db)
    deps.svet, deps.change = main.app_svet, main.app_change
    day = "2026-12-18"

    def put(iv, day=day):
        return post(deps, "/api/v1/svet", token, {"day": day, "intervals": iv})
    assert put([]) == (403, {"error": "read_only"})
    assert call(deps, "/api/v1/power", token)[2]["edit"] is False
    db.app_level(-1, "Телефон", "full")
    status, body = put([["18:00", "24:00"], ["06:00", "07:30"]])
    assert status == 200 and body["edit"] is True
    q = body["queues"][0]
    assert q["days"][day] == [["06:00", "07:30"], ["18:00", "24:00"]] and q["manual"] == [day] and q["main"]
    assert put([["06:00", "07:30"], ["18:00", "24:00"]])[0] == 200      # повтор — второго сообщения нет
    assert len(sent) == 1 and "POCO" not in sent[0] and "«Телефон»" in sent[0] and "18.12: 06:00–07:30" in sent[0]
    assert put([])[1]["queues"][0]["days"][day] == []                   # отключений не будет
    status, body = put(None)                                            # правка убрана — снова график источника
    assert body["queues"][0]["days"][day] == [["09:00", "12:00"], ["18:00", "21:00"]] and not body["queues"][0]["manual"]
    put(None)
    assert len(sent) == 3 and "прибрано" in sent[2]
    assert put([], "2026-12-20") == (400, {"error": "bad_day"})
    for iv in ([["22:00", "02:00"]], [["x", "y"]], [["10:00"]], "x", [[10, 12]]):
        assert put(iv) == (400, {"error": "bad_intervals"}), iv
    assert post(deps, "/api/v1/svet", token, {"day": day})[0] == 400     # забыли intervals — не «убрать правку»
    assert post(deps, "/api/v1/svet", token, "[]")[0] == 400
