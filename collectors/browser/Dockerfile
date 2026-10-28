# syntax=docker/dockerfile:1
FROM mcr.microsoft.com/playwright:v1.55.0-noble

WORKDIR /app
COPY collectors/browser/package.json ./package.json
RUN npm install --omit=dev --no-audit --no-fund \
 && npm cache clean --force
COPY collectors/browser/collector.mjs ./collector.mjs

RUN groupadd --gid 1000 argus \
 && useradd --uid 1000 --gid argus --home-dir /app --shell /usr/sbin/nologin argus \
 && chown -R argus:argus /app
USER argus

ENV ARGUS_COLLECTOR_MODE=shadow \
    ARGUS_COLLECTOR_BATCH_SIZE=1

ENTRYPOINT ["node", "/app/collector.mjs"]
