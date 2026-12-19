"""Привязка Android-приложения к чату: токены устройств, QR-код, вид сообщения.

Приложение — «второй экран» Telegram-чата. Команда /app add <имя> в чате выдаёт
токен устройства QR-кодом; в базе хранится только sha256 от токена, сам токен знает
лишь телефон. По токену API (bot/api.py) отдаёт данные этого чата.
"""

import hashlib
import html
import io
import re
import secrets
from urllib.parse import urlencode

MAX_DEVICES = 10          # устройств на чат
QR_TTL = 300              # через сколько секунд удалить сообщение с QR-кодом
MSG_KEEP = 300            # сколько последних сообщений бота хранить для ленты приложения
SCHEME = "alertsvitlo"    # схема ссылки в QR: alertsvitlo://link?t=<токен>&u=<адрес в tailnet>&f=<адрес Funnel>
LINK_TTL = QR_TTL + 300   # за сколько секунд после /app add токен из QR нужно обменять через Funnel

_NAME_RE = re.compile(r"^[\w .\-]{1,32}$")


def new_token() -> str:
    """Токен устройства: 256 бит, URL-safe base64 (43 символа)."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(raw: str | None) -> str | None:
    """Имя устройства из /app add <имя>: буквы, цифры, пробел, точка, дефис, до 32 символов."""
    name = " ".join((raw or "").split())
    return name if name and _NAME_RE.match(name) else None


def link_uri(token: str, url: str = "", funnel: str = "") -> str:
    """Что зашито в QR-код. u — адрес в tailnet (основное приложение), f — публичный адрес
    Tailscale Funnel (приложение «Funnel»). Пустой адрес не пишем — приложение спросит его.
    Старое приложение параметр f не знает и просто его не читает."""
    q = {"t": token}
    if url:
        q["u"] = url
    if funnel:
        q["f"] = funnel
    return f"{SCHEME}://link?{urlencode(q)}"


def qr_caption(head: str, same: str, uri: str) -> str:
    """Подпись к QR (HTML): текст + ссылка моноширинным шрифтом — в Telegram нажатие на неё
    копирует ссылку, чтобы подключить приложение на том же телефоне, где открыт чат."""
    return f"{html.escape(head)}\n\n{html.escape(same)}\n<code>{html.escape(uri)}</code>"


def qr_png(data: str) -> bytes:
    import qrcode   # только для /app add, чтобы бот без пакета не падал при импорте

    img = qrcode.make(data, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


# Вид сообщения по первому значку текста (значки одинаковые на обоих языках).
# Позже бот будет передавать вид явно; сообщение без знакомого значка считаем тревогой —
# лучше лишний громкий звук, чем пропущенная тревога.
KINDS = ("alert", "clear", "power", "schedule", "report", "action")
_ICON_KIND = {
    "✅": "clear",
    "🔌": "power", "💡": "power",
    "📋": "schedule", "⚠️": "schedule", "⚠": "schedule",
    "☀️": "report", "☀": "report", "📅": "report", "📊": "report",
    "🔔": "action", "📱": "action",
}


def kind_of(text: str) -> str:
    s = (text or "").lstrip()
    for icon, kind in _ICON_KIND.items():
        if s.startswith(icon):
            return kind
    return "alert"
