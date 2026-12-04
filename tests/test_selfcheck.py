"""Состояние для внешнего мониторинга (data/health.json + healthcheck контейнера), без сети."""

import json
import time

from bot import alerts, health, main, selfcheck


def build(**kw):
    args = dict(now=1000.0, stuck=[], alerts_age=20, poll=15, source="alerts.in.ua", primary="alerts.in.ua",
                source_errs={}, power={})
    args.update(kw)
    return selfcheck.build(**args)


def test_all_ok():
    d = build(power={"Чернігівобленерго": None})
    assert d["ok"] and d["problems"] == [] and d["warnings"] == []


def test_problems():
    d = build(stuck=["alerts"], power={"A": "unreachable", "B": "stale"})
    assert not d["ok"]
    assert d["problems"] == ["завис цикл: alerts", "график не грузится: A"]
    assert d["warnings"] == ["график устарел: B"]


def test_alerts_not_polled_and_fallback():
    d = build(alerts_age=600, source_errs={"alerts.in.ua": "HTTP 503"})
    assert d["problems"] == ["тревоги не опрашиваются 10 мин (alerts.in.ua: HTTP 503)"]
    # с ключом ukrainealarm опрос раз в 60 с: предел 3 периода + 30 с
    assert build(alerts_age=200, poll=60)["ok"]
    assert build(source="ukrainealarm", fallback_age=60)["ok"]   # короткий сбой не шумит
    d = build(source="ukrainealarm", source_errs={"alerts.in.ua": "timeout"}, fallback_age=selfcheck.FALLBACK_GRACE)
    assert d["problems"] == ["тревоги с запасного источника ukrainealarm (alerts.in.ua: timeout)"]


def test_check_file(tmp_path):
    p = tmp_path / "health.json"
    assert selfcheck.check(p)[0] is False                       # ещё нет файла
    selfcheck.write(build(), p)
    assert selfcheck.check(p, now=1010) == (True, "ok")
    ok, why = selfcheck.check(p, now=1000 + selfcheck.FILE_MAX_AGE + 1)
    assert not ok and "завис" in why                            # файл давно не обновлялся
    selfcheck.write(build(stuck=["power"]), p)
    assert selfcheck.check(p, now=1010) == (False, "завис цикл: power")
    p.write_text("{oops")
    assert selfcheck.check(p)[0] is False
    assert not list(tmp_path.glob("*.tmp"))


def test_main_exit_code(tmp_path, capsys):
    p = tmp_path / "health.json"
    selfcheck.write(build(now=time.time()), p)
    assert selfcheck.main([str(p)]) == 0
    selfcheck.write(build(now=time.time(), power={"X": "unreachable"}), p)
    assert selfcheck.main([str(p)]) == 1
    assert "X" in capsys.readouterr().out


class FakeDB:
    def used_sources(self):
        return {"chernihiv", "nope"}


def test_selfcheck_data_from_bot_state(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDB(), raising=False)
    mono = time.monotonic()
    monkeypatch.setattr(main, "beats", {n: mono for n in main.LOOP_PERIOD})
    monkeypatch.setattr(main, "last_alerts_at", mono - 5)
    monkeypatch.setattr(main, "power_problem", {"chernihiv": "unreachable"})
    monkeypatch.setattr(alerts, "probes", {"mirror": health.Probe(False, 10, None, None, "timeout")})
    d = main.selfcheck_data(now=123.0, mono=mono)
    assert d["time"] == 123.0 and d["stuck"] == [] and d["alerts_age"] == 5
    name = main.POWER_SOURCES["chernihiv"][0]
    assert d["problems"] == [f"график не грузится: {name}"]
