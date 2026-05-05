# gateway-auth Go CLI — Design Spec

**Date:** 2026-05-05
**Status:** Approved
**Goal:** A Go CLI tool that performs browser-based OIDC login and auto-refreshes the JWT token so Claude Code can connect to the LiteLLM gateway without manual token management.

---

## Problem

The LiteLLM gateway requires a valid JWT (`Authorization: Bearer <token>`) on every request. Claude Code needs a way to obtain and automatically renew that token without the user having to manually copy-paste JWTs.

---

## Solution Overview

A Go binary (`gateway-auth`) with two subcommands:

| Command | Who runs it | What it does |
|---------|------------|--------------|
| `gateway-auth login` | User (once, or when session expires) | Browser-based OIDC PKCE login → stores tokens → configures `~/.claude/settings.json` |
| `gateway-auth helper` | Claude Code (automatically, on TTL) | Reads stored tokens → refreshes if near expiry → prints JWT to stdout |

---

## Architecture

### File Layout

```
gateway-auth/
├── main.go       # subcommand dispatch (login / helper)
├── login.go      # login subcommand: OIDC PKCE flow + settings.json update
├── helper.go     # helper subcommand: token refresh + stdout print
├── oidc.go       # OIDC discovery, authorization URL, code exchange, token refresh
├── store.go      # token persistence (~/.config/gateway-auth/tokens.json)
├── claude.go     # ~/.claude/settings.json read/write (merge, not overwrite)
└── go.mod
```

### Component Responsibilities

- **`oidc.go`**: All HTTP calls to the OIDC provider. Fetches discovery doc, builds authorization URL with PKCE, exchanges authorization code for tokens, performs refresh_token grant.
- **`store.go`**: Reads and writes `~/.config/gateway-auth/tokens.json`. Contains: `access_token`, `id_token`, `refresh_token`, `expires_at` (RFC3339 timestamp), `token_endpoint`.
- **`claude.go`**: Reads `~/.claude/settings.json`, merges gateway config into `env` block and sets `apiKeyHelper`, writes back. Never clobbers keys it did not set.
- **`login.go`**: Orchestrates the full login flow (see below). Calls `oidc.go`, `store.go`, `claude.go`.
- **`helper.go`**: Called by Claude Code. Reads env vars + token store, refreshes if needed, prints JWT to stdout.

---

## Login Flow (`gateway-auth login`)

1. **Collect config** — If `GATEWAY_ISSUER_URL`, `GATEWAY_CLIENT_ID`, `GATEWAY_URL` are not already set in `settings.json` env, prompt the user interactively (or accept `--issuer`, `--client-id`, `--gateway-url`, `--port` flags).

2. **OIDC discovery** — GET `{issuer}/.well-known/openid-configuration` to retrieve `authorization_endpoint` and `token_endpoint`.

3. **PKCE setup** — Generate cryptographically random `code_verifier` (43–128 chars from `[A-Za-z0-9._~-]`). Compute `code_challenge = base64url(sha256(code_verifier))`. Generate random `state`.

4. **Open browser** — Build authorization URL:
   ```
   {authorization_endpoint}
     ?response_type=code
     &client_id={client_id}
     &redirect_uri=http://localhost:{port}/callback
     &scope=openid
     &code_challenge={code_challenge}
     &code_challenge_method=S256
     &state={state}
   ```
   Open using `github.com/pkg/browser` (pure Go, no CGO — cross-compiles without friction):
   - macOS → `open`
   - Linux → `xdg-open`, falls back to `x-www-browser`, `www-browser`
   - Windows → `rundll32 url.dll,FileProtocolHandler`
   - FreeBSD/OpenBSD → `xdg-open`
   If the browser cannot be opened (e.g. headless server), print the URL to stdout with instructions to open it manually.

5. **Local callback server** — Listen on `http://localhost:{port}/callback`. Validate `state`. On success → respond with a success HTML page. On error → respond with an error HTML page showing the specific reason and `gateway-auth login` retry instruction.

6. **Token exchange** — POST to `token_endpoint`:
   ```
   grant_type=authorization_code
   code={auth_code}
   redirect_uri=http://localhost:{port}/callback
   client_id={client_id}
   code_verifier={code_verifier}
   ```

7. **Store tokens** — Write to `~/.config/gateway-auth/tokens.json`:
   ```json
   {
     "access_token": "...",
     "id_token": "...",
     "refresh_token": "...",
     "expires_at": "2026-05-05T11:30:00Z",
     "token_endpoint": "https://auth.example.com/realms/x/protocol/openid-connect/token"
   }
   ```

8. **Update `~/.claude/settings.json`** — Merge the following into the file (preserve all other existing keys):
   ```json
   {
     "apiKeyHelper": "/absolute/path/to/gateway-auth helper",
     "env": {
       "ANTHROPIC_BASE_URL": "{gateway_url}",
       "CLAUDE_CODE_API_KEY_HELPER_TTL_MS": "{expires_in * 1000} (ms, from token response expires_in field)",
       "GATEWAY_ISSUER_URL": "{issuer_url}",
       "GATEWAY_CLIENT_ID": "{client_id}",
       "GATEWAY_REDIRECT_PORT": "{port}",
       "GATEWAY_TOKEN_TYPE": "access_token"
     }
   }
   ```

9. **Print success** to terminal: `"Login successful. Claude Code is now configured to use {gateway_url}."`

---

## Helper Flow (`gateway-auth helper`)

Called by Claude Code on TTL expiry. Reads config from environment variables (injected by Claude Code from `settings.json`'s `env` block).

1. Read required env vars: `GATEWAY_CLIENT_ID`, `GATEWAY_TOKEN_TYPE`.
2. Load token store from `~/.config/gateway-auth/tokens.json`.
3. **If token valid** (> 60 seconds until `expires_at`) → print token to stdout, exit 0.
4. **If token near expiry or expired**:
   a. POST refresh grant to `token_endpoint` using `refresh_token`.
   b. On success → update token store, print new token to stdout, exit 0.
   c. On failure → print error to stderr, append to `~/.config/gateway-auth/error.log`, exit 1.

**Exit 1 error messages:**
- Expired/revoked refresh token: `"session expired — run: gateway-auth login"`
- Network error: `"could not reach OIDC provider: {reason}"`
- Missing token store: `"not logged in — run: gateway-auth login"`

---

## Browser Error Pages

Both success and error are displayed in the local callback server's HTTP response (HTML):

**Success:**
> Login successful! You can close this tab.
> Claude Code is now connected to the LiteLLM gateway.

**Error:**
> Login failed: `{error_description}`
> Please close this tab and run `gateway-auth login` to try again.

Error cases include: `access_denied`, `invalid_request`, state mismatch, token exchange HTTP error (with status code and body excerpt).

---

## Token Storage

**File:** `~/.config/gateway-auth/tokens.json`
**Permissions:** `0600` (owner read/write only)

```json
{
  "access_token": "eyJ...",
  "id_token": "eyJ...",
  "refresh_token": "...",
  "expires_at": "2026-05-05T11:30:00Z",
  "token_endpoint": "https://auth.example.com/token"
}
```

`GATEWAY_TOKEN_TYPE` in `settings.json` env controls which token is printed to stdout by the helper (`access_token` or `id_token`). Default: `access_token`.

---

## `~/.claude/settings.json` Contract

- `claude.go` reads the file (or starts with `{}` if it does not exist).
- Merges only the keys listed in the Login Flow step 8 above.
- Preserves all other top-level keys and nested keys untouched.
- Writes atomically (write temp file, rename).

---

## Dependencies

- `golang.org/x/oauth2` — token exchange and refresh_token grant
- `github.com/pkg/browser` — cross-platform browser open (pure Go, no CGO)
- Standard library for everything else: `net/http`, `crypto/rand`, `crypto/sha256`, `encoding/base64`, `encoding/json`

No external OIDC client library required.

---

## Cross-Platform Builds

Go cross-compilation requires no special toolchain (CGO is not used). Build all targets from any OS:

```makefile
build-all:
    GOOS=darwin  GOARCH=amd64 go build -o dist/gateway-auth-darwin-amd64 .
    GOOS=darwin  GOARCH=arm64 go build -o dist/gateway-auth-darwin-arm64 .
    GOOS=linux   GOARCH=amd64 go build -o dist/gateway-auth-linux-amd64 .
    GOOS=linux   GOARCH=arm64 go build -o dist/gateway-auth-linux-arm64 .
    GOOS=windows GOARCH=amd64 go build -o dist/gateway-auth-windows-amd64.exe .
```

The `Makefile` lives in `gateway-auth/Makefile`. A `build` target builds only the current platform for local development.

---

## Error Logging

`~/.config/gateway-auth/error.log` — append-only, one line per event:
```
2026-05-05T10:30:00Z [helper] refresh failed: token expired — run: gateway-auth login
2026-05-05T10:31:00Z [helper] could not reach OIDC provider: connection refused
```

---

## Out of Scope

- Token revocation on logout (no `gateway-auth logout` command)
- Multi-profile support (single active session only)
- Scopes beyond `openid` (no custom scopes in v1)
- Automated release publishing (e.g. goreleaser + GitHub Actions)
