#!/usr/bin/env bash
# Номер выпуска приложения для Windows (теги win-vX.Y.Z). Правила те же, что у Android (app-version.sh): «X.Y» задаёт
# windows/version.txt — крупное обновление; не трогали — последняя цифра +1. Номер никогда не уменьшается.
#
# Печатает version=X.Y.Z и, если этот коммит уже выпущен или выпущен более новый код, — done=true.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
sha="${GITHUB_SHA:-HEAD}"
released() { git tag -l 'win-v*' "$@" | sed 's/^win-v//' | { grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' || true; } | sort -V; }

after=$(released --contains "$sha" | tail -n1)
if [ -n "$after" ]; then echo "version=$after"; echo "done=true"; exit 0; fi

base=$(tr -d '[:space:]' < windows/version.txt)
[[ "$base" =~ ^[0-9]+\.[0-9]+$ ]] || { echo "windows/version.txt: нужно X.Y, а там «$base»" >&2; exit 1; }
last=$(released | tail -n1)
IFS=. read -r a b c <<< "${last:-0.0.0}"
IFS=. read -r x y <<< "$base"
if [ -z "$last" ] || (( x > a || (x == a && y > b) )); then v="$x.$y.0"; else v="$a.$b.$((c + 1))"; fi
echo "version=$v"
