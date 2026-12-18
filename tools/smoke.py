"""Проверка готового Docker-образа перед деплоем (запускается в CI внутри образа).

    docker run --rm -i ghcr.io/testbox017-lab/alerts_bot python - < tools/smoke.py

Без сети и без Telegram: все модули импортируются, база создаётся и мигрирует,
карта рисуется со шрифтом (fonts-dejavu-core), данные карты на месте, QR-код для /app.
Падает с ненулевым кодом, если в образе чего-то не хватает.
"""

import sys
import tempfile
from pathlib import Path


def main() -> int:
    from bot import alertmap, i18n, main as _main  # noqa: F401  — импорт всех зависимостей
    from bot.db import DB

    with tempfile.TemporaryDirectory() as tmp:
        db = DB(Path(tmp) / "bot.db")
        db.ensure(1, "smoke")
        assert db.get(1) is not None
        db.c.close()

    assert alertmap._font(12) is not None, "нет шрифта DejaVu — подписи на карте пропадут"
    assert alertmap.hromadas(), "нет bot/geo/hromadas.json.gz"
    png = alertmap.render({"Чернігівська область": "whole"}, lang="uk", when="04.12.2026 12:00")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 10_000, "карта не нарисовалась"
    ob = {"location_title": "Чернігівська область", "location_oblast": "Чернігівська область",
          "location_type": "oblast", "alert_type": "air_raid"}
    gif = alertmap.animate([(ob, 0, 3600)], 0, 7200, lang="uk", label=str)
    assert gif[:6] == b"GIF89a", "анимация не нарисовалась"
    assert i18n.t("ru", "no_alerts")
    from bot import applink
    assert applink.qr_png(applink.link_uri("smoke"))[:4] == b"\x89PNG", "нет qrcode — /app add не пришлёт QR"
    import cryptography.hazmat.primitives.asymmetric.padding  # noqa: F401 — подпись JWT для push (bot/push.py)
    print(f"smoke ok: карта {len(png) // 1024} КБ, анимация {len(gif) // 1024} КБ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
