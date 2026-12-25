# Alerts_bot

[Русский](README.md) · **English**

📖 Detailed user guide (in Russian): [docs/USER_GUIDE.md](docs/USER_GUIDE.md)

A Telegram bot for Ukraine that tells you, your family or your group chat about:

- 🚨 **air-raid alerts** in a chosen oblast (optionally narrowed down to specific raions/hromadas), from the "Povitriana tryvoha" app API ([ukrainealarm.com](https://api.ukrainealarm.com)) or [alerts.in.ua](https://alerts.in.ua);
- 💡 **scheduled power outages** for your queues (up to 5 oblasts, each with its own queues), with a reminder N minutes before the power goes off and comes back. Schedules come from the open data collectors [OE_OUTAGE_DATA](https://github.com/yaroslav2901/OE_OUTAGE_DATA) and [outage-data-ua](https://github.com/Baskerville42/outage-data-ua); for Vinnytsia oblast from [gpv-voe-vinnytsia](https://github.com/vn-progr/gpv-voe-vinnytsia), for Mykolaiv from the official API [off.energy.mk.ua](https://off.energy.mk.ua), for Sumy, Volyn and Kirovohrad from the [Koly Ye](https://github.com/vkardin/koly) collector, for Chernivtsi from the [svitlyachok-data](https://github.com/ABovsh/svitlyachok-data) collector (groups 1–12, scraped from oblenergo.cv.ua). Kherson oblast has no daily schedule: the bot shows Khersonoblenergo's fixed hourly outage schedule (5 queues, subqueues 1.1–5.2, Kherson city and nearby villages only) for reference. It is not applied every day (the dispatcher decides), so there are no reminders for it.

Every chat (private or group) picks its own oblasts and queues with buttons after `/start`, so people in different regions can use the same bot. Power schedules can be enabled for several oblasts too (up to 5, e.g. home in Chernihiv and family in Kyiv): ⚙️ → 💡 Світло і черги → "➕ Додати область", and each oblast gets up to 5 queues of its own (e.g. home and dacha). Schedules, reminders and the summary come per queue; with several oblasts the oblast is named next to the queue. Manual `/svet` overrides apply to the first power oblast.

Python 3, aiogram 3, SQLite, Docker. Deployed automatically to a VPS by GitHub Actions on every push to `main`.

## Supported power schedules

Kyiv city, Kyiv oblast, Dnipropetrovsk, Odesa (DTEK), Cherkasy, Chernihiv, Kharkiv, Khmelnytskyi, Lviv, Poltava, Ivano-Frankivsk, Rivne, Ternopil, Zakarpattia, Zaporizhzhia and Zhytomyr oblasts.

In other oblasts alerts still work, and the outage schedule can be entered by hand: `/svet 06:00-09:00 15-18`.

Every alert carries a level mark, like the colours on alert maps: 🔴 means the whole oblast, 🟡 means only part of it (a raion or hromada). The alert-start notification also has a line explaining the mark. The all-clear says how long the alert lasted and which alert of the day it was for that place: "⏱ Тривала 1 год 20 хв · тривога №2 за добу".

Alert types are the ones the sources provide: 🚨 air raid, 💥 artillery shelling threat, ⚔️ urban fights, ☣️ chemical, ☢️ radiation. Unwanted types can be turned off in ⚙️ → 🏷 Типи тривог: neither the start nor the all-clear is sent for them (they still show in "Alerts now" and on the map). An all-clear is sent only for alerts whose start the chat was notified about: if a type was turned on or an oblast added during an alert, no lone all-clear arrives. Neither alerts.in.ua nor ukrainealarm marks missiles, drones or ballistic threats separately.

## Buttons and commands

After `/start` a menu appears at the bottom of the screen: **💡 Power schedule**, **🚨 Alerts now**, **⚙️ Settings** (oblasts and raions, power and queues, reminders, morning summary, quiet hours, alert types, language, all with buttons) and **❓ Help**. The bot speaks Ukrainian (default) or Russian: the language is picked on the first `/start` and can be changed per chat in ⚙️ → 🌐 Мова or with `/lang`. Raion and hromada names always stay in Ukrainian, as the alert source gives them. The same actions are available as commands:

| Command | What it does |
|---|---|
| `/start` | choose oblasts and queues |
| `/settings` | current settings with "change" buttons |
| `/status` | active alerts right now |
| `/map` | alert map of all of Ukraine: 🔴 alert in the whole oblast, 🟡 the raions and hromadas under alert themselves (if a hromada can't be found exactly, its whole raion is pale yellow, or the whole oblast if the raion is unknown too), the chat's oblasts outlined in blue; a colour legend and the date and time (Kyiv) are drawn on the image itself; the caption lists oblasts under alert. Also the "🗺 Карта" button under "🚨 Alerts now". Drawn from the last poll, no extra API requests. Below the map, a "🕘 За добу" (last 24 h) button |
| `/map24` (or `/map 24`) | alert map for the last 24 hours from the alert log: each oblast, raion or hromada is coloured by how many hours it was under alert (under 1 h, 1–3, 3–6, 6–12, over 12 h; a whole-oblast alert counts for all its hromadas, overlaps are merged). The caption lists the five oblasts with the longest alerts and how many alerts and how long in the chat's oblasts (with the raion filter). If several threat types occurred, "Лише …" buttons under the map show one type only |
| `/mapgif` (or `/map gif`, "🎞 По годинах" button under the 24h map) | animated GIF of the alert map over the last 24 hours: one frame per hour from the alert log, the last one is now. Cached for 2 minutes |
| `/raion` | pick raions and hromadas with buttons (⚙️ → 📍 Області й райони: the chat's oblasts → ✏️ change oblasts or tap an oblast): oblast → raion → "whole raion" or single hromadas marked ✅; a pick applies only to its own oblast |
| `/raion Ніжинський, Бахмацька` | the same as text: whole-oblast alerts plus these raions/hromadas in all the chat's oblasts; `/raion clear` for the whole oblast |
| `/svet` | schedule for today and tomorrow (the "📋 All queues" button shows every queue of the provider; with several oblasts there is one button per oblast) |
| `/svet 06:00-09:00 15-18` | manual override for today (`/svet zavtra …` for tomorrow, `/svet -` for no outages, `/svet clear` to remove overrides) |
| `/remind 30 15` | how many minutes in advance to warn before power goes off and before it comes back: "🔌 Через 30 хв (15:00) вимкнуть світло", "💡 Через 15 хв (18:00) мають дати світло" (`0` = no warning; a single number sets only the power-off lead). ⚙️ → ⏰ Нагадування offers the same with buttons (5–120 min) in two separate submenus: 🔌 before power-off and 💡 before power returns. Queues with the same time come in one message |
| `/stats` | alert statistics for your oblasts: today and the last 7 days; if several threat types occurred, one more line per type (the 7-day tab also shows scheduled outage hours per queue) (also the "📊 Статистика" button under "🚨 Alerts now") |
| `/ping` | connection check: server uptime, Telegram API latency, every alert and schedule source (HTTP code, ms), whether broadcasts run and the next one, bot version; "🔄 Check again" and "🔔 Test notification" buttons. Also ⚙️ → 📶 Connection. The active alert source is not queried again (last poll is reused); keyed ukrainealarm at most once per 5 minutes |
| `/test` | test notification: after 10 s a message with sound arrives (like an alert start, even in quiet hours) with hints: quiet hours, muted types, no oblasts selected. At most once a minute per chat |
| `/summary 7:00` | morning summary: today's power schedule, alerts over the last 24 hours (ongoing ones counted up to now) and whether an alert is active now; on Mondays also the weekly recap (alerts over 7 days and scheduled outage hours per queue for the previous week); `/summary off` turns it off |
| `/quiet 23-7` | quiet hours: schedules, reminders and all-clears arrive silently, alerts always ring; `/quiet off` turns it off |
| `/topic` | in a group with topics: send it in the topic that should receive alerts, schedules and reminders; `/topic off` goes back to General. If the topic is deleted, the bot returns to General by itself |
| `/lang` | bot language: Ukrainian / Russian (admins only in groups) |
| `/stop` | unsubscribe |

In groups only admins can change settings. Commands always work; for the menu buttons to work in a group, make the bot a group admin (or disable its privacy mode in @BotFather → `/setprivacy` → Disable).

## Running on a server (Ubuntu + Docker)

Once, on the server:

```bash
# Docker, if it isn't installed yet
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # log out and back in afterwards

mkdir -p ~/alerts_bot/data && cd ~/alerts_bot
nano .env   # paste the contents of .env.example and fill in the tokens
```

- `BOT_TOKEN`: from [@BotFather](https://t.me/BotFather) (`/newbot`);
- Alerts work **without a key**: by default the bot reads the public mirror of the ukrainealarm.com API (siren.pp.ua). For reliability you can add your own keys. The bot walks the chain alerts.in.ua â ukrainealarm.com â mirror (sources without a key are skipped): after 3 errors in a row it moves to the next one and every 5 minutes tries to return to a higher-priority one.
  - `UKRAINEALARM_TOKEN`: official ukrainealarm.com API, request form at [api.ukrainealarm.com](https://api.ukrainealarm.com);
  - `ALERTS_TOKEN`: [devs.alerts.in.ua](https://devs.alerts.in.ua).
  Put a source first in the chain with `ALERTS_SOURCE=ukrainealarm|alertsinua|mirror`. After editing `.env` run `cd ~/alerts_bot && docker compose up -d --force-recreate`.
  Or right in the bot, no restart: ⚙️ Налаштування → 📡 Джерело тривог (only the bot owner sees the button). The choice applies to all chats, is stored in `data/bot.db` and overrides `ALERTS_SOURCE`. Owner = Telegram ids in `ADMIN_IDS=123,456`; if unset, the first user who sends `/source` to the bot in a private chat. While on ukrainealarm.com with a key the bot polls once a minute (`UKRAINEALARM_POLL_SECONDS=60`), other sources every `ALERTS_POLL_SECONDS`.

Everything else is done by GitHub Actions.

## Auto-deploy

On every push to `main`, the workflow `.github/workflows/deploy.yml`:

1. lints the code (`ruff`) and runs the tests (`pytest`, no network);
2. builds the Docker image, checks it (`tools/smoke.py`: imports, database, map with font) and publishes it to `ghcr.io/testbox017-lab/alerts_bot`;
3. logs in to the server over SSH with the deploy key; the server runs `/usr/local/bin/alerts-bot-deploy`: `docker compose pull && docker compose up -d` and checks that the container is running.

If any step fails, the following ones are skipped, so broken code never reaches the server. Pull requests run steps 1–2 (without publishing the image). Two pushes in a row deploy one after another.

Required secrets (GitHub → repository → Settings → Secrets and variables → Actions → New repository secret):

| Secret | Value |
|---|---|
| `SSH_HOST` | server IP or domain |
| `SSH_USER` | user on the server (member of the `docker` group) |
| `SSH_KEY` | private SSH key (the full text, including `-----BEGIN…`) |
| `SSH_PORT` | optional, defaults to 22 |

A dedicated deploy key:

```bash
# on your own computer
ssh-keygen -t ed25519 -f deploy_key -N "" -C "github-deploy"
ssh-copy-id -i deploy_key.pub user@server
# contents of deploy_key -> SSH_KEY secret
```

On the server the key is restricted: its line in `authorized_keys` starts with `restrict,command="/usr/local/bin/alerts-bot-deploy"`
(the script is `tools/alerts-bot-deploy`, installed by hand: `install -o root -g root -m 755`). The key gives no shell and
cannot run its own commands, only the deploy. `docker-compose.yml` lives on the server (`~/alerts_bot`, owned by root) and
the workflow does not copy it: if it changes in the repository, update it on the server by hand.

While the secrets are not set, the deploy step is skipped with a warning.

## Optional settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ALERTS_POLL_SECONDS` | 30 | how often to poll the alert source |
| `POWER_POLL_SECONDS` | 600 | how often to refresh power schedules |
| `DB_PATH` | data/bot.db | SQLite database path |
| `BACKUP_HOUR` | 4 | daily DB backup hour (Kyiv), `-1` disables |
| `BACKUP_KEEP` | 14 | how many backups to keep in `data/backups` |
| `BACKUP_TELEGRAM` | 1 | `1` also sends the backup file to the bot owner |
| `DEFAULT_REMIND` | 30 | default reminder lead time for new chats (before power-off and before power returns), minutes |
| `DEFAULT_SUMMARY` | 07:00 | morning summary time for new chats (and existing ones on first start after the update); empty = off |
| `ALERT_LOG_DAYS` | 31 | how many days of alert history to keep for `/stats` |
| `POSSIBLE_AS_OFF` | 1 | `1` treats "possible outage" slots as outages, `0` ignores them |
| `HEALTHCHECK_URL` | — | external heartbeat (e.g. a [healthchecks.io](https://healthchecks.io) check URL, period 1 min, grace 5 min): pinged while all background loops are alive, `…/fail` if one is stuck; empty = off |
| `HEALTHCHECK_INTERVAL` | 60 | heartbeat interval, seconds (min 30) |
| `API_PORT` | — | port of the read-only HTTP API for the Android app (`bot/api.py`); empty = API and `/app` off |
| `API_HOST` | 0.0.0.0 | address the API listens on inside the container |
| `API_PUBLIC_URL` | — | API address as the phone sees it (e.g. `http://100.x.y.z:8081` in Tailscale); goes into the QR code |
| `FCM_KEY_FILE` | — | Firebase service-account key (JSON) inside the container, e.g. `/data/fcm-key.json`; empty = no push |

The container also has a Docker **healthcheck**: every 30 s the bot writes `data/health.json` (what `/ping`
shows: background loops alive, alerts being polled, not stuck on a backup alert source for over 10 min, power schedules of
the chosen oblasts loading), and `python -m bot.selfcheck` checks it once a minute. After three failures in a
row Docker marks the container `unhealthy` with the reason (see `docker inspect`), so any container monitor
(here: Monitor-bot) reports it. No ports are opened.

## Android app (API)

An Android companion app (a "second screen" of a Telegram chat). The bot has
a read-only HTTP API (`bot/api.py`) and phone linking with `/app add <name>` (QR code with a device
token plus the same link as copyable text, so a phone can link itself: paste the link or pick a screenshot of the QR; deleted after 5 min; only its sha256 is stored), `/app list`, `/app revoke <name>`, `/app test` (test push to the chat's phones; the app also has home-screen widgets, each with its own queues, and an optional fingerprint lock), `/app full <name>` (the phone may change chat settings: oblasts,
power queues, reminders, summary, quiet hours, muted types; each change confirmed with biometrics/PIN, the result
is posted to the chat) and `/app read <name>` (view only, default). Group chats:
admins only. Requests carry `Authorization: Bearer <token>`; endpoints: `/api/v1/me`, `/summary`,
`/alerts`, `/power`, `/stats`, `/settings`, `/messages`, `/map.png`, `/map24.png`, `/map24/types`, `/map.gif`, `/health` (no token). `POST /push/test` sends a test push to the asking phone only: the app shows how many
seconds it took and what to allow in the battery settings if Android held it back. The app keeps the last data on the phone and
shows it, with its time, when there is no connection. With `/app full`, `GET /raions?oblast=…` and the `raions` field of
`POST /settings` pick raions/hromadas, and `POST /svet` edits the main oblast's schedule by hand (today or tomorrow).
"Loud alert" (off by default) plays a siren as an alarm, so it is heard in Do Not Disturb when alarms are allowed there;
there is also a quick settings tile (fetches data only while the shade is open) and app icon shortcuts.
The port is never exposed to the internet: compose binds it to `127.0.0.1:8081:8081` and Tailscale forwards
tailnet connections to it (`tailscale serve --bg --tcp=8081 tcp://127.0.0.1:8081`, survives reboots;
Docker bypasses ufw, so ufw rules are not relied on). `API_PUBLIC_URL=http://100.x.y.z:8081`.

The app lives in `android/` (Kotlin + Jetpack Compose, Android 13+): summary, alerts + stats, power
schedule, map (now / 24 h), bot message feed, chat settings; linking by scanning the `/app add` QR code.
No background polling. GitHub Actions (`.github/workflows/android.yml`) builds a debug APK on PRs; after a
merge to `main` touching `android/` it signs a release APK and publishes release `app-vX.Y.Z` plus the
Funnel build `funnel-vX.Y.Z` with the same number (`.github/scripts/app-version.sh`: small updates bump the last
digit, for a big one raise `X.Y` in `android/version.txt` in the same PR; a manual `app-vX.Y.Z` tag works too). Signing secrets: `ANDROID_KEYSTORE_BASE64`,
`ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD` (without them the release is
skipped). The app updates itself via the "🔄 Check for updates" button.
Push (FCM, data-only): every bot message to a linked chat is also pushed to its phones (alerts/all-clears on a
high-priority channel; one channel per message kind, a master switch and per-kind switches in the app). Setup: Firebase project (Spark),
Android app `ua.alertsvitlo.app`, `google-services.json` content → repo secret `GOOGLE_SERVICES_JSON`;
service-account key → `data/fcm-key.json` on the server and `FCM_KEY_FILE=/data/fcm-key.json`.

**Funnel build (no Tailscale on the phone).** A second flavor of the same app (`ua.alertsvitlo.app.funnel`,
"· Funnel" name, green icon, releases `funnel-vX.Y.Z`, permanent link `releases/download/funnel-latest/alerts-svitlo-funnel.apk`)
installs next to the main one and talks to the bot over the public HTTPS address of Tailscale Funnel. The same
`/app add` QR carries both addresses (`u` tailnet, `f` Funnel). Server: `tailscale funnel --bg --https=443
--set-path=/api/v1 http://127.0.0.1:8081/api/v1` and `API_FUNNEL_URL=https://<server>.<tailnet>.ts.net` in `.env`
(without it the bot rejects Funnel requests with 403). For Funnel requests (header `Tailscale-Funnel-Request`,
client IP from `X-Forwarded-For`) the bot limits 120 requests/min and 20 bad tokens/10 min per IP, and the QR
token is single-use: the app exchanges it for a permanent one (`POST /api/v1/link`) within 10 minutes
(a repeat from the same IP within a minute returns the same token). Tokens of phones linked over Tailscale are
refused over Funnel; `API_FUNNEL_ACTIONS=0` makes Funnel phones view-only even after `/app full`.
"Log out" in the app revokes the phone's token on the server (`POST /api/v1/logout`).
For push, add Android app `ua.alertsvitlo.app.funnel` to the Firebase project and update `GOOGLE_SERVICES_JSON`.

## Windows app

The same alerts, power schedules, map and chat settings on a PC, plus Windows notifications for every bot message while the PC is
on (Russian UI). Download [Alerts-Setup.exe](https://github.com/testbox017-lab/alerts_bot/releases/download/win-latest/Alerts-Setup.exe),
link it with `/app add PC` and "Paste link". Code (C#, WPF, .NET 10) and details: [windows/README.md](windows/README.md). The bot
needs `API_PORT` and `API_FUNNEL_URL`; the app long-polls `GET /api/v1/events?after=<id>&wait=<up to 25 s>`.

## Manual run / development

```bash
cp .env.example .env   # fill it in
docker compose up -d --build
docker compose logs -f
```

Without Docker: `pip install -r requirements-dev.txt && python -m pytest && python -m bot`.

Data (subscribers, schedule cache) is stored in SQLite at `data/bot.db`.

### Database backup

Once a day at 04:00 Kyiv time (`BACKUP_HOUR`) the bot copies the database to `data/backups/bot-YYYY-MM-DD.db`
(keeps the last `BACKUP_KEEP=14`) and sends the file to the bot owner in a private chat
(owner = `ADMIN_IDS`, or the first user who sent `/source`). This way chat settings survive
even if the whole server is lost. `/backup` in a private chat gets a copy right away (owner only).
`BACKUP_TELEGRAM=0` keeps copies on disk only, `BACKUP_HOUR=-1` disables backups.

Restore: stop the bot, put the file in place of the database, start again:

```bash
docker compose stop
cp bot-2026-11-27.db data/bot.db && chown 1000:1000 data/bot.db
docker compose up -d
```

#### Copy on another server

Copies in `data/backups` disappear together with the server, and a Telegram file is easy to miss. So the
second server (Hetzner) pulls them over SSH once a day with [`tools/offsite_backup.py`](tools/offsite_backup.py)
(Python 3 and rsync only, no repo checkout needed): new copies are verified (`PRAGMA integrity_check`),
the last `--keep=30` are kept, and if the newest one is older than `--max-age=30` h or the download failed,
the script logs `FAIL` and, with `--ping`, reports `…/fail` to healthchecks.io. On the main server the key is
restricted by `rrsync -ro` to the backups folder: no shell, no writes, and the main server has no access
to the copies on the second one.

On the second server (Hetzner):

```bash
apt install -y rsync
mkdir -p ~/alerts_backup && cd ~/alerts_backup
curl -fsSLO https://raw.githubusercontent.com/testbox017-lab/alerts_bot/main/tools/offsite_backup.py
ssh-keygen -t ed25519 -N "" -C alerts-backup -f ~/.ssh/alerts_backup
ssh-keyscan <MAIN_IP> >> ~/.ssh/known_hosts
cat ~/.ssh/alerts_backup.pub
```

On the main server (OVH): `apt install -y rsync` (ships `rrsync`) and one line in `/root/.ssh/authorized_keys`
(paste the `cat` output above after `restrict `):

```
command="rrsync -ro /root/alerts_bot/data/backups",restrict ssh-ed25519 AAAA… alerts-backup
```

Test and schedule on the second server (`crontab -e`, server time; 03:30 UTC is after the 04:00 Kyiv backup):

```bash
python3 ~/alerts_backup/offsite_backup.py --host root@<MAIN_IP> --key ~/.ssh/alerts_backup --dest ~/alerts_backup/copies
# crontab:
30 3 * * * python3 /root/alerts_backup/offsite_backup.py --host root@<MAIN_IP> --key /root/.ssh/alerts_backup --dest /root/alerts_backup/copies >> /root/alerts_backup/log.txt 2>&1
```

Add `--ping https://hc-ping.com/…` (a separate healthchecks.io check, period 1 day, grace 2 h) to get alerted on failures.
Restore from this copy: download it to your PC (`scp root@<SECOND_IP>:alerts_backup/copies/bot-YYYY-MM-DD.db .`),
upload it to the main (or a new) server and proceed as above.
