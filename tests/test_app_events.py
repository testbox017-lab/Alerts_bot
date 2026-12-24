"""Лента /events для приложения на ПК: номера, порядок, ожидание нового сообщения."""

import asyncio
import sqlite3

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_app_api import add_device, call, make_db, make_deps

from bot import api, applink, main
from bot.db import DB

URL = "/api/v1/events"


def put(db, text, kind="alert", chat=-1, **kw):
    return db.app_msg_put(chat, 5.0, kind, text, applink.MSG_KEEP, **kw)


def test_first_request_gives_only_last_number():
    db = make_db()
    token = add_device(db)
    assert call(make_deps(db), URL, token)[2] == {"events": [], "last": 0, "more": False, "reset": False}
    last = put(db, "🚨 Тривога")
    assert call(make_deps(db), URL, token)[2] == {"events": [], "last": last, "more": False, "reset": False}


def test_new_messages_oldest_first_only_own_chat():
    db = make_db()
    token = add_device(db)
    a = put(db, "🚨 Тривога\nЧернігівська область\nрядок 3", key="k1")
    put(db, "🚨 чужий чат", chat=-2)
    b = put(db, "✅ Відбій", "clear", key="k1", silent=True)
    body = call(make_deps(db), f"{URL}?after=0", token)[2]
    assert body["last"] == b and not body["more"] and not body["reset"]
    assert body["events"] == [
        {"id": a, "ts": 5.0, "cat": "alert", "head": "🚨 Тривога", "text": "Чернігівська область\nрядок 3",
         "key": "k1", "silent": False},
        {"id": b, "ts": 5.0, "cat": "clear", "head": "✅ Відбій", "text": "", "key": "k1", "silent": True}]
    assert call(make_deps(db), f"{URL}?after={b}", token)[2]["events"] == []


def test_pages_reset_and_bad_params():
    db = make_db()
    token = add_device(db)
    ids = [put(db, f"m{i}") for i in range(api.EVENTS_PAGE + 3)]
    first = call(make_deps(db), f"{URL}?after=0", token)[2]
    assert first["more"] and len(first["events"]) == api.EVENTS_PAGE
    rest = call(make_deps(db), f"{URL}?after={first['events'][-1]['id']}", token)[2]
    assert [e["id"] for e in rest["events"]] == ids[-3:] and not rest["more"]
    # базу бота завели заново: номер приложения больше последнего
    assert call(make_deps(db), f"{URL}?after=9999", token)[2] == {
        "events": [], "last": ids[-1], "more": False, "reset": True}
    assert call(make_deps(db), f"{URL}?after=x", token)[0] == 400
    assert call(make_deps(db), URL)[0] == 401


@pytest.mark.parametrize("revoke", [False, True])
def test_waits_for_new_message(monkeypatch, revoke):
    """wait: ответ приходит, как только появилось сообщение (или ПК отключили), а не по истечении срока."""
    monkeypatch.setattr(api, "EVENTS_STEP", 0.02)
    db = make_db()
    token = add_device(db)
    last = put(db, "старе")

    async def go():
        client = TestClient(TestServer(api.make_app(make_deps(db))))
        await client.start_server()
        try:
            req = asyncio.create_task(client.get(f"{URL}?after={last}&wait=20", headers={"Authorization": f"Bearer {token}"}))
            await asyncio.sleep(0.2)
            assert not req.done()
            if revoke:
                db.app_revoke(-1, "Телефон")
            else:
                put(db, "🚨 нова")
            r = await asyncio.wait_for(req, 5)
            return r.status, await r.json()
        finally:
            await client.close()
    status, body = asyncio.run(go())
    if revoke:
        assert (status, body) == (401, {"error": "bad_token"})
    else:
        assert status == 200 and [e["head"] for e in body["events"]] == ["🚨 нова"]


def test_feed_keeps_key_and_silent(monkeypatch):
    db = make_db()
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "app_chats", {-1})
    main.app_feed(-1, "✅ Відбій", kind="clear", key="область|тип", silent=True)
    (e,) = db.app_events(-1, 0, 10)
    assert (e["key"], e["silent"]) == ("область|тип", True)


def test_old_database_gets_new_columns(tmp_path):
    path = str(tmp_path / "bot.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE app_msgs (id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, ts REAL NOT NULL, kind TEXT, text TEXT NOT NULL)")
    c.execute("INSERT INTO app_msgs(chat_id,ts,kind,text) VALUES(-1,1,'alert','старе')")
    c.commit()
    c.close()
    (e,) = DB(path).app_events(-1, 0, 10)
    assert (e["text"], e["key"], e["silent"]) == ("старе", None, False)
