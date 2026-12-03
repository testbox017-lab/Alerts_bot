"""Внешний пульс (healthchecks.io): что и куда уходит, без сети."""

import asyncio
import time

from bot import config, main


class FakeResp:
    def __init__(self, status):
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def __init__(self, status=200):
        self.calls = []
        self.status = status

    def get(self, url, timeout=None):
        self.calls.append(("GET", url, None))
        return FakeResp(self.status)

    def post(self, url, data=None, timeout=None):
        self.calls.append(("POST", url, data))
        return FakeResp(self.status)


URL = "https://hc-ping.example/abc"


def test_all_loops_alive_sends_get():
    s = FakeSession()
    assert asyncio.run(main.send_heartbeat(s, URL, []))
    assert s.calls == [("GET", URL, None)]


def test_stuck_loop_sends_fail_with_names():
    s = FakeSession()
    assert asyncio.run(main.send_heartbeat(s, URL, ["alerts", "power"]))
    assert s.calls == [("POST", URL + "/fail", b"stuck: alerts, power")]


def test_bad_status_is_not_ok():
    assert not asyncio.run(main.send_heartbeat(FakeSession(404), URL, []))


def test_stuck_loops(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(main, "beats", {name: now for name in main.LOOP_PERIOD})
    assert main.stuck_loops(now + 10) == []
    main.beats["alerts"] = now - 3600
    assert main.stuck_loops(now) == ["alerts"]


def test_heartbeat_off_without_url(monkeypatch):
    monkeypatch.setattr(config, "HEALTHCHECK_URL", "")
    assert asyncio.run(asyncio.wait_for(main.heartbeat_loop(), 1)) is None


def test_heartbeat_loop_pings_and_survives_errors(monkeypatch):
    monkeypatch.setattr(config, "HEALTHCHECK_URL", URL)
    monkeypatch.setattr(config, "HEALTHCHECK_INTERVAL", 0)
    monkeypatch.setattr(main, "stuck_loops", lambda: [])
    calls = []

    async def fake_send(session, url, stuck):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("network down")  # ошибка сети не роняет цикл
        if len(calls) >= 3:
            raise asyncio.CancelledError
        return True

    monkeypatch.setattr(main, "send_heartbeat", fake_send)
    monkeypatch.setattr(main, "http", None, raising=False)
    try:
        asyncio.run(main.heartbeat_loop())
    except asyncio.CancelledError:
        pass
    assert calls == [URL, URL, URL]


class Msg:
    def __init__(self, topic, is_topic):
        self.message_thread_id = topic
        self.is_topic_message = is_topic


def test_map_answers_in_same_forum_topic():
    assert main.topic_of(Msg(42, True)) == 42
    # обычная группа: thread id есть у ответов, но это не тема форума
    assert main.topic_of(Msg(42, None)) is None
    assert main.topic_of(object()) is None
