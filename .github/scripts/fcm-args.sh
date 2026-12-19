#!/usr/bin/env bash
# Firebase (push) для обеих сборок приложения: из секрета GOOGLE_SERVICES_JSON (переменная GS)
# достаёт appId/apiKey для каждого пакета и общие projectId/senderId -> FCM_ARGS для gradle.
# Нет секрета — сборка без push. Нет пакета .funnel в google-services.json — Funnel без push.
set -euo pipefail
if [ -z "${GS:-}" ]; then
  echo "::warning::Нет секрета GOOGLE_SERVICES_JSON — приложение собирается без push."
  exit 0
fi
f="$RUNNER_TEMP/gs.json"
printf '%s' "$GS" > "$f"
pick() {   # pick <пакет> <поле jq>
  jq -r --arg p "$1" ".client[] | select(.client_info.android_client_info.package_name == \$p) | $2" "$f" | head -n1
}
app=$(pick ua.alertsvitlo.app .client_info.mobilesdk_app_id)
key=$(pick ua.alertsvitlo.app '.api_key[0].current_key')
fapp=$(pick ua.alertsvitlo.app.funnel .client_info.mobilesdk_app_id)
fkey=$(pick ua.alertsvitlo.app.funnel '.api_key[0].current_key')
proj=$(jq -r .project_info.project_id "$f")
sender=$(jq -r .project_info.project_number "$f")
rm -f "$f"
if [ -z "$app" ] || [ "$app" = null ]; then
  echo "::error::В google-services.json нет приложения ua.alertsvitlo.app"
  exit 1
fi
args="-PfcmAppId=$app -PfcmApiKey=$key -PfcmProjectId=$proj -PfcmSenderId=$sender"
echo "::add-mask::$key"
if [ -n "$fapp" ] && [ "$fapp" != null ]; then
  echo "::add-mask::$fkey"
  args="$args -PfcmAppIdFunnel=$fapp -PfcmApiKeyFunnel=$fkey"
else
  echo "::warning::В google-services.json нет приложения ua.alertsvitlo.app.funnel — сборка Funnel без push."
fi
echo "FCM_ARGS=$args" >> "$GITHUB_ENV"
