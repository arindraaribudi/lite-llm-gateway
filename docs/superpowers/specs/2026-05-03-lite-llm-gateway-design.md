# Lite LLM Gateway — Design Spec

**Date:** 2026-05-03
**Status:** Approved

## Overview

A lightweight LLM proxy gateway built for Raspberry Pi (1 CPU, 1GB RAM). Uses the `litellm` Python SDK
directly rather than the LiteLLM Proxy Server, eliminating all admin surface and minimising memory
footprint. Designed stateless from the ground up so it can run behind a round-robin load balancer with
multiple instances.

**Core capabilities:**
- OpenAI-compatible proxy API (`/v1/*`)
- OIDC JWT authentication — `sub` claim becomes the user identity
- Per-user rate limiting via sliding window in KeyDB
- Per-request JSONL logging with token counts and cost
- Async S3 sync every 5 minutes (supports AWS S3 and any S3-compatible store)
- File-based storage only — no database

---

## Target Environment

| Property | Value |
|----------|-------|
| Hardware | Raspberry Pi (ARM64) |
| CPU | 1 vCPU |
| RAM | 1GB |
| Runtime | Docker Compose |
| Gateway RAM budget | 512MB (hard cap) |
| KeyDB RAM budget | 64MB (hard cap) |
| Estimated gateway RSS | ~200-250MB |
| Estimated KeyDB RSS | ~5-8MB idle |

---

## Project Layout

```
lite-llm-gateway/
├── app/
│   ├── main.py                  # FastAPI app, lifespan, middleware registration
│   ├── config.py                # Settings loaded from environment variables
│   ├── state.py                 # Shared asyncio.Lock for log file coordination
│   ├── middleware/
│   │   ├── oidc.py              # JWT validation, JWKS cache, injects user_id
│   │   └── rate_limit.py        # Sliding window rate limit check via KeyDB
│   ├── routes/
│   │   └── proxy.py             # /v1/chat/completions, /v1/completions,
│   │                            # /v1/embeddings, /v1/models
│   ├── callbacks/
│   │   └── logger.py            # litellm success/failure callbacks → JSONL
│   └── workers/
│       └── s3_sync.py           # asyncio background task, rotates + uploads logs
├── config.yaml                  # Model routing config (volume-mounted, no rebuild needed)
├── Dockerfile                   # Multi-stage ARM64 build
├── docker-compose.yml
└── .env.example
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    Docker Compose                        │
│                                                         │
│  ┌──────────────────────────────────────────────────┐   │
│  │              FastAPI Gateway                     │   │
│  │                                                  │   │
│  │  [OIDC Middleware]                               │   │
│  │    └─ validates JWT Bearer                       │   │
│  │    └─ caches JWKS (in-memory, TTL 5min)          │   │
│  │    └─ injects user_id (sub claim) into request   │   │
│  │                                                  │   │
│  │  [Rate Limit Middleware]                         │   │
│  │    └─ reads rate_limit_rpm from JWT claim        │   │
│  │    └─ sliding window counter in KeyDB per user   │   │
│  │                                                  │   │
│  │  [Proxy Routes]  /v1/*                           │   │
│  │    └─ chat/completions, completions,             │   │
│  │       embeddings, models                         │   │
│  │    └─ calls litellm.acompletion()                │   │
│  │    └─ supports streaming (SSE)                   │   │
│  │                                                  │   │
│  │  [Logger Callback]                               │   │
│  │    └─ litellm success/failure hook               │   │
│  │    └─ writes JSONL to /data/logs/usage.jsonl     │   │
│  │                                                  │   │
│  │  [S3 Sync Worker]                                │   │
│  │    └─ asyncio background task                    │   │
│  │    └─ every 5 min: rotate + upload to S3         │   │
│  └──────────────────────────────────────────────────┘   │
│                                                         │
│  ┌──────────────┐   ┌──────────────────────────────┐   │
│  │   KeyDB      │   │  /data/logs  (volume mount)   │   │
│  │  port 6379   │   │  usage.jsonl  (active)         │   │
│  │  ~5-8MB RAM  │   │  usage-<ts>.jsonl (rotated)   │   │
│  └──────────────┘   └──────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
         │                        │
   LLM Backends              S3 / R2 / MinIO
  (OpenAI, Anthropic,        logs/YYYY/MM/DD/
   Ollama, etc.)             <hostname>-<ts>.jsonl
```

### Request Lifecycle

1. Client sends `POST /v1/chat/completions` with `Authorization: Bearer <JWT>`
2. OIDC middleware validates JWT, extracts `sub` → `user_id`, reads `rate_limit_rpm` claim
3. Rate limit middleware checks sliding window in KeyDB for this `user_id`
4. If over limit → 429 with `Retry-After` header; otherwise continue
5. Proxy route calls `litellm.acompletion()` with the mapped model
6. Response streams back to client via SSE
7. Logger callback fires on completion → appends one JSONL record to `/data/logs/usage.jsonl`
8. Background worker syncs rotated log files to S3 every 5 minutes

---

## Component Details

### 1. OIDC Middleware (`middleware/oidc.py`)

Validates every inbound request. Runs before rate limiting and routing.

**Flow:**
```
extract Bearer token from Authorization header
→ decode JWT header → get kid
→ fetch JWKS from {OIDC_ISSUER}/.well-known/jwks.json  (in-memory cache, TTL 5min)
→ find matching key by kid  (on miss: force-refresh cache to handle key rotation)
→ verify signature, exp, iss, aud
→ extract sub → request.state.user_id
→ extract rate_limit_rpm claim (fallback: OIDC_DEFAULT_RATE_LIMIT env var)
→ on any failure → 401 Unauthorized
```

**JWT claims required:**
```json
{
  "sub": "user-123",
  "iss": "https://your-oidc-provider.com",
  "aud": "your-gateway-audience",
  "exp": 1234567890
}
```

**JWT claims optional:**
```json
{
  "rate_limit_rpm": 60
}
```

If `rate_limit_rpm` is absent, `OIDC_DEFAULT_RATE_LIMIT` is used. This allows the OIDC provider to
issue different limits per user without any gateway config change.

**JWKS caching:** In-memory dict keyed by `kid`. Each instance caches independently — no coordination
needed since JWKS is read-only public data. Cache refreshes on TTL expiry or on unknown `kid` (key
rotation handling).

---

### 2. Rate Limit Middleware (`middleware/rate_limit.py`)

Sliding window algorithm using a sorted set in KeyDB. Exact across all instances behind a round-robin
load balancer.

**KeyDB key pattern:** `rl:{user_id}`

**Per-request Lua script (atomic):**
```lua
local key    = KEYS[1]
local now    = tonumber(ARGV[1])   -- Unix timestamp ms
local window = tonumber(ARGV[2])   -- window size ms (60000)
local limit  = tonumber(ARGV[3])   -- rate_limit_rpm
local uuid   = ARGV[4]             -- unique request ID

redis.call('ZADD', key, now, uuid)
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
redis.call('EXPIRE', key, 65)

if count > limit then
  return 1   -- over limit
else
  return 0   -- allowed
end
```

If script returns 1 → **429 Too Many Requests** with `Retry-After: 60` header.

**KeyDB config:**
- `maxmemory 32mb`, `maxmemory-policy allkeys-lru`
- Persistence disabled (`save ""`, `appendonly no`) — rate limit counters are intentionally ephemeral

---

### 3. Proxy Routes (`routes/proxy.py`)

OpenAI-compatible endpoints. No admin routes of any kind.

| Route | Method | litellm call |
|-------|--------|--------------|
| `/v1/chat/completions` | POST | `litellm.acompletion()` |
| `/v1/completions` | POST | `litellm.atext_completion()` |
| `/v1/embeddings` | POST | `litellm.aembedding()` |
| `/v1/models` | GET | reads model list from `config.yaml` |
| `/health` | GET | returns `{"status": "ok"}` — no auth required |

**Streaming:** `stream=true` is supported. Uses FastAPI `StreamingResponse` with SSE chunks passed
directly from litellm's async generator. No buffering.

**Model routing:** Client sends `"model": "llama3"` → gateway looks up alias in `config.yaml` →
resolves to `ollama/llama3` with configured `api_base`. If alias not found → 404 with JSON error.

**Error handling:** litellm exceptions are caught and mapped to HTTP status codes:
- `AuthenticationError` → 401
- `RateLimitError` (from upstream LLM) → 429
- `NotFoundError` → 404
- `ServiceUnavailableError`, timeout → 503
- All others → 500

All errors return a consistent JSON shape:
```json
{
  "error": {
    "message": "...",
    "type": "...",
    "code": 500
  }
}
```

---

### 4. Logger Callback (`callbacks/logger.py`)

A custom litellm callback class implementing `async_on_success` and `async_on_failure`.

**JSONL record schema:**
```json
{
  "timestamp": "2026-05-03T12:00:00.123Z",
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "user_id": "sub-from-oidc",
  "model_alias": "gpt-4o",
  "model_actual": "openai/gpt-4o",
  "input_tokens": 512,
  "output_tokens": 128,
  "total_tokens": 640,
  "cost_usd": 0.00384,
  "latency_ms": 1240,
  "status": "success",
  "error": null,
  "stream": false,
  "hostname": "gateway-1"
}
```

- `cost_usd` is computed by litellm from its built-in pricing table — no manual calculation
- `hostname` identifies the instance in aggregated S3 logs
- `request_id` is a UUID generated at route entry, passed via `litellm.acompletion(metadata={"request_id": ...})`, and retrieved in the callback from `kwargs["litellm_params"]["metadata"]["request_id"]`
- File writes use a **shared** `asyncio.Lock` defined in `app/state.py` — the same lock instance is imported by both the logger callback and the S3 sync worker to prevent write/rotate races
- Log file: `/data/logs/usage.jsonl` (append-only)

---

### 5. S3 Sync Worker (`workers/s3_sync.py`)

Runs as an `asyncio` background task started in FastAPI's lifespan context manager.

**Every 5 minutes:**
```
1. Acquire shared asyncio.Lock from app/state.py (same lock used by logger callback)
2. If file is empty or does not exist → release lock, skip cycle
3. Rename usage.jsonl to usage-<ISO-timestamp>-<hostname>.jsonl  (atomic on Linux)
4. Release lock
5. Upload renamed file to S3:
     key: {S3_PREFIX}/YYYY/MM/DD/usage-<timestamp>-<hostname>.jsonl
6. On success → delete local rotated file
7. On failure → leave rotated file on disk, log warning, retry next cycle
```

**On startup (before accepting traffic):**
Scan `/data/logs/` for any `usage-*.jsonl` files not yet uploaded (surviving a previous crash) and
upload them in order.

**S3 client:** `aioboto3` — fully async, never blocks the event loop.

**S3-compatible support:** Controlled entirely by `AWS_ENDPOINT_URL` env var:
- AWS S3: leave `AWS_ENDPOINT_URL` unset
- Cloudflare R2: `AWS_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com`
- MinIO: `AWS_ENDPOINT_URL=http://minio:9000`

---

### 6. Configuration (`config.py`)

All settings from environment variables. No secrets in files.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OIDC_ISSUER` | Yes | — | OIDC provider issuer URL |
| `OIDC_AUDIENCE` | Yes | — | Expected `aud` claim value |
| `OIDC_DEFAULT_RATE_LIMIT` | No | `60` | RPM if JWT has no `rate_limit_rpm` claim |
| `JWKS_CACHE_TTL` | No | `300` | JWKS cache TTL in seconds |
| `KEYDB_URL` | Yes | — | `redis://keydb:6379` |
| `S3_BUCKET` | Yes | — | Target S3 bucket name |
| `S3_PREFIX` | No | `logs` | Key prefix in bucket |
| `AWS_ACCESS_KEY_ID` | Yes | — | S3 credentials |
| `AWS_SECRET_ACCESS_KEY` | Yes | — | S3 credentials |
| `AWS_REGION` | No | `us-east-1` | S3 region |
| `AWS_ENDPOINT_URL` | No | — | Override for R2/MinIO |
| `LOG_DIR` | No | `/data/logs` | Local log directory |
| `S3_SYNC_INTERVAL` | No | `300` | Sync interval in seconds |
| `PORT` | No | `8000` | Listen port |
| `CONFIG_PATH` | No | `/app/config.yaml` | Model config file path |

**Model config (`config.yaml`)** — mounted as read-only volume:
```yaml
models:
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_key: env/OPENAI_API_KEY

  - model_name: claude-3-5-sonnet
    litellm_params:
      model: anthropic/claude-3-5-sonnet-20241022
      api_key: env/ANTHROPIC_API_KEY

  - model_name: llama3
    litellm_params:
      model: ollama/llama3
      api_base: http://ollama-host:11434

  - model_name: default
    litellm_params:
      model: openai/gpt-4o
      api_key: env/OPENAI_API_KEY
```

---

### 7. Docker & Deployment

**Dockerfile (multi-stage, ARM64):**
```
Stage 1 — builder (python:3.11-slim)
  COPY requirements.txt
  RUN pip install --prefix=/install --no-cache-dir -r requirements.txt

Stage 2 — runtime (python:3.11-slim)
  COPY --from=builder /install /usr/local
  COPY app/ /app/app/
  RUN useradd -u 1000 -m gateway
  USER gateway
  EXPOSE 8000
  CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
```

Single uvicorn worker — appropriate for 1 CPU. `--workers 1` avoids process-forking overhead.

**`docker-compose.yml`:**
```yaml
version: "3.9"
services:
  gateway:
    build: .
    ports:
      - "8000:8000"
    volumes:
      - ./config.yaml:/app/config.yaml:ro
      - logs:/data/logs
    env_file: .env
    depends_on:
      keydb:
        condition: service_started
    restart: unless-stopped
    mem_limit: 512m

  keydb:
    image: eqalpha/keydb:latest
    command: >
      keydb-server
      --maxmemory 32mb
      --maxmemory-policy allkeys-lru
      --save ""
      --appendonly no
    restart: unless-stopped
    mem_limit: 64m

volumes:
  logs:
```

---

## Python Dependencies

```
fastapi
uvicorn[standard]
litellm
python-jose[cryptography]    # JWT validation
httpx                        # async JWKS fetch
redis                        # KeyDB client (redis-py, RESP compatible)
aioboto3                     # async S3 upload
pyyaml                       # config.yaml parsing
```

---

## Stateless & Scalability Properties

| Property | How it is achieved |
|----------|--------------------|
| No server-side session state | JWT carries all identity; validated on every request |
| Cross-instance rate limiting | KeyDB is shared state; all instances hit the same KeyDB |
| No shared filesystem required | Each instance writes logs to its own local volume, syncs to S3 with hostname-scoped keys |
| Config changes without rebuild | `config.yaml` and `.env` are volume/env-mounted |
| Horizontal scale | Add instances behind round-robin LB; point each to the same KeyDB and S3 bucket |

---

## What Is Deliberately Excluded

- No admin UI or admin API routes
- No Prisma / PostgreSQL / SQLite for gateway state
- No Redis Cluster or KeyDB replication (single KeyDB instance per deployment)
- No real-time usage dashboard (logs are queryable via S3 + `jq` or any analytics tool)
- No `nbf` / `jti` JWT claim validation (minimal attack surface, add if required)
- No per-user spend alerts (out of scope; derive from S3 logs with external tooling)
