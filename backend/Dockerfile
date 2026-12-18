# Multi-stage Dockerfile for Heliox-AI Backend

FROM python:3.11-slim as base

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Patch the packaging tools the base image ships (they end up in the runtime image).
# setuptools stays on 81.x: 82+ removes pkg_resources, which runtime packages still import.
RUN pip install --no-cache-dir --upgrade "pip==26.2.2" "setuptools==81.0.0"

# Set work directory
WORKDIR /app


# Builder stage - install dependencies
FROM base as builder

# Install system dependencies (libxmlsec1 for SAML)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    postgresql-client \
    libxml2-dev \
    libxmlsec1-dev \
    libxmlsec1-openssl \
    && rm -rf /var/lib/apt/lists/*

# Copy production requirements (excludes pytest, black, ruff, mypy)
COPY requirements-prod.txt .
RUN pip install --no-cache-dir -r requirements-prod.txt


# Runtime stage (minimal - no postgresql-client, app uses psycopg2 driver)
FROM base as runtime

# Copy Python dependencies from builder
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# pip is only needed to build; drop it (and the libraries it vendors) from the runtime image
RUN python -m pip uninstall -y pip

# A build cache would keep the updates of the day this layer was first built. CI passes the date, so a new
# day installs new updates.
ARG SECURITY_UPDATES_DATE=unset

# Apply Debian security updates the base image doesn't have yet (glibc, OpenSSL, zstd fixes),
# then install gosu for the Celery Beat entrypoint (drop root after fixing volume permissions)
RUN echo "Security updates of ${SECURITY_UPDATES_DATE}" \
    && apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user for security
RUN useradd -m -u 1000 appuser

# Create data directory for Celery Beat with proper permissions
RUN mkdir -p /app/data && chown -R appuser:appuser /app/data

# Copy application code and set ownership
COPY --chown=appuser:appuser . .

# Celery Beat entrypoint: fixes volume permissions before starting (used by beat service only)
COPY scripts/docker-entrypoint-beat.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint-beat.sh

# The API processes add up their metrics through files in this folder (app/core/metrics.py)
ENV PROMETHEUS_MULTIPROC_DIR=/tmp/heliox-metrics

# Switch to non-root user
USER appuser

# Expose port
EXPOSE 8000

# Health check (using Python stdlib - no external dependencies)
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Run the application (5 workers = CPU*2+1 for typical 2-core; override via UVICORN_WORKERS env)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "5", "--no-proxy-headers"]

