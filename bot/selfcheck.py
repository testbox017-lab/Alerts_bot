"""Состояние бота для внешнего мониторинга (healthcheck Docker → Monitor-bot).

Бот раз в WRITE_EVERY секунд пишет data/health.json: живы ли фоновые циклы, как опрашиваются
тревоги, какие источники графиков не грузятся — то же, что показывает /ping, но без запросов.
`python -m bot.selfcheck` (HEALTHCHECK в Dockerfile) читает файл и выходит с кодом 1 и короткой
причиной, если есть проблема или файл давно не обновлялся (завис весь процесс). Docker помечает
контейнер unhealthy, а Monitor-bot, который и так следит за контейнерами сервера, пишет владельцу
вместе с причиной. Портов наружу не открываем: всё внутри сервера.
"""

import json
import os
import sys
import time
from pathlib import Path

WRITE_EVERY = 30
FILE_MAX_AGE = 180        # файл старше — бот завис целиком
ALERTS_MAX_AGE = 300      # тревоги не опрашивались дольше (и не меньше 3 периодов опроса) — проблема
FALLBACK_GRACE = 600      # на запасном источнике тревог дольше — проблема (короткие сбои не шумят)
MAX_REASON = 300


def path() -> Path:
    from .config import DB_PATH
    return DB_PATH.parent / "health.json"


def build(now: float, stuck: list[str], alerts_age: float, poll: int, source: str, primary: str,
          source_errs: dict[str, str], power: dict[str, str | None], fallback_age: float = 0) -> dict:
    """Снимок состояния. problems — то, из-за чего контейнер станет unhealthy;
    warnings — только для сведения (устаревший график бывает ночью и у самих облэнерго)."""
    problems: list[str] = []
    warnings: list[str] = []
    if stuck:
        problems.append("завис цикл: " + ", ".join(stuck))
    limit = max(ALERTS_MAX_AGE, 3 * poll + 30)
    if alerts_age > limit:
        err = source_errs.get(source)
        problems.append(f"тревоги не опрашиваются {int(alerts_age // 60)} мин ({source}"
                        + (f": {err}" if err else "") + ")")
    elif source != primary and fallback_age >= FALLBACK_GRACE:
        err = source_errs.get(primary)
        problems.append(f"тревоги с запасного источника {source} ({primary}"
                        + (f": {err}" if err else " недоступен") + ")")
    for name, problem in sorted(power.items()):
        if problem == "unreachable":
            problems.append(f"график не грузится: {name}")
        elif problem == "stale":
            warnings.append(f"график устарел: {name}")
    return {"time": now, "ok": not problems, "problems": problems, "warnings": warnings,
            "alerts_source": source, "alerts_age": round(alerts_age), "stuck": stuck}


def write(data: dict, p: Path | None = None):
    """Атомарно: healthcheck не прочитает полузаписанный файл."""
    p = p or path()
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def check(p: Path, now: float | None = None) -> tuple[bool, str]:
    """(всё ли хорошо, причина) по файлу состояния."""
    now = time.time() if now is None else now
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        age = now - float(data["time"])
    except FileNotFoundError:
        return False, "нет файла состояния (бот ещё не запустился?)"
    except (OSError, ValueError, KeyError, TypeError) as e:
        return False, f"файл состояния не читается: {type(e).__name__}"
    if age > FILE_MAX_AGE:
        return False, f"состояние не обновлялось {int(age)} с (бот завис?)"
    problems = [str(x) for x in data.get("problems") or []]
    if problems:
        return False, "; ".join(problems)[:MAX_REASON]
    return True, "ok"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ok, reason = check(Path(argv[0]) if argv else path())
    print(reason)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
