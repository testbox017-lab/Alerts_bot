"""Утренняя сводка, тихие часы и статистика тревог (чистые функции, без сети и БД)."""

import re
from datetime import datetime, time, timedelta

from . import alerts, i18n

# ---------- время ----------
_HHMM_RE = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?$")


def parse_hhmm(s: str) -> str:
    """«7», «7:30», «07.30» → «07:30». ValueError, если не время."""
    m = _HHMM_RE.match(s.strip())
    if not m:
        raise ValueError(s)
    h, mi = int(m[1]), int(m[2] or 0)
    if h > 23 or mi > 59:
        raise ValueError(s)
    return f"{h:02d}:{mi:02d}"


def parse_quiet(s: str) -> str:
    """«23-7», «23:00–07:30» → «23:00-07:30»."""
    parts = re.split(r"\s*[-–]\s*", s.strip())
    if len(parts) != 2:
        raise ValueError(s)
    a, b = parse_hhmm(parts[0]), parse_hhmm(parts[1])
    if a == b:
        raise ValueError(s)
    return f"{a}-{b}"


def _t(hhmm: str) -> time:
    h, m = map(int, hhmm.split(":"))
    return time(h, m)


def in_quiet(spec: str | None, now: datetime) -> bool:
    """Попадает ли момент в тихие часы «23:00-07:00» (интервал может идти через полночь)."""
    if not spec:
        return False
    a, b = (_t(x) for x in spec.split("-"))
    t = now.time().replace(second=0, microsecond=0)
    return a <= t < b if a < b else t >= a or t < b


SUMMARY_WINDOW = timedelta(hours=1)   # если бот лежал, сводку шлём не позже чем через час


def summary_due(at: str | None, now: datetime) -> bool:
    """Пора слать утреннюю сводку: время наступило, но прошло не больше часа.
    (Если включили сводку в 10:00 на 07:00 — сегодня не шлём, придёт завтра.)"""
    if not at:
        return False
    start = datetime.combine(now.date(), _t(at), now.tzinfo)
    return start <= now < start + SUMMARY_WINDOW


# ---------- статистика тревог ----------
Row = tuple[dict, float, float | None]   # (тревога как у alerts.*, начало ts, конец ts или None)


def union(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def oblast_stats(rows: list[Row], oblast: str, raion: str | None,
                 since: float, until: float) -> tuple[int, float]:
    """(сколько раз была тревога, сколько секунд всего) в области/её районах из фильтра.
    Пересекающиеся тревоги (область + район) склеиваются в одну."""
    spans = []
    for a, s, e in rows:
        e = until if e is None else e
        if e <= since or s >= until or not alerts.matches(a, oblast, raion):
            continue
        spans.append((max(s, since), min(e, until)))
    merged = union(spans)
    return len(merged), sum(e - s for s, e in merged)


def fmt_duration(sec: float, lang: str | None = None) -> str:
    m = round(sec / 60)
    h, m = divmod(m, 60)
    if h and m:
        return i18n.t(lang, "dur_hm", h=h, m=m)
    return i18n.t(lang, "dur_h", h=h) if h else i18n.t(lang, "dur_m", m=m)


def clear_took(sec: float, nth: int, lang: str | None = None) -> str:
    """Строка под «відбоєм»: сколько длилась тревога и какая она за сутки в этом месте."""
    return i18n.t(lang, "clear_took", d=fmt_duration(max(sec, 60), lang), n=nth)


def count_word(n: int, lang: str | None = None) -> str:
    return i18n.plural(lang, n, "alert_1", "alert_2", "alert_5")


def stats_lines(rows: list[Row], oblasts: list[str], raion: str | None,
                since: float, until: float, lang: str | None = None,
                by_type: bool = False) -> list[str]:
    """Строка на область; by_type — под ней по строке на тип угрозы, если типов было больше одного."""
    lines = []
    for ob in oblasts:
        n, sec = oblast_stats(rows, ob, raion, since, until)
        name = i18n.oblast_short(ob, lang)
        lines.append(i18n.t(lang, "stat_line", name=name, n=n, word=count_word(n, lang),
                            dur=fmt_duration(sec, lang))
                     if n else i18n.t(lang, "stat_none", name=name))
        if by_type and n:
            per = []
            for typ in alerts.ALERT_TYPES:
                tn, tsec = oblast_stats([r for r in rows if r[0].get("alert_type") == typ],
                                        ob, raion, since, until)
                if tn:
                    per.append(i18n.t(lang, "stat_type", x=i18n.t(lang, typ), n=tn,
                                      word=count_word(tn, lang), dur=fmt_duration(tsec, lang)))
            if len(per) > 1:
                lines += per
    return lines


def stats_text(rows: list[Row], oblasts: list[str], raion: str | None,
               now: datetime, days: int, since_log: float | None, lang: str | None = None) -> str:
    """Статистика за сегодня (days=1, с 00:00) или за последние 7 дней."""
    if days == 1:
        start = datetime.combine(now.date(), time(0), now.tzinfo)
        title = i18n.t(lang, "stats_today")
    else:
        start = now - timedelta(days=days)
        title = i18n.t(lang, "stats_days", n=days)
    since = start.timestamp()
    text = title + ("\n" + i18n.t(lang, "stats_raion") if raion else "")
    text += "\n\n" + "\n".join(stats_lines(rows, oblasts, raion, since, now.timestamp(), lang,
                                          by_type=True))
    if since_log is None or since_log > since:
        first = datetime.fromtimestamp(since_log, now.tzinfo) if since_log else now
        text += "\n\n" + i18n.t(lang, "stats_since", x=f"{first:%d.%m %H:%M}")
    return text


def day_text(rows: list[Row], oblasts: list[str], raion: str | None, now: datetime,
             lang: str | None = None) -> str:
    """Тревоги за последние сутки (24 ч до момента сводки); идущие сейчас считаются до now."""
    start = now - timedelta(days=1)
    lines = stats_lines(rows, oblasts, raion, start.timestamp(), now.timestamp(), lang)
    if len(oblasts) == 1:
        lines = [ln.split(": ", 1)[1] for ln in lines]
    return i18n.t(lang, "day24", t=f"{start:%H:%M}") + ("\n" if len(lines) > 1 else "") + "\n".join(lines)
