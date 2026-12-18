"""Відбій приходит только по тревогам, о начале которых чат знал, без сети."""

import time

from bot import alerts
from tests.test_review_fixes import KH, OD, hromada, run_alerts_loop, subscribed_db


def two_runs(monkeypatch, db, change=None):
    """Тревога начинается (первый запуск цикла), потом — изменение настроек, потом відбій."""
    db.set_setting("alert_marks_since", str(time.time() - 3600))   # бот уже обновлён
    db.alerts_sync({}, time.time() - 60)
    a = hromada(OD)
    first = run_alerts_loop(monkeypatch, db, {alerts.alert_key(a): a})
    if change:
        db.update(1, **change)
    second = run_alerts_loop(monkeypatch, db, {})
    return first, second


def test_clear_after_announced_alert(monkeypatch):
    db = subscribed_db()
    first, second = two_runs(monkeypatch, db)
    assert len(first) == 1 and len(second) == 1 and second[0][1].startswith("✅")
    assert db.c.execute("SELECT COUNT(*) FROM sent WHERE key LIKE 'al|%'").fetchone()[0] == 0


def test_no_clear_when_type_unmuted_mid_alert(monkeypatch):
    db = subscribed_db()
    db.update(1, mute="air_raid")
    first, second = two_runs(monkeypatch, db, {"mute": None})
    assert first == [] and second == []


def test_no_clear_when_oblast_added_mid_alert(monkeypatch):
    db = subscribed_db(KH)
    first, second = two_runs(monkeypatch, db, {"oblast": f"{KH},{OD}"})
    assert first == [] and second == []


def test_alert_before_update_still_cleared(monkeypatch):
    """Тревога началась до обновления (отметок ещё не было) — відбій приходит, как раньше."""
    db = subscribed_db()
    a = hromada(OD)
    db.alerts_sync({alerts.alert_key(a): a}, time.time() - 60)
    sent = run_alerts_loop(monkeypatch, db, {})
    assert len(sent) == 1 and sent[0][1].startswith("✅")


def test_marks_survive_day_cleanup_and_prune_after_downtime():
    db = subscribed_db()
    db.mark_sent(1, "al|x", "2020-01-01")
    db.mark_sent(1, "al|y", "2020-01-01")
    db.mark_sent(1, "off|z", "2020-01-01")
    db.cleanup("2026-12-01")
    keys = {k for (k,) in db.c.execute("SELECT key FROM sent")}
    assert keys == {"al|x", "al|y"}                       # долгая тревога не теряет отметку
    db.alert_marks_prune({"x"})
    assert {k for (k,) in db.c.execute("SELECT key FROM sent")} == {"al|x"}


def test_alert_and_clear_tagged_for_app(monkeypatch):
    """Начало тревоги и відбій идут с явным видом и одним ключом: на телефоне відбій
    заменяет уведомление о тревоге."""
    db = subscribed_db()
    first, second = two_runs(monkeypatch, db)
    start, clear = first[0][1], second[0][1]
    assert (start.kind, clear.kind) == ("alert", "clear")
    assert start.key and start.key == clear.key
