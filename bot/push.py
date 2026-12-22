"""Push-уведомления в Android-приложение через Firebase Cloud Messaging (HTTP v1).

Включается переменной FCM_KEY_FILE — путь к ключу сервисного аккаунта Firebase (JSON) внутри
контейнера, например /data/fcm-key.json. Без неё push выключен, лента приложения работает.

Токен доступа Google получаем сами (JWT, подписанный ключом сервисного аккаунта, RS256),
без google-auth: нужен только пакет cryptography. Сообщения — только data (без notification):
как показать уведомление, решает приложение (каналы, фильтр «Тільки тривоги»).
"""

import base64
import json
import logging
import time

import aiohttp

log = logging.getLogger("bot.push")

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
API = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
# высокий приоритет (будит телефон в Doze): тревоги, відбої и напоминания о свете — они привязаны ко времени
HIGH_KINDS = {"alert", "clear", "power"}
RETRY_DELAYS = (2, 5, 15, 30, 60)   # паузы (с) между повторами, если Google или сеть временно недоступны
TITLE_MAX = 100
DATA_MAX = 3800     # байт на весь data (ключи и значения): больше 4096 FCM отклоняет сообщение


def cut_bytes(text: str, limit: int) -> str:
    """Обрезать по байтам UTF-8 (русская буква — 2 байта), не разрывая знак."""
    raw = text.encode()
    if len(raw) <= limit:
        return text
    return raw[:max(0, limit - 3)].decode(errors="ignore") + "…"


def payload(msg_id: int, kind: str, text: str, chat: str | None,
            key: str | None = None, silent: bool = False, ts: float | None = None,
            test: bool = False) -> dict[str, str]:
    """data-сообщение FCM (все значения — строки): первая строка — заголовок, остальное — текст.
    key — ключ тревоги: відбій с тем же key заменяет уведомление о тревоге на телефоне;
    silent — тихие часы чата: уведомление без звука (кроме начала тревоги);
    ts — время сообщения (опоздавший push показывает его, а не время доставки);
    test — пробное: телефон показывает его при любых фильтрах по видам."""
    first, _, rest = text.strip().partition("\n")
    data = {"id": str(msg_id), "kind": kind, "title": first[:TITLE_MAX],
            "chat": (chat or "")[:TITLE_MAX],
            "key": key or "", "silent": "1" if silent else "0"}
    if ts is not None:
        data["ts"] = str(int(ts))
    if test:
        data["test"] = "1"
    used = sum(len(k.encode()) + len(v.encode()) for k, v in data.items()) + len("body")
    data["body"] = cut_bytes(rest.strip(), DATA_MAX - used)
    return data


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(key: dict, now: float) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": key["client_email"], "scope": SCOPE,
                              "aud": key.get("token_uri", "https://oauth2.googleapis.com/token"),
                              "iat": int(now), "exp": int(now) + 3600}).encode())
    private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    sig = private.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{head}.{claims}.{_b64(sig)}"


class Temporary(Exception):
    """Google временно не отвечает (5xx, 429) — стоит повторить."""


def is_temporary(status: int) -> bool:
    return status == 429 or status >= 500


class FCM:
    def __init__(self, key: dict, api: str = API):
        self.key = key
        self.project = key["project_id"]
        self.api = api.format(project=self.project)
        self.token_uri = key.get("token_uri", "https://oauth2.googleapis.com/token")
        self._token: tuple[str, float] | None = None

    @classmethod
    def from_file(cls, path: str) -> "FCM":
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    async def access_token(self, http: aiohttp.ClientSession) -> str:
        now = time.time()
        if self._token and self._token[1] - 60 > now:
            return self._token[0]
        form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": make_jwt(self.key, now)}
        async with http.post(self.token_uri, data=form, timeout=aiohttp.ClientTimeout(total=20)) as r:
            if is_temporary(r.status):
                raise Temporary(f"токен Google: HTTP {r.status}")
            body = await r.json(content_type=None)
            if r.status != 200 or "access_token" not in body:
                raise RuntimeError(f"токен Google: HTTP {r.status} {body.get('error', '')}")
        self._token = (body["access_token"], now + float(body.get("expires_in", 3600)))
        return self._token[0]

    async def send(self, http: aiohttp.ClientSession, device_token: str, data: dict[str, str]) -> str:
        """Одна попытка -> "ok", "gone" (токен телефона больше не действует — забыть),
        "retry" (сеть или Google временно не отвечают — повторить) или "error"."""
        try:
            bearer = await self.access_token(http)
            msg = {"message": {"token": device_token, "data": data, "android": {
                "priority": "HIGH" if data.get("kind") in HIGH_KINDS else "NORMAL", "ttl": "3600s"}}}
            async with http.post(self.api, json=msg, headers={"Authorization": f"Bearer {bearer}"},
                                 timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    return "ok"
                text = await r.text()
                if r.status == 401:
                    self._token = None
                if r.status == 404 or "UNREGISTERED" in text:
                    return "gone"
                log.warning("push: HTTP %s %s", r.status, text[:200])
                return "retry" if r.status == 401 or is_temporary(r.status) else "error"
        except (aiohttp.ClientError, TimeoutError, Temporary) as e:
            log.warning("push: %s", e or type(e).__name__)
            return "retry"
        except Exception as e:  # noqa: BLE001 — ключ, ключ; ленту и Telegram это не трогает
            log.warning("push: %s", e)
            return "error"
