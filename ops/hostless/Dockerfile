FROM node:24-bookworm-slim AS comments-ui-check
WORKDIR /checks
COPY ops/validation/comments-ui /checks
RUN node verify.mjs && node --test frontend/cloud/*.test.mjs \
    && node --check frontend/cloud/workspace.mjs \
    && cp manifest.json /comments-ui-verified.json

FROM python:3.12-slim-bookworm AS worker-source
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ARGUS_COLLECTOR_RUNTIME=hostless PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Public HTTPS trust store for Drive and other TLS clients. Do not replace with
# the Supabase-only CA — that would break Google certificate verification.
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
# Keep the disposable archive index and SQLite temporary tables on the existing
# worker filesystem, including on hosts that mount /tmp as memory-backed storage.
ENV SQLITE_TMPDIR=/var/lib/argus-index
# Postgres verify-full root for Supabase Session Pooler (*.pooler.supabase.com).
# Do not point SSL_CERT_FILE here — Drive/HTTPS must keep the public CA bundle.
ENV ARGUS_PG_SSLROOTCERT=/app/certs/supabase-prod-ca-2021.crt
COPY ops/drive/requirements.txt /app/drive-requirements.txt
# Optional bundled pin for offline equality check; image CA always comes from the
# official URL below so root *.pem dockerignores cannot drop Postgres trust.
COPY ops/hostless/certs/supabase-prod-ca-2021.pem /tmp/supabase-prod-ca-2021.pem
# Enhanced collectors (crawlee/crawl4ai/Scrapy) are required by release_tests;
# install pins directly so collect/requirements.txt cannot downgrade psycopg.
RUN pip install --no-cache-dir -r drive-requirements.txt tzdata==2025.2 beautifulsoup4==4.14.3 feedparser==6.0.12 soupsieve==2.9.0 playwright==1.55.0 yt-dlp==2026.10.26 youtube-comment-downloader==0.1.84 trafilatura==2.3.1 urllib3==2.8.0 'psycopg[binary]==3.3.8' \
        crawlee==1.11.0 crawl4ai==0.9.5 Scrapy==2.19.0 \
    && pip install --no-cache-dir 'https://github.com/cutebigmonkey-team/ARGUS-Collectors/archive/54af59c52e5da9d64069dd31eabab3a2ff198fe9.tar.gz' \
    && pip install --no-cache-dir crawl4ai==0.9.5 \
    && python -c 'from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator' \
    && python -m playwright install --with-deps chromium \
    && useradd --uid 10001 --create-home collector \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/argus-index \
    && mkdir -p /app/certs \
    && python -c "from pathlib import Path; import hashlib,urllib.request; url='https://supabase-downloads.s3-ap-southeast-1.amazonaws.com/prod/ssl/prod-ca-2021.crt'; expected='700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7'; \
bundled_path=Path('/tmp/supabase-prod-ca-2021.pem'); data=urllib.request.urlopen(url, timeout=30).read(); digest=hashlib.sha256(data).hexdigest(); assert digest==expected, digest; \
bundled=bundled_path.read_bytes() if bundled_path.is_file() else None; assert bundled is None or bundled==data; dest=Path('/app/certs/supabase-prod-ca-2021.crt'); dest.write_bytes(data); dest.chmod(0o644); \
assert dest.is_file() and dest.stat().st_size>100" \
    && rm -f /tmp/supabase-prod-ca-2021.pem \
    && test -r /app/certs/supabase-prod-ca-2021.crt
COPY ops/collect /app/ops/collect
COPY ops/drive /app/ops/drive
COPY ops/local-storage /app/ops/local-storage
COPY ops/hostless /app/ops/hostless
COPY ops/ai /app/ops/ai
COPY backend/src/platforms/*Adapter.cpp /app/backend/src/platforms/
ARG ARGUS_SOURCE_SHA=""
RUN python -c 'import os,re,pathlib; value=os.environ.get("ARGUS_SOURCE_SHA", ""); assert not value or re.fullmatch("[0-9a-f]{40}",value); pathlib.Path("/app/release-sha").write_text(value)'
RUN python /app/ops/hostless/check_image.py
RUN python /app/ops/hostless/memory.py
USER 10001:10001

# A failed check prevents creation of the final worker image. PostgreSQL exists
# only in this disposable build stage and never connects to the production DB.
FROM worker-source AS comments-backend-check
# The provider contract test loads the Oracle handler; production does not use it.
COPY ops/crawlee-cloud/light-http/server.py /app/ops/crawlee-cloud/light-http/server.py
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql \
    && rm -rf /var/lib/apt/lists/*
# Only disposable fixtures use this bounded mount. Keep all release tests,
# their database, and the production scratch configuration unchanged.
RUN --mount=type=tmpfs,target=/run/argus-build-fixtures,size=134217728 \
    TMPDIR=/run/argus-build-fixtures SQLITE_TMPDIR=/run/argus-build-fixtures \
    sh /app/ops/hostless/check_comments_build.sh

FROM worker-source AS production
# Activate the private projections in the same rollout as their verified writer.
# An explicit runtime override of 0 remains available.
# Hostless mounts /app/.cache as existing writable ephemeral scratch. Its image
# root (including /var/lib) is read-only at runtime. Build tools remain unchanged.
# The optional 2 GiB profile still verifies actual disk backing and free space.
ENV ARGUS_HOT_FEED_ENABLED=1 ARGUS_PLATFORM_FEEDS_ENABLED=1 SQLITE_TMPDIR=/app/.cache TMPDIR=/app/.cache
ENV ARGUS_BOOTSTRAP_STAGE_RSS=1 ARGUS_BOOTSTRAP_STAGE_NATIVE_PLATFORMS=rss,telegram,youtube,mailru
COPY --from=comments-backend-check /comments-backend-verified.json /app/comments-backend-verified.json
COPY --from=comments-ui-check /comments-ui-verified.json /app/comments-ui-verified.json
CMD ["python","/app/ops/hostless/worker.py"]
