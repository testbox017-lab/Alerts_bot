"""Фильтр районов и громад (/raion): хранение, проверка тревоги, дерево для кнопок.

Фильтр чата хранится в subs.raion строкой через запятую. Элементы двух видов:
- «Ніжинський, Бахмацька» — введено вручную командой /raion: действует на все
  области чата, ищется как подстрока (как было до кнопок);
- «Чернігівська область/Ніжинський район» — весь район из кнопок,
  «Чернігівська область/Ніжинський район/Бахмацька територіальна громада» — одна
  громада (район нужен, чтобы ловить и тревоги на весь этот район),
  «Чернігівська область//<громада>» — громада без района в справочнике.
Кнопочный фильтр действует только на свою область: область чата, где ничего не
выбрано (и нет ручного фильтра), получает все свои тревоги.
Тревоги на всю область приходят всегда.
"""

import re
from typing import NamedTuple

from . import i18n

SEP = "/"


class Entry(NamedTuple):
    oblast: str | None   # None — ручной фильтр на все области
    raion: str            # для ручного — сам текст
    hromada: str = ""

    def dump(self) -> str:
        if self.oblast is None:
            return self.raion
        return SEP.join([self.oblast, self.raion] + ([self.hromada] if self.hromada else []))


def _norm(s: str | None) -> str:
    return (s or "").replace(" ", "").lower()


def _apos(s: str) -> str:
    return s.lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")


_SUFFIXES = (" територіальна громада", " міська громада", " селищна громада",
             " сільська громада", " громада", " район")


def stem(name: str) -> str:
    """«Бахмацька територіальна громада» -> «бахмацька», «Ніжинський район» -> «ніжинський».
    Названия в alerts.in.ua и ukrainealarm могут чуть отличаться окончанием, поэтому
    сравниваем по основе."""
    s = _apos(name).strip()
    for suf in _SUFFIXES:
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s.removeprefix("м. ").strip()


def _has(st: str, text: str | None) -> bool:
    """Основа встречается в тексте с начала слова («іванівська» не ловит «новоіванівська»)."""
    return bool(st) and re.search(r"(?<![\w'])" + re.escape(st), _apos(text or "")) is not None


def parse(raion: str | None) -> list[Entry]:
    out = []
    for part in (raion or "").split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split(SEP)
        if len(bits) in (2, 3) and bits[0].strip():
            out.append(Entry(bits[0].strip(), bits[1].strip(), bits[2].strip() if len(bits) == 3 else ""))
        else:
            out.append(Entry(None, part))
    return out


def dump(entries: list[Entry]) -> str | None:
    return ",".join(e.dump() for e in entries) or None


def for_oblast(entries: list[Entry], oblast: str) -> list[Entry]:
    ob = _norm(oblast)
    return [e for e in entries if e.oblast is None or _norm(e.oblast) == ob]


def match_entry(e: Entry, a: dict) -> bool:
    title = a.get("location_title", "")
    if e.oblast is None:   # ручной фильтр — как раньше, подстрока
        f = e.raion.lower()
        return f in f'{title} {a.get("location_raion") or ""}'.lower()
    if not e.hromada:      # весь район: сам район и все его громады
        st = stem(e.raion)
        return _has(st, title) or _has(st, a.get("location_raion"))
    if _has(stem(e.hromada), title):
        return True
    # тревога на весь район, где лежит громада
    return bool(e.raion) and a.get("location_type") == "raion" and _has(stem(e.raion), title)


# ---------- правка фильтра кнопками ----------
def selected(raion: str | None, oblast: str) -> list[Entry]:
    ob = _norm(oblast)
    return [e for e in parse(raion) if e.oblast is not None and _norm(e.oblast) == ob]


def toggle(raion: str | None, oblast: str, r: str, h: str = "") -> str | None:
    entries = parse(raion)
    e = Entry(oblast, r, h)
    if e in entries:
        entries.remove(e)
    else:
        entries.append(e)
    return dump(entries)


def clear_oblast(raion: str | None, oblast: str) -> str | None:
    ob = _norm(oblast)
    return dump([e for e in parse(raion) if e.oblast is None or _norm(e.oblast) != ob])


def keep_oblasts(raion: str | None, oblasts: list[str]) -> str | None:
    """Убрать выбор по областям, которых у чата больше нет."""
    keep = {_norm(o) for o in oblasts}
    return dump([e for e in parse(raion) if e.oblast is None or _norm(e.oblast) in keep])


def picked(raion: str | None) -> dict[str, list[list[str]]]:
    """Выбор кнопками для приложения: {область: [[район, громада], ...]}, громада "" — весь район."""
    out: dict[str, list[list[str]]] = {}
    for e in parse(raion):
        if e.oblast is not None:
            out.setdefault(e.oblast, []).append([e.raion, e.hromada])
    return out


def typed(raion: str | None) -> list[str]:
    """Элементы ручного фильтра (/raion текст)."""
    return [e.raion for e in parse(raion) if e.oblast is None]


def set_oblast(raion: str | None, oblast: str, pairs: list, tree: "Tree | None") -> str | None:
    """Заменить выбор одной области списком [[район, громада], ...] из приложения; пустой — вся область.
    Названия — только из справочника (или уже выбранные раньше): с опечаткой чат молча
    остался бы без тревог. Весь район заменяет свои громады. ValueError — неверный список."""
    old = selected(raion, oblast)
    known = (tree or {}).get(oblast, {})
    new: list[Entry] = []
    for p in pairs if isinstance(pairs, list) else [None]:
        if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p) and any(p)):
            raise ValueError("bad_raions")
        e = Entry(oblast, *p)
        ok = e.hromada in known.get(e.raion, []) if e.hromada else e.raion in known
        if e not in old and not ok:
            raise ValueError("bad_raions")
        if e not in new:
            new.append(e)
    whole = {e.raion for e in new if not e.hromada}
    new = [e for e in new if not (e.hromada and e.raion in whole)]
    if set(new) == set(old):
        return raion
    rest = [e for e in parse(raion) if e not in old]
    return dump(rest + new)


def short(name: str) -> str:
    return name.replace(" територіальна громада", " громада")


def describe(raion: str | None, oblasts: list[str], lang: str | None) -> str:
    """Для /settings: «Чернігівська обл.: Ніжинський район, Бахмацька громада»."""
    entries = parse(raion)
    parts = []
    for ob in oblasts:
        names = [short(e.hromada or e.raion) for e in selected(raion, ob)]
        if names:
            parts.append(f"{i18n.oblast_short(ob, lang)}: {', '.join(names)}")
    typed = [e.raion for e in entries if e.oblast is None]
    if typed:
        parts.append(i18n.t(lang, "rn_typed_short", x=", ".join(typed)))
    return "; ".join(parts) or i18n.t(lang, "whole_oblast")


# ---------- справочник для кнопок ----------
Tree = dict[str, dict[str, list[str]]]   # область -> {район: [громады]}; "" — громады без района


def build_tree(regions: dict[str, dict], oblasts: list[str]) -> Tree:
    """Из ukrainealarm.parse_regions: {regionId: {name, type, oblast, raion}}.
    Названия областей приводим к списку OBLASTS бота."""
    names = {_norm(o): o for o in oblasts}
    tree: Tree = {}
    for reg in regions.values():
        ob = names.get(_norm(reg.get("oblast")))
        if not ob:
            continue
        raions = tree.setdefault(ob, {})
        if reg["type"] == "raion":
            raions.setdefault(reg["name"], [])
        elif reg["type"] == "hromada":
            raions.setdefault(reg.get("raion") or "", []).append(reg["name"])
    for raions in tree.values():
        loose = raions.get("")
        if loose:   # громада-«область» (м. Харків) может дублировать громаду в районе
            known = {_norm(h) for r, hs in raions.items() if r for h in hs}
            raions[""] = [h for h in loose if _norm(h) not in known]
        if "" in raions and not raions[""]:
            del raions[""]
        for r in raions:
            raions[r] = sorted(set(raions[r]), key=_apos)
    return tree


def raion_list(tree: Tree, oblast: str) -> list[str]:
    """Районы области по алфавиту, громады без района — в конце (ключ "")."""
    raions = tree.get(oblast, {})
    return sorted((r for r in raions if r), key=_apos) + ([""] if "" in raions else [])
