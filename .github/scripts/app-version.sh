#!/usr/bin/env bash
# Номер выпуска приложения — один для основной сборки (теги app-v*) и Funnel (теги funnel-v*).
# Файл одинаков в alerts_bot, weather-telegram-bot и server-monitor-bot: меняете — перенесите в остальные.
#
# «X.Y» задаёт android/version.txt: крупное обновление — поднять там Y (или X) в том же PR, выпуск будет X.Y.0.
# Файл не трогали — мелкое обновление: последняя цифра +1 от самого большого номера обеих сборок.
# Номер никогда не уменьшается: versionCode = X*10000 + Y*100 + Z, меньший Android поверх не поставит.
# Поэтому после Z=99 идёт следующий Y, а version.txt меньше уже выпущенного номера не действует.
#
# Печатает строки для $GITHUB_OUTPUT: version=X.Y.Z либо skip=true (более новый код уже выпущен).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
sha="${GITHUB_SHA:-HEAD}"
number='^[0-9]+\.[0-9]+\.[0-9]+$'

# номера выпусков по тегам обеих сборок, по возрастанию; аргументы — отбор для git tag
released() {
  git tag -l 'app-v*' 'funnel-v*' "$@" | sed -E 's/^(app|funnel)-v//' | { grep -E "$number" || true; } | sort -uV
}

if [[ "${GITHUB_REF:-}" == refs/tags/app-v* ]]; then      # ручной тег app-vX.Y.Z
  v="${GITHUB_REF#refs/tags/app-v}"
  [[ "$v" =~ $number ]] || { echo "Неверный номер в теге: $v" >&2; exit 1; }
  echo "version=$v"; exit 0
fi

here=$(released --points-at "$sha" | tail -n1)
newest=$(released --contains "$sha" | tail -n1)
if [ "$here" != "$newest" ]; then                         # перезапуск старой сборки
  echo "Код новее этого уже выпущен: $newest" >&2
  echo "skip=true"; exit 0
fi
if [ -n "$here" ]; then                                   # перезапуск после сбоя на полпути — тот же номер
  echo "version=$here"; exit 0
fi

base=$(tr -d '[:space:]' < android/version.txt)
[[ "$base" =~ ^[0-9]+\.[0-9]+$ ]] || { echo "android/version.txt: нужно X.Y, а там «$base»" >&2; exit 1; }
last=$(released | tail -n1)
IFS=. read -r a b c <<< "${last:-0.0.0}"
IFS=. read -r x y <<< "$base"
if [ -z "$last" ] || (( x > a || (x == a && y > b) )); then
  v="$x.$y.0"
elif (( c >= 99 )); then
  v="$a.$((b + 1)).0"
else
  v="$a.$b.$((c + 1))"
fi
echo "Выпуск $v (прежний ${last:-нет})" >&2
echo "version=$v"
