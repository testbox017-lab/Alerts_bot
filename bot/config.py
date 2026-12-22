import os
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Kyiv")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ALERTS_TOKEN = os.environ.get("ALERTS_TOKEN", "")          # alerts.in.ua
UKRAINEALARM_TOKEN = os.environ.get("UKRAINEALARM_TOKEN", "")  # api.ukrainealarm.com
# Источники тревог по приоритету: alertsinua (нужен ALERTS_TOKEN),
# ukrainealarm (нужен UKRAINEALARM_TOKEN), mirror (siren.pp.ua, без ключа, всегда
# последний). Источники без ключа пропускаются. ALERTS_SOURCE ставит выбранный
# источник первым в цепочке.
# Первый источник можно сменить и из бота (⚙️ Налаштування → 📡 Джерело тривог),
# выбор хранится в БД и важнее ALERTS_SOURCE.
_AVAILABLE = [s for s, ok in (("alertsinua", ALERTS_TOKEN), ("ukrainealarm", UKRAINEALARM_TOKEN)) if ok]
SOURCES = [*_AVAILABLE, "mirror"]   # из чего можно выбирать первый источник


def make_chain(first: str) -> list[str]:
    return list(dict.fromkeys([first, *SOURCES]))


ALERTS_SOURCE = os.environ.get("ALERTS_SOURCE", "").strip().lower() or SOURCES[0]
if ALERTS_SOURCE not in SOURCES:   # опечатка или источник без ключа — берём порядок по умолчанию
    ALERTS_SOURCE = SOURCES[0]
ALERTS_CHAIN = make_chain(ALERTS_SOURCE)
# Telegram user id тех, кто может менять источник тревог (через запятую). Если пусто —
# владельцем становится первый, кто отправит боту /source в личке (сохраняется в БД).
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x}
DB_PATH = Path(os.environ.get("DB_PATH", "data/bot.db"))

# alerts.in.ua просит не чаще ~8 запросов в минуту на токен
ALERTS_POLL_SECONDS = int(os.environ.get("ALERTS_POLL_SECONDS", "30"))
# ключ ukrainealarm пускает ~1 запрос в минуту: пока работаем с него, опрашиваем не чаще
UKRAINEALARM_POLL_SECONDS = int(os.environ.get("UKRAINEALARM_POLL_SECONDS", "60"))
POWER_POLL_SECONDS = int(os.environ.get("POWER_POLL_SECONDS", "600"))
# Предупреждать подписчиков, если график не грузится дольше N минут
# или источник не обновлялся дольше N часов (обычно он обновляется хотя бы раз в сутки)
POWER_UNREACHABLE_MIN = int(os.environ.get("POWER_UNREACHABLE_MIN", "60"))
POWER_STALE_HOURS = int(os.environ.get("POWER_STALE_HOURS", "26"))
DEFAULT_REMIND = int(os.environ.get("DEFAULT_REMIND", "30"))
# Утренняя сводка (график на сегодня + тревоги за ночь) для НОВЫХ чатов: время «07:00»
# или пусто — выключена. Каждый чат меняет её сам (⚙️ → ☀️ Ранкове зведення, /summary).
DEFAULT_SUMMARY = os.environ.get("DEFAULT_SUMMARY", "07:00").strip()
# Сколько дней хранить журнал тревог для статистики (/stats)
ALERT_LOG_DAYS = int(os.environ.get("ALERT_LOG_DAYS", "31"))
# "можливе відключення" (mfirst/msecond) считать отключением
POSSIBLE_AS_OFF = os.environ.get("POSSIBLE_AS_OFF", "1") == "1"

# Рассылка (bot/sender.py): сообщений в секунду на весь бот (лимит Telegram ~30),
# сколько отправок одновременно, сколько попыток при ответе 429 Too Many Requests
SEND_RATE = float(os.environ.get("SEND_RATE", "25"))
SEND_CONCURRENCY = int(os.environ.get("SEND_CONCURRENCY", "20"))
SEND_ATTEMPTS = int(os.environ.get("SEND_ATTEMPTS", "5"))

# Резервная копия базы (bot/backup.py): раз в сутки в BACKUP_HOUR (по Киеву) копия в
# data/backups (хранится BACKUP_KEEP последних) и файл владельцу бота в Telegram
# (ADMIN_IDS или тот, кто первым отправил /source). BACKUP_HOUR=-1 — выключить.
BACKUP_HOUR = int(os.environ.get("BACKUP_HOUR", "4"))
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "14"))
BACKUP_TELEGRAM = os.environ.get("BACKUP_TELEGRAM", "1") == "1"

# Внешний пульс (healthchecks.io и похожие): раз в HEALTHCHECK_INTERVAL секунд бот открывает
# HEALTHCHECK_URL, если все фоновые циклы живы. Завис цикл — уходит HEALTHCHECK_URL/fail, завис
# весь процесс — пульс пропадает. В обоих случаях сервис сам пишет владельцу. Пусто — выключено.
HEALTHCHECK_URL = os.environ.get("HEALTHCHECK_URL", "").strip().rstrip("/")
HEALTHCHECK_INTERVAL = max(30, int(os.environ.get("HEALTHCHECK_INTERVAL", "60")))

# HTTP API для Android-приложения (bot/api.py). API_PORT пусто или 0 — API выключен и
# команда /app не работает. API_HOST — на каком адресе слушать внутри контейнера; наружу
# порт открывается только в приватную сеть (Tailscale), см. README. API_PUBLIC_URL —
# адрес API, как его видит телефон (http://<имя-или-IP-сервера-в-tailnet>:<порт>), он
# попадает в QR-код; пусто — приложение спросит адрес само.
API_PORT = int(os.environ.get("API_PORT", "0") or 0)
API_HOST = os.environ.get("API_HOST", "0.0.0.0").strip() or "0.0.0.0"
API_PUBLIC_URL = os.environ.get("API_PUBLIC_URL", "").strip().rstrip("/")
# Публичный адрес через Tailscale Funnel (https://<сервер>.<tailnet>.ts.net) для отдельного
# приложения «Funnel», которому не нужен Tailscale на телефоне. Попадает в QR-код вторым адресом.
# Пусто — запросы, пришедшие через Funnel, бот отклоняет (403), даже если Funnel включён на сервере.
API_FUNNEL_URL = os.environ.get("API_FUNNEL_URL", "").strip().rstrip("/")
# 0 — телефоны, подключённые через Funnel, только смотрят, даже после /app full.
API_FUNNEL_ACTIONS = os.environ.get("API_FUNNEL_ACTIONS", "1").strip() not in ("0", "false", "no")
# Push в приложение через Firebase: путь к ключу сервисного аккаунта (JSON) внутри контейнера,
# например /data/fcm-key.json. Пусто — push выключен (лента в приложении работает и без него).
FCM_KEY_FILE = os.environ.get("FCM_KEY_FILE", "").strip()

# Версия для проверки связи (/ping): коммит и дата сборки. В Docker-образ их кладёт
# GitHub Actions (build-args GIT_SHA, BUILD_DATE); локально — «dev».
BOT_VERSION = os.environ.get("BOT_VERSION", "").strip() or "dev"
BOT_BUILD_DATE = os.environ.get("BOT_BUILD_DATE", "").strip()
