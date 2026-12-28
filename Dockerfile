FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY engine/ ./engine/
COPY dashboard/ ./dashboard/

RUN mkdir -p /app/data \
    && useradd --create-home --shell /usr/sbin/nologin aether \
    && chown -R aether:aether /app

USER aether

EXPOSE 8040

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8040/health', timeout=3)" || exit 1

CMD ["sh", "-c", "python -m engine.seed_demo && uvicorn dashboard.app:app --host 0.0.0.0 --port 8040"]
