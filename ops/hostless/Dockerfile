FROM node:24-bookworm-slim AS comments-ui-check
WORKDIR /checks
COPY ops/validation/comments-ui /checks
RUN node verify.mjs && node --test frontend/cloud/*.test.mjs \
    && node --check frontend/cloud/workspace.mjs \
    && cp manifest.json /comments-ui-verified.json

FROM python:3.12-slim-bookworm AS worker-source
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ARGUS_COLLECTOR_RUNTIME=hostless PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
COPY ops/drive/requirements.txt /app/drive-requirements.txt
RUN pip install --no-cache-dir -r drive-requirements.txt tzdata==2025.2 beautifulsoup4==4.14.3 feedparser==6.0.12 soupsieve==2.9.0 playwright==1.55.0 yt-dlp==2026.10.26 youtube-comment-downloader==0.1.84 trafilatura==2.3.1 urllib3==2.8.0 'psycopg[binary]==3.3.8' \
    && pip install --no-cache-dir 'https://github.com/cutebigmonkey-team/ARGUS-Collectors/archive/54af59c52e5da9d64069dd31eabab3a2ff198fe9.tar.gz' \
    && python -m playwright install --with-deps chromium \
    && useradd --uid 10001 --create-home collector
COPY ops/collect /app/ops/collect
COPY ops/drive /app/ops/drive
COPY ops/local-storage /app/ops/local-storage
COPY ops/hostless /app/ops/hostless
COPY ops/ai /app/ops/ai
COPY backend/src/platforms/*Adapter.cpp /app/backend/src/platforms/
RUN python /app/ops/hostless/check_image.py
RUN python /app/ops/hostless/memory.py
USER 10001:10001

# A failed check prevents creation of the final worker image. PostgreSQL exists
# only in this disposable build stage and never connects to the production DB.
FROM worker-source AS comments-backend-check
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql \
    && rm -rf /var/lib/apt/lists/*
RUN sh /app/ops/hostless/check_comments_build.sh

# Read-only upstream checks use the existing cloud builder. Candidate binaries
# and credentials are never copied into the production worker.
FROM maven:3.9.11-eclipse-temurin-17 AS six-skraper-build
WORKDIR /src
ADD https://github.com/sokomishalov/skraper/archive/3b59ba631f1bfe1dec73f311397bcfa444c12379.tar.gz /tmp/skraper.tar.gz
RUN tar -xzf /tmp/skraper.tar.gz --strip-components=1 -C /src
COPY ops/collect/ArgusOffline.kt /src/cli/src/main/kotlin/ru/sokomishalov/skraper/cli/ArgusOffline.kt
RUN sed -i 's/charset = WIN_1251_ENCODING/charset = Charsets.UTF_8/' skrapers/src/main/kotlin/ru/sokomishalov/skraper/provider/vk/VkSkraper.kt \
    && mvn -B -q -pl cli -am package -DskipTests=true

FROM worker-source AS six-cloud-check
USER root
RUN apt-get update && apt-get install -y --no-install-recommends default-jre-headless \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir instaloader==4.16 gallery-dl==1.32.19 \
       'https://github.com/bsho5/fbgql/archive/28e03ae84012be44d37a67014fcfcfcc420c9ee9.tar.gz'
COPY --from=six-skraper-build /src/cli/target/cli.jar /probe-tools/skraper/cli/target/cli.jar
RUN PYTHONPATH=ops/collect:ops/drive:ops/local-storage python -m unittest discover -s ops/collect -p test_platform_adapters.py \
    && PYTHONPATH=ops/drive:ops/collect:ops/local-storage python -m unittest discover -s ops/drive -p test_monitoring_metrics.py
RUN python ops/collect/six_platform_probe.py ops/collect/six-probe-sources.json --libraries

FROM worker-source AS production
COPY --from=six-cloud-check /app/collection/six-platform-probe/result.json /app/six-platform-build-evidence.json
COPY --from=comments-backend-check /comments-backend-verified.json /app/comments-backend-verified.json
COPY --from=comments-ui-check /comments-ui-verified.json /app/comments-ui-verified.json
CMD ["python","/app/ops/hostless/worker.py"]
