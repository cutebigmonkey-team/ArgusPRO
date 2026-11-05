FROM python:3.12-slim-bookworm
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
CMD ["python","/app/ops/hostless/worker.py"]
