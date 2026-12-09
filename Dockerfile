# JobFinder - single image (multi-architecture: linux/amd64 and linux/arm64) for web, worker and migrations.
# Build: docker compose --env-file .env.home build      (see the README; ./jf up does it for you)
FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.title="JobFinder" \
      org.opencontainers.image.version="2026.12.1-beta" \
      org.opencontainers.image.source="https://github.com/Rokai-Jibe/AI-JobFinder" \
      org.opencontainers.image.licenses="PolyForm-Noncommercial-1.0.0"

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    APP_ENV=production

WORKDIR /app

# 1) Python dependencies (exact versions pinned in requirements.lock)
COPY requirements.txt requirements.lock* ./
RUN if [ -f requirements.lock ]; then pip install -r requirements.lock; else pip install -r requirements.txt; fi

# 2) Headless browser only (lighter than full Chromium) + its system libraries
# (libatomic1: needed by the Node bundled with Playwright; tini: proper signal handling and zombie reaping)
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 tini \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* \
 && chmod -R a+rX /ms-playwright

# 3) Unprivileged user
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app && mkdir -p /data /backups && chown app:app /data /backups

# 4) Code (only what is needed; see .dockerignore)
COPY --chown=root:root alembic.ini asgi.py backend.py classifier.py crawler.py db.py llm.py manage.py models.json \
     build_companies.py build_companies_google.py ./
COPY --chown=root:root jobfinder ./jobfinder
COPY --chown=root:root migrations ./migrations
COPY --chown=root:root scripts ./scripts
COPY --chown=root:root static ./static
COPY --chown=root:root index.html ./
RUN chmod +x scripts/*.sh

USER app
ENV GEOCODE_CACHE_FILE=/data/geocode_cache.json PYTHONPATH=/app
EXPOSE 8000
ENTRYPOINT ["/usr/bin/tini", "--"]
# Client IPs are read by the application itself, only behind a proxy listed in TRUSTED_PROXIES.
CMD ["uvicorn", "asgi:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
