FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY ops/drive/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt 'psycopg[binary]==3.3.8' 'waitress==3.0.2' 'tzdata==2025.2' \
    && useradd --uid 10001 --create-home rag
COPY ops/drive /app/ops/drive
COPY ops/collect /app/ops/collect
COPY ops/local-storage /app/ops/local-storage
COPY ops/ai/privacy.py /app/ops/ai/privacy.py
COPY ops/rag /app/ops/rag
USER 10001:10001
EXPOSE 8080
CMD ["python", "/app/ops/rag/server.py"]
