# ── Stage 1: builder ────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --prefix=/install --no-cache-dir -r requirements.txt

# ── Stage 2: runtime ────────────────────────────────────────────────────────
FROM python:3.11-slim

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Non-root user
RUN useradd -u 1000 -m -s /bin/bash gateway

WORKDIR /app
COPY app/ ./app/

RUN mkdir -p /data/logs && chown gateway:gateway /data/logs

USER gateway

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
