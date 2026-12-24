#!/usr/bin/env python3
"""Лента обновлений приложения для Windows (выпуск win-latest): пакеты и список версий releases.win.json.

  win-feed.py fetch ПАПКА         — скачать последний полный пакет и прежние пакеты изменений: по ним vpk соберёт новый
  win-feed.py prune ПАПКА ВЕРСИЯ  — оставить в списке новый полный пакет и последние изменения, лишние файлы удалить

Приложение качает цепочку изменений от своей версии до новой; версии старше цепочки — полный пакет.
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = f"https://github.com/{os.environ.get('GITHUB_REPOSITORY', '')}/releases/download/win-latest/"
FEED = "releases.win.json"
KEEP = 8   # Velopack сам переходит на полный пакет, если изменений больше десяти


def ver(asset):
    return tuple(int(x) for x in asset["Version"].split("."))


def of_type(assets, kind):
    return sorted((a for a in assets if a["Type"] == kind), key=ver)


def fetch(folder, url=URL):
    os.makedirs(folder, exist_ok=True)
    try:
        with urllib.request.urlopen(url + FEED, timeout=60) as r:
            assets = json.load(r)["Assets"]
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        print("Выпуска ещё нет: только полный пакет")
        return
    for a in of_type(assets, "Full")[-1:] + of_type(assets, "Delta")[-KEEP:]:
        name = os.path.basename(a["FileName"])
        urllib.request.urlretrieve(url + name, os.path.join(folder, name))
        size = os.path.getsize(os.path.join(folder, name))
        if size != a["Size"]:
            raise SystemExit(f"{name}: {size} байт вместо {a['Size']}")
        print("скачан", name, size)


def prune(folder, version):
    path = os.path.join(folder, FEED)
    with open(path, encoding="utf-8-sig") as f:
        assets = json.load(f)["Assets"]
    full = [a for a in of_type(assets, "Full") if a["Version"] == version]
    if not full:
        raise SystemExit(f"В {FEED} нет полного пакета {version}")
    keep = full + of_type(assets, "Delta")[-KEEP:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"Assets": keep}, f, ensure_ascii=False)
    names = {a["FileName"] for a in keep}
    for name in os.listdir(folder):
        if name.endswith(".nupkg") and name not in names:
            os.remove(os.path.join(folder, name))
    for a in keep:
        print(a["Type"], a["Version"], a["Size"])


if __name__ == "__main__":
    {"fetch": fetch, "prune": prune}[sys.argv[1]](*sys.argv[2:])
