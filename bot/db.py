"""SQLite: подписчики, ручные правки графика, кэш графиков, отправленные напоминания."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS subs (
    chat_id  INTEGER PRIMARY KEY,
    title    TEXT,
    oblast   TEXT,
    raion    TEXT,
    power    TEXT,
    queue    TEXT,
    remind   INTEGER NOT NULL DEFAULT 30
);
CREATE TABLE IF NOT EXISTS overrides (
    chat_id   INTEGER NOT NULL,
    day       TEXT NOT NULL,
    intervals TEXT NOT NULL,
    PRIMARY KEY (chat_id, day)
);
CREATE TABLE IF NOT EXISTS sched (
    power     TEXT NOT NULL,
    queue     TEXT NOT NULL,
    day       TEXT NOT NULL,
    intervals TEXT NOT NULL,
    PRIMARY KEY (power, queue, day)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS sent (
    chat_id INTEGER NOT NULL,
    key     TEXT NOT NULL,
    day     TEXT NOT NULL,
    PRIMARY KEY (chat_id, key)
);
CREATE TABLE IF NOT EXISTS alert_log (
    id     INTEGER PRIMARY KEY,
    key    TEXT NOT NULL,
    data   TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts   REAL
);
CREATE TABLE IF NOT EXISTS power_log (
    power   TEXT NOT NULL,
    queue   TEXT NOT NULL,
    day     TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    PRIMARY KEY (power, queue, day)
);
CREATE INDEX IF NOT EXISTS alert_log_open ON alert_log(key, end_ts);
CREATE TABLE IF NOT EXISTS app_devices (
    id         INTEGER PRIMARY KEY,
    chat_id    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    level      TEXT NOT NULL DEFAULT 'read',
    fcm        TEXT,
    created    REAL NOT NULL,
    last_seen  REAL,
    linked     INTEGER NOT NULL DEFAULT 1,
    qr_msg     INTEGER,
    via        TEXT
);
CREATE TABLE IF NOT EXISTS app_msgs (
    id      INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    ts      REAL NOT NULL,
    kind    TEXT,
    text    TEXT NOT NULL,
    key     TEXT,
    silent  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS app_msgs_chat ON app_msgs(chat_id, id);
"""
# столбцы, добавленные после первого запуска: (имя, определение)
SUB_COLUMNS_ADDED = [("summary", "TEXT"), ("quiet", "TEXT"), ("lang", "TEXT"), ("remind_on", "INTEGER"),
                     ("mute", "TEXT"), ("remind_up", "INTEGER"), ("topic", "INTEGER")]
SUB_COLS = "chat_id,title,oblast,raion,power,queue,remind,summary,quiet,lang,remind_on,mute,remind_up,topic"


@dataclass
class Sub:
    chat_id: int
    title: str | None
    oblast: str | None  # одна или несколько через запятую (до 5)
    raion: str | None
    power: str | None  # поставщики графиков через запятую (до 5), первый — главный: "chernihiv,kyiv"
    queue: str | None  # очереди с поставщиком: "chernihiv:1.1,kyiv:3.2" (старое "1.1" — у главного)
    remind: int                 # за сколько минут предупреждать об отключении, 0 — не предупреждать
    summary: str | None = None  # время утренней сводки «07:00» или None — выключена
    quiet: str | None = None    # тихие часы «23:00-07:00» или None
    lang: str | None = None     # язык чата "uk"/"ru"; None — украинский (как было до выбора языка)
    remind_on: int | None = None  # устарело (до remind_up): 0 — только об отключении; None/1 — и о включении
    mute: str | None = None     # типы тревог без уведомлений через запятую: "artillery_shelling,urban_fights"
    remind_up: int | None = None  # за сколько минут предупреждать о включении, 0 — не предупреждать

    topic: int | None = None    # тема группы-форума для рассылок (/topic); None — «General»

    @property
    def remind_back(self) -> int:
        """Минуты до включения света. None — чат из базы до разделения: как раньше,
        то же время, что перед отключением, если не был выключен переключатель remind_on."""
        if self.remind_up is not None:
            return self.remind_up
        return 0 if self.remind_on == 0 else self.remind

    @property
    def oblasts(self) -> list[str]:
        return [o for o in (self.oblast or "").split(",") if o]

    @property
    def muted(self) -> set[str]:
        return {m for m in (self.mute or "").split(",") if m}

    @property
    def powers(self) -> list[str]:
        return [p for p in (self.power or "").split(",") if p]

    @property
    def power_queues(self) -> dict[str, list[str]]:
        """{поставщик: [очереди]} в порядке выбора. Очередь без «поставщик:» — старый
        формат (до нескольких областей), она относится к главному поставщику."""
        res: dict[str, list[str]] = {p: [] for p in self.powers}
        main = self.powers[0] if self.powers else None
        for e in (self.queue or "").split(","):
            src, sep, q = e.rpartition(":")
            src = src if sep else main
            if q and src in res and q not in res[src]:
                res[src].append(q)
        return res

    def queues_of(self, src: str) -> list[str]:
        return self.power_queues.get(src, [])

    @property
    def main_power(self) -> str | None:
        return self.powers[0] if self.powers else None


def power_fields(pq: dict[str, list[str]]) -> dict[str, str | None]:
    """{поставщик: [очереди]} -> поля power/queue для DB.update."""
    queue = ",".join(f"{src}:{q}" for src, qs in pq.items() for q in qs)
    return {"power": ",".join(pq) or None, "queue": queue or None}


class DB:
    def __init__(self, path: Path | str = config.DB_PATH):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path)
        self.c.executescript(SCHEMA)
        have = {r[1] for r in self.c.execute("PRAGMA table_info(subs)")}
        for name, decl in SUB_COLUMNS_ADDED:
            if name not in have:
                self.c.execute(f"ALTER TABLE subs ADD COLUMN {name} {decl}")
                if name == "summary" and config.DEFAULT_SUMMARY:   # сводка включена и старым чатам
                    self.c.execute("UPDATE subs SET summary=?", (config.DEFAULT_SUMMARY,))
                if name == "remind_up":   # раньше «перед включенням» было то же время, что и перед отключением
                    self.c.execute("UPDATE subs SET remind_up = CASE WHEN remind_on=0 THEN 0 ELSE remind END")
        have = {r[1] for r in self.c.execute("PRAGMA table_info(app_devices)")}
        if "linked" not in have:
            # телефоны, подключённые до одноразовых QR-кодов, считаются подключёнными
            self.c.execute("ALTER TABLE app_devices ADD COLUMN linked INTEGER NOT NULL DEFAULT 1")
        if "qr_msg" not in have:
            self.c.execute("ALTER TABLE app_devices ADD COLUMN qr_msg INTEGER")
        if "via" not in have:
            self.c.execute("ALTER TABLE app_devices ADD COLUMN via TEXT")
        have = {r[1] for r in self.c.execute("PRAGMA table_info(app_msgs)")}
        if "key" not in have:       # ключ тревоги и тихие часы — для уведомлений на ПК (/events)
            self.c.execute("ALTER TABLE app_msgs ADD COLUMN key TEXT")
        if "silent" not in have:
            self.c.execute("ALTER TABLE app_msgs ADD COLUMN silent INTEGER NOT NULL DEFAULT 0")
        self._migrate_queues()
        self.c.commit()

    def _migrate_queues(self):
        """Очереди старого формата «1.1,3.2» (один поставщик на чат) -> «chernihiv:1.1,chernihiv:3.2».
        Повторный запуск ничего не меняет."""
        rows = self.c.execute(f"SELECT {SUB_COLS} FROM subs WHERE power IS NOT NULL "
                              "AND queue IS NOT NULL").fetchall()
        for r in rows:
            sub = Sub(*r)
            fields = power_fields(sub.power_queues)
            if fields["queue"] != sub.queue:
                self.c.execute("UPDATE subs SET queue=? WHERE chat_id=?", (fields["queue"], sub.chat_id))

    # ----- подписчики -----
    def get(self, chat_id: int) -> Sub | None:
        r = self.c.execute(f"SELECT {SUB_COLS} FROM subs WHERE chat_id=?", (chat_id,)).fetchone()
        return Sub(*r) if r else None

    def ensure(self, chat_id: int, title: str | None) -> Sub:
        self.c.execute("INSERT INTO subs(chat_id,title,remind,remind_up,summary) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title",
                       (chat_id, title, config.DEFAULT_REMIND, config.DEFAULT_REMIND,
                        config.DEFAULT_SUMMARY or None))
        self.c.commit()
        return self.get(chat_id)

    def update(self, chat_id: int, **fields):
        cols = ",".join(f"{k}=?" for k in fields)
        self.c.execute(f"UPDATE subs SET {cols} WHERE chat_id=?", (*fields.values(), chat_id))
        self.c.commit()

    def delete(self, chat_id: int):
        for t in ("subs", "overrides", "sent", "app_devices", "app_msgs"):
            self.c.execute(f"DELETE FROM {t} WHERE chat_id=?", (chat_id,))
        self.c.commit()

    def move_chat(self, old_id: int, new_id: int):
        """Группа стала супергруппой и получила новый chat_id — переносим всё на него."""
        for t in ("subs", "overrides", "sent", "app_devices", "app_msgs"):
            self.c.execute(f"UPDATE OR REPLACE {t} SET chat_id=? WHERE chat_id=?", (new_id, old_id))
        self.c.commit()

    def all(self) -> list[Sub]:
        return [Sub(*r) for r in self.c.execute(f"SELECT {SUB_COLS} FROM subs")]

    def used_sources(self) -> set[str]:
        return {p for (v,) in self.c.execute("SELECT DISTINCT power FROM subs WHERE power IS NOT NULL")
                for p in v.split(",") if p}

    # ----- общие настройки бота (первый источник тревог, владелец) -----
    def setting(self, key: str) -> str | None:
        r = self.c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_setting(self, key: str, value: str):
        self.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
        self.c.commit()

    # ----- сообщения, которые бот должен удалить позже (QR-коды /app add) -----
    # Хранятся в settings, чтобы удаление не терялось при перезапуске/деплое.
    def del_queue(self) -> list[tuple[int, int, float]]:
        try:
            return [(int(c), int(m), float(t)) for c, m, t in json.loads(self.setting("delete_queue") or "[]")]
        except (ValueError, TypeError):
            return []

    def del_add(self, chat_id: int, message_id: int, due: float):
        q = [x for x in self.del_queue() if x[:2] != (chat_id, message_id)] + [(chat_id, message_id, due)]
        self.set_setting("delete_queue", json.dumps(q))

    def del_done(self, chat_id: int, message_id: int):
        self.set_setting("delete_queue", json.dumps([x for x in self.del_queue() if x[:2] != (chat_id, message_id)]))

    # ----- кэш графиков из источников -----
    def sched_get(self, power: str, queue: str) -> dict[str, list]:
        return {d: json.loads(iv) for d, iv in self.c.execute(
            "SELECT day,intervals FROM sched WHERE power=? AND queue=?", (power, queue))}

    def sched_day(self, power: str, day: str) -> dict[str, list]:
        """Все очереди источника на день: {queue: intervals}."""
        return {q: json.loads(iv) for q, iv in self.c.execute(
            "SELECT queue,intervals FROM sched WHERE power=? AND day=?", (power, day))}

    def sched_has(self, power: str) -> bool:
        return self.c.execute("SELECT 1 FROM sched WHERE power=? LIMIT 1", (power,)).fetchone() is not None

    def sched_put(self, power: str, queue: str, day: str, intervals: list):
        self.c.execute("INSERT OR REPLACE INTO sched VALUES(?,?,?,?)",
                       (power, queue, day, json.dumps(intervals)))

    # ----- ручные правки -----
    def overrides(self, chat_id: int) -> dict[str, list]:
        return {d: json.loads(iv) for d, iv in self.c.execute(
            "SELECT day,intervals FROM overrides WHERE chat_id=?", (chat_id,))}

    def override_put(self, chat_id: int, day: str, intervals: list):
        self.c.execute("INSERT OR REPLACE INTO overrides VALUES(?,?,?)",
                       (chat_id, day, json.dumps(intervals)))
        self.c.commit()

    def override_clear(self, chat_id: int, day: str | None = None):
        if day:
            self.c.execute("DELETE FROM overrides WHERE chat_id=? AND day=?", (chat_id, day))
        else:
            self.c.execute("DELETE FROM overrides WHERE chat_id=?", (chat_id,))
        self.c.commit()

    # ----- итоговый график подписчика -----
    def schedule_for(self, sub: Sub, from_day: str, src: str | None = None,
                     queue: str | None = None) -> dict[str, list]:
        """График одной очереди (по умолчанию первой очереди главного поставщика).
        Ручные правки /svet действуют только на главного поставщика (или без поставщика)."""
        if src is None:
            src = sub.main_power
        if queue is None and src:
            queue = (sub.queues_of(src) or [None])[0]
        base = self.sched_get(src, queue) if src and queue else {}
        if src in (None, "", sub.main_power):
            base.update(self.overrides(sub.chat_id))
        return {d: iv for d, iv in sorted(base.items()) if d >= from_day}

    def schedules_for(self, sub: Sub, from_day: str) -> dict[tuple[str, str], dict[str, list]]:
        """{(поставщик, очередь): {day: intervals}} по всем выбранным очередям всех областей.
        Если у главного поставщика нет очередей, ручные правки — под ключом ("", "")."""
        res = {(src, q): self.schedule_for(sub, from_day, src, q)
               for src, qs in sub.power_queues.items() for q in qs}
        if not sub.queues_of(sub.main_power or ""):
            manual = self.schedule_for(sub, from_day, "")
            if manual:
                res = {("", ""): manual, **res}
        return res

    # ----- напоминания -----
    def was_sent(self, chat_id: int, key: str) -> bool:
        return self.c.execute("SELECT 1 FROM sent WHERE chat_id=? AND key=?",
                              (chat_id, key)).fetchone() is not None

    def mark_sent(self, chat_id: int, key: str, day: str, commit: bool = True):
        self.c.execute("INSERT OR IGNORE INTO sent VALUES(?,?,?)", (chat_id, key, day))
        if commit:
            self.c.commit()

    def cleanup(self, before_day: str):
        # отметки «о тревоге сообщили» (al|…) живут, пока идёт тревога, — их чистит alerts_loop
        self.c.execute("DELETE FROM sent WHERE day<? AND key NOT LIKE 'al|%'", (before_day,))
        self.c.execute("DELETE FROM overrides WHERE day<?", (before_day,))
        self.c.execute("DELETE FROM sched WHERE day<?", (before_day,))
        self.c.commit()

    # ----- какие тревоги чат получил (відбій шлём только по ним) -----
    def alert_marks_drop(self, keys):
        """Тревоги закончились — отметки «о тревоге сообщили» больше не нужны."""
        self.c.executemany("DELETE FROM sent WHERE key=?", [("al|" + k,) for k in keys])

    def alert_marks_prune(self, active):
        """Убрать отметки тревог, которых уже нет (закончились, пока бот лежал)."""
        active = {"al|" + k for k in active}
        stale = [(k,) for (k,) in self.c.execute("SELECT DISTINCT key FROM sent WHERE key LIKE 'al|%'")
                 if k not in active]
        self.c.executemany("DELETE FROM sent WHERE key=?", stale)
        self.c.commit()

    # ----- часы без света по графику (для итогов недели) -----
    def power_log_put(self, src: str, queue: str, day: str, minutes: int):
        self.c.execute("INSERT OR REPLACE INTO power_log VALUES(?,?,?,?)", (src, queue, day, minutes))

    def power_log_sum(self, src: str, queue: str, first: str, last: str) -> tuple[int, int]:
        """(минут без света, дней с данными) за дни first..last включительно."""
        m, n = self.c.execute("SELECT COALESCE(SUM(minutes),0), COUNT(*) FROM power_log "
                              "WHERE power=? AND queue=? AND day>=? AND day<=?",
                              (src, queue, first, last)).fetchone()
        return m, n

    def power_log_cleanup(self, before_day: str):
        self.c.execute("DELETE FROM power_log WHERE day<?", (before_day,))

    # ----- журнал тревог (для статистики и утренней сводки) -----
    def alerts_sync(self, current: dict[str, dict], ts: float,
                    gone_at: float | None = None) -> dict[str, tuple[float, float, int]]:
        """Сверить журнал со снимком активных тревог: новые — открыть, пропавшие — закрыть.
        После перезапуска бота так же: тревоги, закончившиеся, пока бот лежал, закрываются
        моментом gone_at (последний удачный опрос до перезапуска).
        Возвращает закрытые тревоги: ключ → (начало, конец, какая по счёту за сутки
        начала тревоги в этом месте, по Киеву) — для строки в «відбої»."""
        closed: dict[str, tuple[float, float, int]] = {}
        open_rows = {k: s for k, s in self.c.execute(
            "SELECT key,start_ts FROM alert_log WHERE end_ts IS NULL")}
        open_keys = set(open_rows)
        for k in open_keys - current.keys():
            end = gone_at or ts
            self.c.execute("UPDATE alert_log SET end_ts=? WHERE key=? AND end_ts IS NULL", (end, k))
            start = open_rows[k]
            day0 = datetime.fromtimestamp(start, config.TZ).replace(
                hour=0, minute=0, second=0, microsecond=0).timestamp()
            (nth,) = self.c.execute(
                "SELECT COUNT(*) FROM alert_log WHERE key=? AND start_ts>=? AND start_ts<=?",
                (k, day0, start)).fetchone()
            closed[k] = (start, end, nth)
        for k in current.keys() - open_keys:
            a = current[k]
            data = {f: a.get(f) for f in ("location_title", "location_oblast", "location_type",
                                          "location_raion", "alert_type")}
            self.c.execute("INSERT INTO alert_log(key,data,start_ts) VALUES(?,?,?)",
                           (k, json.dumps(data, ensure_ascii=False), ts))
        self.c.execute("INSERT OR REPLACE INTO settings VALUES('alerts_seen', ?)", (str(ts),))
        self.c.commit()
        return closed

    def open_alerts(self) -> dict[str, dict]:
        """Тревоги, открытые в журнале (снимок последнего опроса перед перезапуском)."""
        return {k: json.loads(d) for k, d in self.c.execute(
            "SELECT key,data FROM alert_log WHERE end_ts IS NULL")}

    def rekey_open_alerts(self, key_fn):
        """Пересчитать ключи открытых тревог (формат ключа поменялся), чтобы после
        обновления они не закрылись и не открылись заново."""
        for rid, k, d in self.c.execute(
                "SELECT id,key,data FROM alert_log WHERE end_ts IS NULL").fetchall():
            new = key_fn(json.loads(d))
            if new != k:
                self.c.execute("UPDATE alert_log SET key=? WHERE id=?", (new, rid))
        self.c.commit()

    def alert_rows(self, since: float) -> list[tuple[dict, float, float | None]]:
        return [(json.loads(d), s, e) for d, s, e in self.c.execute(
            "SELECT data,start_ts,end_ts FROM alert_log WHERE end_ts IS NULL OR end_ts>?", (since,))]

    def alert_log_since(self) -> float | None:
        r = self.c.execute("SELECT MIN(start_ts) FROM alert_log").fetchone()
        return r[0] if r else None

    def alert_log_cleanup(self, before: float):
        self.c.execute("DELETE FROM alert_log WHERE end_ts IS NOT NULL AND end_ts<?", (before,))
        self.c.commit()

    # ----- Android-приложение: устройства и лента сообщений -----
    def app_add(self, chat_id: int, name: str, token_hash: str, ts: float):
        """Новое устройство чата; устройство с тем же именем заменяется (новый QR).
        linked=0: токен из QR ещё не обменян на постоянный (POST /api/v1/link)."""
        self.c.execute("DELETE FROM app_devices WHERE chat_id=? AND name=?", (chat_id, name))
        self.c.execute("INSERT INTO app_devices(chat_id,name,token_hash,created,linked) VALUES(?,?,?,?,0)",
                       (chat_id, name, token_hash, ts))
        self.c.commit()

    def app_devices(self, chat_id: int) -> list[dict]:
        cols = ("id", "chat_id", "name", "level", "fcm", "created", "last_seen")
        return [dict(zip(cols, r)) for r in self.c.execute(
            f"SELECT {','.join(cols)} FROM app_devices WHERE chat_id=? ORDER BY created", (chat_id,))]

    def app_by_hash(self, token_hash: str) -> dict | None:
        cols = ("id", "chat_id", "name", "level", "fcm", "created", "last_seen", "linked", "qr_msg", "via")
        r = self.c.execute(f"SELECT {','.join(cols)} FROM app_devices WHERE token_hash=?",
                           (token_hash,)).fetchone()
        return dict(zip(cols, r)) if r else None

    def app_relink(self, device_id: int, token_hash: str):
        """Токен из QR обменян на постоянный: старый (из QR) больше не действует."""
        self.c.execute("UPDATE app_devices SET token_hash=?, linked=1, qr_msg=NULL WHERE id=?",
                       (token_hash, device_id))
        self.c.commit()

    def app_qr_msg(self, chat_id: int, name: str, message_id: int):
        """Сообщение с QR-кодом устройства: удалить сразу, как телефон подключится."""
        self.c.execute("UPDATE app_devices SET qr_msg=? WHERE chat_id=? AND name=?", (message_id, chat_id, name))
        self.c.commit()

    def app_via(self, device_id: int, via: str):
        """Как телефон подключён: net — прямо по Tailscale, web — по HTTPS-адресу Funnel."""
        self.c.execute("UPDATE app_devices SET via=? WHERE id=?", (via, device_id))
        self.c.commit()

    def app_seen(self, device_id: int, ts: float):
        self.c.execute("UPDATE app_devices SET last_seen=? WHERE id=?", (ts, device_id))
        self.c.commit()

    def app_revoke(self, chat_id: int, name: str) -> bool:
        cur = self.c.execute("DELETE FROM app_devices WHERE chat_id=? AND name=?", (chat_id, name))
        self.c.commit()
        return cur.rowcount > 0

    def app_fcm(self, device_id: int, token: str | None):
        """Токен FCM телефона (None — push не слать). Токен — это одно установленное приложение:
        если его подключили заново (другое имя или чат), у прежней записи токен убираем, иначе
        push приходил бы дважды или из старого чата."""
        if token:
            self.c.execute("UPDATE app_devices SET fcm=NULL WHERE fcm=? AND id<>?", (token, device_id))
        self.c.execute("UPDATE app_devices SET fcm=? WHERE id=?", (token, device_id))
        self.c.commit()

    def app_fcm_gone(self, device_id: int, token: str):
        """Токен больше не действует. Если телефон уже прислал новый, его не трогаем."""
        self.c.execute("UPDATE app_devices SET fcm=NULL WHERE id=? AND fcm=?", (device_id, token))
        self.c.commit()

    def app_push_targets(self, chat_id: int) -> list[tuple[int, str]]:
        return list(self.c.execute("SELECT id, fcm FROM app_devices WHERE chat_id=? AND fcm IS NOT NULL",
                                   (chat_id,)))

    def app_level(self, chat_id: int, name: str, level: str) -> bool:
        """Уровень доступа телефона: read — только смотреть, full — ещё и менять настройки."""
        cur = self.c.execute("UPDATE app_devices SET level=? WHERE chat_id=? AND name=?", (level, chat_id, name))
        self.c.commit()
        return cur.rowcount > 0

    def app_chats(self) -> set[int]:
        return {c for (c,) in self.c.execute("SELECT DISTINCT chat_id FROM app_devices")}

    def app_msg_put(self, chat_id: int, ts: float, kind: str, text: str, keep: int,
                    key: str | None = None, silent: bool = False) -> int:
        """-> id сообщения (по нему push открывает его в приложении)."""
        cur = self.c.execute("INSERT INTO app_msgs(chat_id,ts,kind,text,key,silent) VALUES(?,?,?,?,?,?)",
                             (chat_id, ts, kind, text, key, int(silent)))
        msg_id = cur.lastrowid
        self.c.execute("DELETE FROM app_msgs WHERE chat_id=? AND id NOT IN "
                       "(SELECT id FROM app_msgs WHERE chat_id=? ORDER BY id DESC LIMIT ?)",
                       (chat_id, chat_id, keep))
        self.c.commit()
        return msg_id

    def app_events(self, chat_id: int, after: int, limit: int) -> list[dict]:
        """Сообщения чата новее after, от старых к новым, с ключом тревоги и признаком «без звука»."""
        return [{"id": i, "ts": ts, "kind": k, "text": t, "key": key, "silent": bool(s)}
                for i, ts, k, t, key, s in self.c.execute(
                    "SELECT id,ts,kind,text,key,silent FROM app_msgs WHERE chat_id=? AND id>? ORDER BY id LIMIT ?",
                    (chat_id, after, limit))]

    def app_last_msg(self, chat_id: int) -> int:
        return self.c.execute("SELECT COALESCE(MAX(id),0) FROM app_msgs WHERE chat_id=?", (chat_id,)).fetchone()[0]

    def app_msgs(self, chat_id: int, after: int = 0, limit: int = 100) -> list[dict]:
        """Сообщения чата новее after, от новых к старым."""
        return [{"id": i, "ts": ts, "kind": k, "text": t} for i, ts, k, t in self.c.execute(
            "SELECT id,ts,kind,text FROM app_msgs WHERE chat_id=? AND id>? ORDER BY id DESC LIMIT ?",
            (chat_id, after, limit))]

    def commit(self):
        self.c.commit()
