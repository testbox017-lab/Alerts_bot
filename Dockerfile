FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DB_PATH=/data/bot.db
WORKDIR /app

# шрифт с кириллицей для подписей областей на карте тревог (/map)
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot
RUN useradd -u 1000 -m app && mkdir /data && chown app /data
USER app
VOLUME /data

# версия для /ping (коммит и дата); в конце, чтобы не сбивать кэш слоёв выше
ARG GIT_SHA=dev
ARG BUILD_DATE=
ENV BOT_VERSION=$GIT_SHA BOT_BUILD_DATE=$BUILD_DATE

# состояние бота для мониторинга: data/health.json пишет сам бот (bot/selfcheck.py);
# проблема с источниками или зависший цикл 3 проверки подряд — контейнер unhealthy,
# и Monitor-bot пишет владельцу с причиной. Портов наружу не нужно.
HEALTHCHECK --interval=60s --timeout=10s --start-period=180s --retries=3 \
    CMD ["python", "-m", "bot.selfcheck"]

CMD ["python", "-m", "bot"]
