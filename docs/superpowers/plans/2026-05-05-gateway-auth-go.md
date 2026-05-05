# gateway-auth Go CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Go CLI tool (`gateway-auth`) with `login` (browser OIDC PKCE flow → writes JWT + config to Claude Code) and `helper` (called by Claude Code to auto-refresh the JWT) subcommands.

**Architecture:** `login` opens a browser for OIDC Authorization Code + PKCE flow, receives the callback on a local HTTP server, exchanges the code for tokens, stores them in `~/.config/gateway-auth/tokens.json`, and writes `apiKeyHelper` + gateway env vars into `~/.claude/settings.json`. `helper` is set as the `apiKeyHelper` value — Claude Code calls it when the TTL expires; it checks expiry, refreshes if needed, and prints the JWT to stdout.

**Tech Stack:** Go 1.22, `github.com/pkg/browser` (cross-platform browser open, pure Go/no CGO), stdlib only for everything else (`net/http`, `crypto/rand`, `encoding/json`, etc.)

---

## File Map

| File | Responsibility |
|------|---------------|
| `gateway-auth/go.mod` | Module definition and dependencies |
| `gateway-auth/Makefile` | `build`, `build-all`, `test`, `clean` targets |
| `gateway-auth/store.go` | `TokenStore` struct; `LoadTokenStore()`, `SaveTokenStore()`; `configDir()` |
| `gateway-auth/store_test.go` | Tests for token store round-trip, file permissions |
| `gateway-auth/oidc.go` | `generateCodeVerifier()`, `computeCodeChallenge()`, `generateState()`, `buildAuthURL()`, `discoverOIDC()`, `exchangeCode()`, `refreshTokenGrant()` |
| `gateway-auth/oidc_test.go` | Tests for PKCE correctness, URL building, HTTP calls (httptest mock) |
| `gateway-auth/claude.go` | `ClaudeSettings` type; `LoadClaudeSettings()`, `MergeGatewayConfig()`, `SaveClaudeSettings()`; `claudeSettingsPath()` |
| `gateway-auth/claude_test.go` | Tests for merge (preserves existing keys), atomic write, missing file handling |
| `gateway-auth/helper.go` | `runHelper()`, `printToken()`, `appendErrorLog()` |
| `gateway-auth/helper_test.go` | Tests: valid token prints, near-expiry triggers refresh, missing store exits 1 |
| `gateway-auth/login.go` | `LoginConfig`, `callbackResult`, `runLogin()`, `collectConfig()`, `startCallbackServer()`, `successPage()`, `errorPage()` |
| `gateway-auth/login_test.go` | Tests: callback server handles success/error/state-mismatch |
| `gateway-auth/main.go` | Subcommand dispatch, `usage()` |

---

## Task 1: Scaffold

**Files:**
- Create: `gateway-auth/go.mod`
- Create: `gateway-auth/Makefile`
- Create: `gateway-auth/main.go` (stub)

- [ ] **Step 1: Create the directory and go.mod**

```bash
mkdir -p gateway-auth/dist
```

Write `gateway-auth/go.mod`:
```
module gateway-auth

go 1.22

require github.com/pkg/browser v0.0.0-20240102092130-5ac0b6a4141c
```

- [ ] **Step 2: Fetch dependencies**

```bash
cd gateway-auth && go mod tidy
```

Expected: creates `go.sum`, no errors.

- [ ] **Step 3: Create stub main.go so the module compiles**

Write `gateway-auth/main.go`:
```go
package main

import (
	"fmt"
	"os"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(1)
	}
	fmt.Fprintln(os.Stderr, "not yet implemented")
	os.Exit(1)
}

func usage() {
	fmt.Fprintln(os.Stderr, `gateway-auth — OIDC token helper for Claude Code + LiteLLM gateway

Usage:
  gateway-auth login [--issuer URL] [--client-id ID] [--gateway-url URL] [--port N]
  gateway-auth helper`)
}
```

- [ ] **Step 4: Verify it compiles**

```bash
cd gateway-auth && go build .
```

Expected: produces `gateway-auth` binary, no errors.

- [ ] **Step 5: Create Makefile**

Write `gateway-auth/Makefile`:
```makefile
BINARY := gateway-auth

.PHONY: build build-all test clean

build:
	go build -o $(BINARY) .

build-all: clean
	mkdir -p dist
	GOOS=darwin  GOARCH=amd64 go build -o dist/$(BINARY)-darwin-amd64 .
	GOOS=darwin  GOARCH=arm64 go build -o dist/$(BINARY)-darwin-arm64 .
	GOOS=linux   GOARCH=amd64 go build -o dist/$(BINARY)-linux-amd64 .
	GOOS=linux   GOARCH=arm64 go build -o dist/$(BINARY)-linux-arm64 .
	GOOS=windows GOARCH=amd64 go build -o dist/$(BINARY)-windows-amd64.exe .

test:
	go test ./... -v

clean:
	rm -f $(BINARY)
	rm -rf dist/
```

- [ ] **Step 6: Commit scaffold**

```bash
git add gateway-auth/
git commit -m "feat: scaffold gateway-auth Go module"
```

---

## Task 2: Token Store

**Files:**
- Create: `gateway-auth/store.go`
- Create: `gateway-auth/store_test.go`

- [ ] **Step 1: Write failing tests**

Write `gateway-auth/store_test.go`:
```go
package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestTokenStoreRoundTrip(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())

	want := &TokenStore{
		AccessToken:   "at-123",
		IDToken:       "it-456",
		RefreshToken:  "rt-789",
		ExpiresAt:     time.Now().UTC().Truncate(time.Second).Add(time.Hour),
		TokenEndpoint: "https://auth.example.com/token",
	}

	if err := SaveTokenStore(want); err != nil {
		t.Fatalf("SaveTokenStore: %v", err)
	}

	got, err := LoadTokenStore()
	if err != nil {
		t.Fatalf("LoadTokenStore: %v", err)
	}

	if got.AccessToken != want.AccessToken {
		t.Errorf("AccessToken: got %q, want %q", got.AccessToken, want.AccessToken)
	}
	if got.RefreshToken != want.RefreshToken {
		t.Errorf("RefreshToken: got %q, want %q", got.RefreshToken, want.RefreshToken)
	}
	if !got.ExpiresAt.Equal(want.ExpiresAt) {
		t.Errorf("ExpiresAt: got %v, want %v", got.ExpiresAt, want.ExpiresAt)
	}
	if got.TokenEndpoint != want.TokenEndpoint {
		t.Errorf("TokenEndpoint: got %q, want %q", got.TokenEndpoint, want.TokenEndpoint)
	}
}

func TestTokenStoreFilePermissions(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("GATEWAY_AUTH_HOME", dir)

	ts := &TokenStore{AccessToken: "x", ExpiresAt: time.Now().Add(time.Hour)}
	if err := SaveTokenStore(ts); err != nil {
		t.Fatal(err)
	}

	info, err := os.Stat(filepath.Join(dir, "tokens.json"))
	if err != nil {
		t.Fatal(err)
	}
	if perm := info.Mode().Perm(); perm != 0600 {
		t.Errorf("expected permissions 0600, got %o", perm)
	}
}

func TestLoadTokenStoreMissing(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())

	_, err := LoadTokenStore()
	if err == nil {
		t.Fatal("expected error for missing token store, got nil")
	}
}
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd gateway-auth && go test ./... -run TestTokenStore -v
```

Expected: compilation errors — `TokenStore`, `SaveTokenStore`, `LoadTokenStore` not defined.

- [ ] **Step 3: Implement store.go**

Write `gateway-auth/store.go`:
```go
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// TokenStore holds the OIDC tokens persisted between invocations.
type TokenStore struct {
	AccessToken   string    `json:"access_token"`
	IDToken       string    `json:"id_token,omitempty"`
	RefreshToken  string    `json:"refresh_token,omitempty"`
	ExpiresAt     time.Time `json:"expires_at"`
	TokenEndpoint string    `json:"token_endpoint"`
}

// configDir returns (and creates if needed) ~/.config/gateway-auth.
// Set GATEWAY_AUTH_HOME env var to override (used in tests).
func configDir() (string, error) {
	if override := os.Getenv("GATEWAY_AUTH_HOME"); override != "" {
		if err := os.MkdirAll(override, 0700); err != nil {
			return "", fmt.Errorf("cannot create config dir: %w", err)
		}
		return override, nil
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("cannot find home dir: %w", err)
	}
	dir := filepath.Join(home, ".config", "gateway-auth")
	if err := os.MkdirAll(dir, 0700); err != nil {
		return "", fmt.Errorf("cannot create config dir: %w", err)
	}
	return dir, nil
}

// LoadTokenStore reads ~/.config/gateway-auth/tokens.json.
func LoadTokenStore() (*TokenStore, error) {
	dir, err := configDir()
	if err != nil {
		return nil, err
	}
	path := filepath.Join(dir, "tokens.json")
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("not logged in — run: gateway-auth login")
	}
	var ts TokenStore
	if err := json.Unmarshal(data, &ts); err != nil {
		return nil, fmt.Errorf("invalid token store: %w", err)
	}
	return &ts, nil
}

// SaveTokenStore atomically writes the token store to ~/.config/gateway-auth/tokens.json.
func SaveTokenStore(ts *TokenStore) error {
	dir, err := configDir()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(ts, "", "  ")
	if err != nil {
		return fmt.Errorf("cannot marshal token store: %w", err)
	}
	path := filepath.Join(dir, "tokens.json")
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0600); err != nil {
		return fmt.Errorf("cannot write token store: %w", err)
	}
	return os.Rename(tmp, path)
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd gateway-auth && go test ./... -run TestTokenStore -v
```

Expected:
```
--- PASS: TestTokenStoreRoundTrip (0.00s)
--- PASS: TestTokenStoreFilePermissions (0.00s)
--- PASS: TestLoadTokenStoreMissing (0.00s)
PASS
```

- [ ] **Step 5: Commit**

```bash
git add gateway-auth/store.go gateway-auth/store_test.go
git commit -m "feat: token store with atomic write and 0600 permissions"
```

---

## Task 3: OIDC Module

**Files:**
- Create: `gateway-auth/oidc.go`
- Create: `gateway-auth/oidc_test.go`

- [ ] **Step 1: Write failing tests for pure functions**

Write `gateway-auth/oidc_test.go`:
```go
package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestGenerateCodeVerifier(t *testing.T) {
	v, err := generateCodeVerifier()
	if err != nil {
		t.Fatal(err)
	}
	if len(v) < 43 || len(v) > 128 {
		t.Errorf("verifier length %d not in [43,128]", len(v))
	}
	allowed := "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
	for _, c := range v {
		if !strings.ContainsRune(allowed, c) {
			t.Errorf("verifier contains invalid char %q", c)
		}
	}
}

func TestComputeCodeChallenge(t *testing.T) {
	verifier := "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
	// Expected: base64url(sha256(verifier))
	h := sha256.Sum256([]byte(verifier))
	want := base64.RawURLEncoding.EncodeToString(h[:])
	got := computeCodeChallenge(verifier)
	if got != want {
		t.Errorf("got %q, want %q", got, want)
	}
}

func TestGenerateState(t *testing.T) {
	s1, err := generateState()
	if err != nil {
		t.Fatal(err)
	}
	s2, _ := generateState()
	if s1 == s2 {
		t.Error("two states should not be equal")
	}
	if len(s1) != 32 { // 16 bytes hex = 32 chars
		t.Errorf("state length: got %d, want 32", len(s1))
	}
}

func TestBuildAuthURL(t *testing.T) {
	got := buildAuthURL(
		"https://auth.example.com/authorize",
		"my-client",
		"http://localhost:9876/callback",
		"challenge-abc",
		"state-xyz",
	)
	for _, want := range []string{
		"response_type=code",
		"client_id=my-client",
		"redirect_uri=http%3A%2F%2Flocalhost%3A9876%2Fcallback",
		"scope=openid",
		"code_challenge=challenge-abc",
		"code_challenge_method=S256",
		"state=state-xyz",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("URL missing %q\nfull URL: %s", want, got)
		}
	}
}

func TestDiscoverOIDC(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/.well-known/openid-configuration" {
			http.NotFound(w, r)
			return
		}
		json.NewEncoder(w).Encode(map[string]string{
			"authorization_endpoint": "https://auth.example.com/authorize",
			"token_endpoint":         "https://auth.example.com/token",
		})
	}))
	defer srv.Close()

	d, err := discoverOIDC(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	if d.AuthorizationEndpoint != "https://auth.example.com/authorize" {
		t.Errorf("AuthorizationEndpoint: got %q", d.AuthorizationEndpoint)
	}
	if d.TokenEndpoint != "https://auth.example.com/token" {
		t.Errorf("TokenEndpoint: got %q", d.TokenEndpoint)
	}
}

func TestExchangeCode(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		if r.FormValue("grant_type") != "authorization_code" {
			http.Error(w, "bad grant_type", 400)
			return
		}
		if r.FormValue("code") != "auth-code-123" {
			http.Error(w, "bad code", 400)
			return
		}
		if r.FormValue("code_verifier") != "my-verifier" {
			http.Error(w, "bad verifier", 400)
			return
		}
		json.NewEncoder(w).Encode(TokenResponse{
			AccessToken:  "at-new",
			RefreshToken: "rt-new",
			ExpiresIn:    3600,
		})
	}))
	defer srv.Close()

	tr, err := exchangeCode(srv.URL, "test-client", "auth-code-123", "http://localhost:9876/callback", "my-verifier")
	if err != nil {
		t.Fatal(err)
	}
	if tr.AccessToken != "at-new" {
		t.Errorf("AccessToken: got %q", tr.AccessToken)
	}
	if tr.ExpiresIn != 3600 {
		t.Errorf("ExpiresIn: got %d", tr.ExpiresIn)
	}
}

func TestRefreshTokenGrant(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		if r.FormValue("grant_type") != "refresh_token" {
			http.Error(w, "bad grant_type", 400)
			return
		}
		if r.FormValue("refresh_token") != "rt-old" {
			http.Error(w, "bad refresh_token", 400)
			return
		}
		json.NewEncoder(w).Encode(TokenResponse{
			AccessToken:  "at-refreshed",
			RefreshToken: "rt-refreshed",
			ExpiresIn:    3600,
		})
	}))
	defer srv.Close()

	tr, err := refreshTokenGrant(srv.URL, "test-client", "rt-old")
	if err != nil {
		t.Fatal(err)
	}
	if tr.AccessToken != "at-refreshed" {
		t.Errorf("AccessToken: got %q", tr.AccessToken)
	}
}

func TestRefreshTokenGrantServerError(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"error":"invalid_grant"}`, 400)
	}))
	defer srv.Close()

	_, err := refreshTokenGrant(srv.URL, "client", "bad-token")
	if err == nil {
		t.Fatal("expected error for 400 response")
	}
}
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd gateway-auth && go test ./... -run "TestGenerate|TestCompute|TestBuildAuth|TestDiscover|TestExchange|TestRefresh" -v
```

Expected: compile errors — functions not defined yet.

- [ ] **Step 3: Implement oidc.go**

Write `gateway-auth/oidc.go`:
```go
package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
)

// OIDCDiscovery holds the fields we need from the OIDC discovery document.
type OIDCDiscovery struct {
	AuthorizationEndpoint string `json:"authorization_endpoint"`
	TokenEndpoint         string `json:"token_endpoint"`
}

// TokenResponse is the OIDC token endpoint response.
type TokenResponse struct {
	AccessToken  string `json:"access_token"`
	IDToken      string `json:"id_token,omitempty"`
	RefreshToken string `json:"refresh_token,omitempty"`
	ExpiresIn    int    `json:"expires_in"`
}

// generateCodeVerifier returns a cryptographically random PKCE code verifier.
func generateCodeVerifier() (string, error) {
	const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
	b := make([]byte, 64)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("cannot generate code verifier: %w", err)
	}
	for i, v := range b {
		b[i] = chars[int(v)%len(chars)]
	}
	return string(b), nil
}

// computeCodeChallenge returns base64url(sha256(verifier)) — the S256 PKCE challenge.
func computeCodeChallenge(verifier string) string {
	h := sha256.Sum256([]byte(verifier))
	return base64.RawURLEncoding.EncodeToString(h[:])
}

// generateState returns a random hex string for CSRF protection.
func generateState() (string, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("cannot generate state: %w", err)
	}
	return hex.EncodeToString(b), nil
}

// buildAuthURL assembles the OIDC authorization URL with PKCE parameters.
func buildAuthURL(authEndpoint, clientID, redirectURI, codeChallenge, state string) string {
	v := url.Values{}
	v.Set("response_type", "code")
	v.Set("client_id", clientID)
	v.Set("redirect_uri", redirectURI)
	v.Set("scope", "openid")
	v.Set("code_challenge", codeChallenge)
	v.Set("code_challenge_method", "S256")
	v.Set("state", state)
	return authEndpoint + "?" + v.Encode()
}

// discoverOIDC fetches the OIDC discovery document from {issuer}/.well-known/openid-configuration.
func discoverOIDC(issuerURL string) (*OIDCDiscovery, error) {
	issuerURL = strings.TrimRight(issuerURL, "/")
	resp, err := http.Get(issuerURL + "/.well-known/openid-configuration")
	if err != nil {
		return nil, fmt.Errorf("could not reach OIDC provider: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("OIDC discovery failed: HTTP %d", resp.StatusCode)
	}
	var d OIDCDiscovery
	if err := json.NewDecoder(resp.Body).Decode(&d); err != nil {
		return nil, fmt.Errorf("invalid OIDC discovery response: %w", err)
	}
	return &d, nil
}

// exchangeCode exchanges an authorization code for tokens using PKCE.
func exchangeCode(tokenEndpoint, clientID, code, redirectURI, codeVerifier string) (*TokenResponse, error) {
	v := url.Values{
		"grant_type":    {"authorization_code"},
		"code":          {code},
		"redirect_uri":  {redirectURI},
		"client_id":     {clientID},
		"code_verifier": {codeVerifier},
	}
	resp, err := http.PostForm(tokenEndpoint, v)
	if err != nil {
		return nil, fmt.Errorf("could not reach OIDC provider: %w", err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusOK {
		excerpt := string(body)
		if len(excerpt) > 200 {
			excerpt = excerpt[:200]
		}
		return nil, fmt.Errorf("token exchange failed (HTTP %d): %s", resp.StatusCode, excerpt)
	}
	var tr TokenResponse
	if err := json.Unmarshal(body, &tr); err != nil {
		return nil, fmt.Errorf("invalid token response: %w", err)
	}
	return &tr, nil
}

// refreshTokenGrant exchanges a refresh token for a new access token.
func refreshTokenGrant(tokenEndpoint, clientID, refreshTok string) (*TokenResponse, error) {
	v := url.Values{
		"grant_type":    {"refresh_token"},
		"refresh_token": {refreshTok},
		"client_id":     {clientID},
	}
	resp, err := http.PostForm(tokenEndpoint, v)
	if err != nil {
		return nil, fmt.Errorf("could not reach OIDC provider: %w", err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusOK {
		excerpt := string(body)
		if len(excerpt) > 200 {
			excerpt = excerpt[:200]
		}
		return nil, fmt.Errorf("refresh failed (HTTP %d): %s", resp.StatusCode, excerpt)
	}
	var tr TokenResponse
	if err := json.Unmarshal(body, &tr); err != nil {
		return nil, fmt.Errorf("invalid token response: %w", err)
	}
	return &tr, nil
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd gateway-auth && go test ./... -run "TestGenerate|TestCompute|TestBuildAuth|TestDiscover|TestExchange|TestRefresh" -v
```

Expected: all 7 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add gateway-auth/oidc.go gateway-auth/oidc_test.go
git commit -m "feat: OIDC PKCE helpers, discovery, code exchange, refresh"
```

---

## Task 4: Claude Settings

**Files:**
- Create: `gateway-auth/claude.go`
- Create: `gateway-auth/claude_test.go`

- [ ] **Step 1: Write failing tests**

Write `gateway-auth/claude_test.go`:
```go
package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestLoadClaudeSettingsMissing(t *testing.T) {
	t.Setenv("CLAUDE_HOME", t.TempDir())
	s, err := LoadClaudeSettings()
	if err != nil {
		t.Fatalf("expected empty settings for missing file, got error: %v", err)
	}
	if len(s) != 0 {
		t.Errorf("expected empty map, got %v", s)
	}
}

func TestLoadClaudeSettingsExisting(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("CLAUDE_HOME", dir)

	existing := map[string]interface{}{
		"someOtherKey": "someValue",
		"env": map[string]interface{}{
			"MY_VAR": "hello",
		},
	}
	data, _ := json.Marshal(existing)
	os.WriteFile(filepath.Join(dir, "settings.json"), data, 0600)

	s, err := LoadClaudeSettings()
	if err != nil {
		t.Fatal(err)
	}
	if s["someOtherKey"] != "someValue" {
		t.Errorf("expected someOtherKey=someValue, got %v", s["someOtherKey"])
	}
}

func TestMergeGatewayConfigPreservesExistingKeys(t *testing.T) {
	settings := ClaudeSettings{
		"someOtherKey": "preserved",
		"env": map[string]interface{}{
			"MY_EXISTING_VAR": "keep-me",
		},
	}

	result := MergeGatewayConfig(settings,
		"/usr/local/bin/gateway-auth",
		"http://gateway:8000",
		3600000,
		"https://auth.example.com",
		"my-client",
		9876,
	)

	// Existing top-level key preserved
	if result["someOtherKey"] != "preserved" {
		t.Errorf("someOtherKey was overwritten")
	}

	// apiKeyHelper set
	if result["apiKeyHelper"] != "/usr/local/bin/gateway-auth helper" {
		t.Errorf("apiKeyHelper: got %v", result["apiKeyHelper"])
	}

	// Existing env var preserved
	env := result["env"].(map[string]interface{})
	if env["MY_EXISTING_VAR"] != "keep-me" {
		t.Errorf("MY_EXISTING_VAR was overwritten")
	}

	// Gateway env vars set
	if env["ANTHROPIC_BASE_URL"] != "http://gateway:8000" {
		t.Errorf("ANTHROPIC_BASE_URL: got %v", env["ANTHROPIC_BASE_URL"])
	}
	if env["GATEWAY_CLIENT_ID"] != "my-client" {
		t.Errorf("GATEWAY_CLIENT_ID: got %v", env["GATEWAY_CLIENT_ID"])
	}
	if env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"] != "3600000" {
		t.Errorf("TTL: got %v", env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"])
	}
	if env["GATEWAY_REDIRECT_PORT"] != "9876" {
		t.Errorf("GATEWAY_REDIRECT_PORT: got %v", env["GATEWAY_REDIRECT_PORT"])
	}
	if env["GATEWAY_TOKEN_TYPE"] != "access_token" {
		t.Errorf("GATEWAY_TOKEN_TYPE: got %v", env["GATEWAY_TOKEN_TYPE"])
	}
}

func TestSaveClaudeSettingsAtomic(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("CLAUDE_HOME", dir)

	s := ClaudeSettings{"key": "value"}
	if err := SaveClaudeSettings(s); err != nil {
		t.Fatal(err)
	}

	// No .tmp file left behind
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if filepath.Ext(e.Name()) == ".tmp" {
			t.Errorf("temp file left behind: %s", e.Name())
		}
	}

	// File is valid JSON
	data, _ := os.ReadFile(filepath.Join(dir, "settings.json"))
	var out map[string]interface{}
	if err := json.Unmarshal(data, &out); err != nil {
		t.Errorf("saved file is not valid JSON: %v", err)
	}
}
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd gateway-auth && go test ./... -run "TestLoadClaude|TestMerge|TestSaveClaude" -v
```

Expected: compile errors — `ClaudeSettings`, `LoadClaudeSettings`, `MergeGatewayConfig`, `SaveClaudeSettings` not defined.

- [ ] **Step 3: Implement claude.go**

Write `gateway-auth/claude.go`:
```go
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// ClaudeSettings is the parsed ~/.claude/settings.json as a generic map
// so unknown keys are preserved on read/write.
type ClaudeSettings map[string]interface{}

// claudeSettingsPath returns ~/.claude/settings.json.
// Set CLAUDE_HOME env var to override ~/.claude (used in tests).
func claudeSettingsPath() (string, error) {
	if override := os.Getenv("CLAUDE_HOME"); override != "" {
		return filepath.Join(override, "settings.json"), nil
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("cannot find home dir: %w", err)
	}
	return filepath.Join(home, ".claude", "settings.json"), nil
}

// LoadClaudeSettings reads ~/.claude/settings.json.
// Returns an empty map if the file does not exist.
func LoadClaudeSettings() (ClaudeSettings, error) {
	path, err := claudeSettingsPath()
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return ClaudeSettings{}, nil
	}
	if err != nil {
		return nil, fmt.Errorf("cannot read Claude settings: %w", err)
	}
	var s ClaudeSettings
	if err := json.Unmarshal(data, &s); err != nil {
		return nil, fmt.Errorf("invalid settings.json: %w", err)
	}
	return s, nil
}

// MergeGatewayConfig merges gateway configuration into the settings map.
// It preserves all existing keys it did not set.
func MergeGatewayConfig(settings ClaudeSettings, helperPath, gatewayURL string, ttlMS int64, issuerURL, clientID string, port int) ClaudeSettings {
	settings["apiKeyHelper"] = helperPath + " helper"

	env, _ := settings["env"].(map[string]interface{})
	if env == nil {
		env = make(map[string]interface{})
	}
	env["ANTHROPIC_BASE_URL"] = gatewayURL
	env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"] = fmt.Sprintf("%d", ttlMS)
	env["GATEWAY_ISSUER_URL"] = issuerURL
	env["GATEWAY_CLIENT_ID"] = clientID
	env["GATEWAY_REDIRECT_PORT"] = fmt.Sprintf("%d", port)
	env["GATEWAY_TOKEN_TYPE"] = "access_token"
	settings["env"] = env

	return settings
}

// SaveClaudeSettings atomically writes settings to ~/.claude/settings.json.
func SaveClaudeSettings(settings ClaudeSettings) error {
	path, err := claudeSettingsPath()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return fmt.Errorf("cannot create .claude dir: %w", err)
	}
	data, err := json.MarshalIndent(settings, "", "  ")
	if err != nil {
		return fmt.Errorf("cannot marshal settings: %w", err)
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0600); err != nil {
		return fmt.Errorf("cannot write settings: %w", err)
	}
	return os.Rename(tmp, path)
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd gateway-auth && go test ./... -run "TestLoadClaude|TestMerge|TestSaveClaude" -v
```

Expected: all 4 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add gateway-auth/claude.go gateway-auth/claude_test.go
git commit -m "feat: Claude settings.json read/merge/write with key preservation"
```

---

## Task 5: Helper Command

**Files:**
- Create: `gateway-auth/helper.go`
- Create: `gateway-auth/helper_test.go`

- [ ] **Step 1: Write failing tests**

Write `gateway-auth/helper_test.go`:
```go
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

// captureStdout redirects os.Stdout during fn, returns what was written.
func captureStdout(fn func()) string {
	r, w, _ := os.Pipe()
	old := os.Stdout
	os.Stdout = w
	fn()
	w.Close()
	os.Stdout = old
	var buf bytes.Buffer
	io.Copy(&buf, r)
	return buf.String()
}

func TestHelperValidToken(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")
	t.Setenv("GATEWAY_TOKEN_TYPE", "access_token")

	ts := &TokenStore{
		AccessToken:   "valid-jwt-token",
		RefreshToken:  "rt-unused",
		ExpiresAt:     time.Now().UTC().Add(2 * time.Hour),
		TokenEndpoint: "http://unused",
	}
	if err := SaveTokenStore(ts); err != nil {
		t.Fatal(err)
	}

	var printed string
	var runErr error
	printed = captureStdout(func() {
		runErr = runHelper()
	})

	if runErr != nil {
		t.Fatalf("runHelper returned error: %v", runErr)
	}
	if printed != "valid-jwt-token" {
		t.Errorf("expected stdout 'valid-jwt-token', got %q", printed)
	}
}

func TestHelperIDToken(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")
	t.Setenv("GATEWAY_TOKEN_TYPE", "id_token")

	ts := &TokenStore{
		AccessToken:  "at-unused",
		IDToken:      "my-id-token",
		RefreshToken: "rt-unused",
		ExpiresAt:    time.Now().UTC().Add(2 * time.Hour),
		TokenEndpoint: "http://unused",
	}
	SaveTokenStore(ts)

	printed := captureStdout(func() { runHelper() })
	if printed != "my-id-token" {
		t.Errorf("expected 'my-id-token', got %q", printed)
	}
}

func TestHelperExpiredTokenRefreshes(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")
	t.Setenv("GATEWAY_TOKEN_TYPE", "access_token")

	// Mock token endpoint that returns a new token
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		if r.FormValue("grant_type") != "refresh_token" {
			http.Error(w, "bad grant", 400)
			return
		}
		json.NewEncoder(w).Encode(TokenResponse{
			AccessToken:  "refreshed-token",
			RefreshToken: "new-rt",
			ExpiresIn:    3600,
		})
	}))
	defer srv.Close()

	// Store with expired token
	ts := &TokenStore{
		AccessToken:   "old-token",
		RefreshToken:  "rt-valid",
		ExpiresAt:     time.Now().UTC().Add(-1 * time.Hour), // already expired
		TokenEndpoint: srv.URL,
	}
	SaveTokenStore(ts)

	var printed string
	var runErr error
	printed = captureStdout(func() {
		runErr = runHelper()
	})

	if runErr != nil {
		t.Fatalf("runHelper returned error: %v", runErr)
	}
	if printed != "refreshed-token" {
		t.Errorf("expected 'refreshed-token', got %q", printed)
	}
}

func TestHelperMissingStore(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")

	err := runHelper()
	if err == nil {
		t.Fatal("expected error for missing store")
	}
	if !strings.Contains(err.Error(), "gateway-auth login") {
		t.Errorf("expected error to mention 'gateway-auth login', got: %v", err)
	}
}

func TestHelperMissingClientID(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "") // unset

	err := runHelper()
	if err == nil {
		t.Fatal("expected error for missing GATEWAY_CLIENT_ID")
	}
	if !strings.Contains(err.Error(), "gateway-auth login") {
		t.Errorf("expected mention of 'gateway-auth login', got: %v", err)
	}
}

func TestHelperRefreshFails(t *testing.T) {
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"error":"invalid_grant"}`, 400)
	}))
	defer srv.Close()

	ts := &TokenStore{
		AccessToken:   "expired",
		RefreshToken:  "bad-rt",
		ExpiresAt:     time.Now().UTC().Add(-1 * time.Hour),
		TokenEndpoint: srv.URL,
	}
	SaveTokenStore(ts)

	err := runHelper()
	if err == nil {
		t.Fatal("expected error when refresh fails")
	}
	if !strings.Contains(err.Error(), "gateway-auth login") {
		t.Errorf("expected 'gateway-auth login' in error, got: %v", err)
	}
}

func TestHelperErrorLog(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("GATEWAY_AUTH_HOME", dir)
	t.Setenv("GATEWAY_CLIENT_ID", "test-client")

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"error":"invalid_grant"}`, 400)
	}))
	defer srv.Close()

	ts := &TokenStore{
		AccessToken:   "expired",
		RefreshToken:  "bad-rt",
		ExpiresAt:     time.Now().UTC().Add(-1 * time.Hour),
		TokenEndpoint: srv.URL,
	}
	SaveTokenStore(ts)

	runHelper()

	logData, err := os.ReadFile(fmt.Sprintf("%s/error.log", dir))
	if err != nil {
		t.Fatalf("error.log not created: %v", err)
	}
	if !strings.Contains(string(logData), "[helper]") {
		t.Errorf("error.log missing [helper] tag: %s", logData)
	}
}
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd gateway-auth && go test ./... -run "TestHelper" -v
```

Expected: compile errors — `runHelper` not defined.

- [ ] **Step 3: Implement helper.go**

Write `gateway-auth/helper.go`:
```go
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// runHelper is the entry point for the "helper" subcommand.
// Claude Code calls this binary when the apiKeyHelper TTL expires.
// Prints the JWT to stdout on success; returns an error on failure.
func runHelper() error {
	clientID := os.Getenv("GATEWAY_CLIENT_ID")
	if clientID == "" {
		return fmt.Errorf("not configured — run: gateway-auth login")
	}

	tokenType := os.Getenv("GATEWAY_TOKEN_TYPE")
	if tokenType == "" {
		tokenType = "access_token"
	}

	ts, err := LoadTokenStore()
	if err != nil {
		return fmt.Errorf("not logged in — run: gateway-auth login")
	}

	// Token still valid with >60s buffer — print and return.
	if time.Until(ts.ExpiresAt) > 60*time.Second {
		return printToken(ts, tokenType)
	}

	// Refresh the token.
	newTR, err := refreshTokenGrant(ts.TokenEndpoint, clientID, ts.RefreshToken)
	if err != nil {
		appendErrorLog(fmt.Sprintf("refresh failed: %v", err))
		return fmt.Errorf("session expired — run: gateway-auth login")
	}

	// Update the store.
	ts.AccessToken = newTR.AccessToken
	if newTR.IDToken != "" {
		ts.IDToken = newTR.IDToken
	}
	if newTR.RefreshToken != "" {
		ts.RefreshToken = newTR.RefreshToken
	}
	ts.ExpiresAt = time.Now().UTC().Add(time.Duration(newTR.ExpiresIn) * time.Second)

	if err := SaveTokenStore(ts); err != nil {
		appendErrorLog(fmt.Sprintf("save store failed: %v", err))
		// Non-fatal: still print the token.
	}

	return printToken(ts, tokenType)
}

// printToken writes the selected token to stdout (no newline — Claude Code reads raw output).
func printToken(ts *TokenStore, tokenType string) error {
	var tok string
	if tokenType == "id_token" {
		tok = ts.IDToken
	} else {
		tok = ts.AccessToken
	}
	if tok == "" {
		return fmt.Errorf("token not found in store — run: gateway-auth login")
	}
	fmt.Print(tok)
	return nil
}

// appendErrorLog appends a timestamped error line to ~/.config/gateway-auth/error.log.
func appendErrorLog(msg string) {
	dir, err := configDir()
	if err != nil {
		return
	}
	path := filepath.Join(dir, "error.log")
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	if err != nil {
		return
	}
	defer f.Close()
	fmt.Fprintf(f, "%s [helper] %s\n", time.Now().UTC().Format(time.RFC3339), msg)
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd gateway-auth && go test ./... -run "TestHelper" -v
```

Expected: all 7 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add gateway-auth/helper.go gateway-auth/helper_test.go
git commit -m "feat: helper subcommand with token expiry check and auto-refresh"
```

---

## Task 6: Login Command

**Files:**
- Create: `gateway-auth/login.go`
- Create: `gateway-auth/login_test.go`

- [ ] **Step 1: Write failing tests for the callback server**

Write `gateway-auth/login_test.go`:
```go
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestCallbackServerSuccess(t *testing.T) {
	// Mock token endpoint
	tokenSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.ParseForm()
		if r.FormValue("code") != "auth-code-ok" {
			http.Error(w, "bad code", 400)
			return
		}
		json.NewEncoder(w).Encode(TokenResponse{
			AccessToken:  "at-success",
			RefreshToken: "rt-success",
			ExpiresIn:    3600,
		})
	}))
	defer tokenSrv.Close()

	const port = 19876
	state := "test-state-abc"

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	resultCh := make(chan *TokenResponse, 1)
	errCh := make(chan error, 1)

	go func() {
		tr, err := startCallbackServer(ctx, port, state, "verifier-xyz", tokenSrv.URL, "test-client")
		if err != nil {
			errCh <- err
		} else {
			resultCh <- tr
		}
	}()

	// Give server time to bind
	time.Sleep(50 * time.Millisecond)

	// Simulate browser callback
	resp, err := http.Get(fmt.Sprintf("http://localhost:%d/callback?code=auth-code-ok&state=%s", port, state))
	if err != nil {
		t.Fatalf("GET callback: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		t.Errorf("callback page: got HTTP %d", resp.StatusCode)
	}

	select {
	case tr := <-resultCh:
		if tr.AccessToken != "at-success" {
			t.Errorf("AccessToken: got %q", tr.AccessToken)
		}
	case err := <-errCh:
		t.Fatalf("startCallbackServer error: %v", err)
	case <-time.After(3 * time.Second):
		t.Fatal("timeout waiting for callback")
	}
}

func TestCallbackServerStateMismatch(t *testing.T) {
	const port = 19877

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	errCh := make(chan error, 1)
	go func() {
		_, err := startCallbackServer(ctx, port, "expected-state", "verifier", "http://unused", "client")
		errCh <- err
	}()

	time.Sleep(50 * time.Millisecond)

	resp, err := http.Get(fmt.Sprintf("http://localhost:%d/callback?code=x&state=wrong-state", port))
	if err != nil {
		t.Fatalf("GET: %v", err)
	}
	defer resp.Body.Close()

	select {
	case err := <-errCh:
		if err == nil {
			t.Fatal("expected error for state mismatch")
		}
	case <-time.After(3 * time.Second):
		t.Fatal("timeout")
	}
}

func TestCallbackServerProviderError(t *testing.T) {
	const port = 19878

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	errCh := make(chan error, 1)
	go func() {
		_, err := startCallbackServer(ctx, port, "state", "verifier", "http://unused", "client")
		errCh <- err
	}()

	time.Sleep(50 * time.Millisecond)

	// Simulate provider returning an error (e.g. user denied access)
	resp, err := http.Get(fmt.Sprintf("http://localhost:%d/callback?error=access_denied&error_description=User+denied+access&state=state", port))
	if err != nil {
		t.Fatalf("GET: %v", err)
	}
	defer resp.Body.Close()

	select {
	case err := <-errCh:
		if err == nil {
			t.Fatal("expected error for provider error")
		}
	case <-time.After(3 * time.Second):
		t.Fatal("timeout")
	}
}
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd gateway-auth && go test ./... -run "TestCallback" -v
```

Expected: compile errors — `startCallbackServer` not defined.

- [ ] **Step 3: Implement login.go**

Write `gateway-auth/login.go`:
```go
package main

import (
	"bufio"
	"context"
	"flag"
	"fmt"
	"html"
	"net"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/pkg/browser"
)

// LoginConfig holds the parameters for the login flow.
type LoginConfig struct {
	IssuerURL  string
	ClientID   string
	GatewayURL string
	Port       int
}

// callbackResult carries the result from the local callback server back to runLogin.
type callbackResult struct {
	token *TokenResponse
	err   error
}

// runLogin executes the full OIDC PKCE login flow.
func runLogin(cfg *LoginConfig) error {
	// 1. OIDC discovery.
	discovery, err := discoverOIDC(cfg.IssuerURL)
	if err != nil {
		return err
	}

	// 2. PKCE setup.
	codeVerifier, err := generateCodeVerifier()
	if err != nil {
		return fmt.Errorf("could not generate PKCE verifier: %w", err)
	}
	codeChallenge := computeCodeChallenge(codeVerifier)
	state, err := generateState()
	if err != nil {
		return fmt.Errorf("could not generate state: %w", err)
	}

	// 3. Build authorization URL and open browser.
	redirectURI := fmt.Sprintf("http://localhost:%d/callback", cfg.Port)
	authURL := buildAuthURL(discovery.AuthorizationEndpoint, cfg.ClientID, redirectURI, codeChallenge, state)

	fmt.Printf("Opening browser for login...\nIf nothing opens, visit:\n%s\n\n", authURL)
	if err := browser.OpenURL(authURL); err != nil {
		// Non-fatal: user can open manually.
		fmt.Fprintf(os.Stderr, "Could not open browser automatically: %v\n", err)
	}

	// 4. Wait for callback (5-minute timeout).
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()

	tr, err := startCallbackServer(ctx, cfg.Port, state, codeVerifier, discovery.TokenEndpoint, cfg.ClientID)
	if err != nil {
		return fmt.Errorf("login failed: %w", err)
	}

	// 5. Store tokens.
	ts := &TokenStore{
		AccessToken:   tr.AccessToken,
		IDToken:       tr.IDToken,
		RefreshToken:  tr.RefreshToken,
		ExpiresAt:     time.Now().UTC().Add(time.Duration(tr.ExpiresIn) * time.Second),
		TokenEndpoint: discovery.TokenEndpoint,
	}
	if err := SaveTokenStore(ts); err != nil {
		return fmt.Errorf("could not save tokens: %w", err)
	}

	// 6. Update ~/.claude/settings.json.
	helperPath, err := os.Executable()
	if err != nil {
		return fmt.Errorf("could not determine binary path: %w", err)
	}
	settings, err := LoadClaudeSettings()
	if err != nil {
		return fmt.Errorf("could not read Claude settings: %w", err)
	}
	ttlMS := int64(tr.ExpiresIn) * 1000
	settings = MergeGatewayConfig(settings, helperPath, cfg.GatewayURL, ttlMS, cfg.IssuerURL, cfg.ClientID, cfg.Port)
	if err := SaveClaudeSettings(settings); err != nil {
		return fmt.Errorf("could not update Claude settings: %w", err)
	}

	fmt.Printf("Login successful. Claude Code is now configured to use %s.\n", cfg.GatewayURL)
	return nil
}

// startCallbackServer starts a local HTTP server that waits for the OIDC redirect.
// Blocks until a callback is received or ctx is cancelled.
func startCallbackServer(ctx context.Context, port int, expectedState, codeVerifier, tokenEndpoint, clientID string) (*TokenResponse, error) {
	resultCh := make(chan callbackResult, 1)
	redirectURI := fmt.Sprintf("http://localhost:%d/callback", port)

	mux := http.NewServeMux()
	srv := &http.Server{Addr: fmt.Sprintf(":%d", port), Handler: mux}

	mux.HandleFunc("/callback", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		w.Header().Set("Content-Type", "text/html; charset=utf-8")

		// Provider returned an error.
		if errParam := q.Get("error"); errParam != "" {
			desc := q.Get("error_description")
			if desc == "" {
				desc = errParam
			}
			fmt.Fprint(w, errorPage(desc))
			resultCh <- callbackResult{err: fmt.Errorf("%s", desc)}
			return
		}

		// State mismatch (CSRF check).
		if q.Get("state") != expectedState {
			fmt.Fprint(w, errorPage("state mismatch — possible CSRF attack"))
			resultCh <- callbackResult{err: fmt.Errorf("state mismatch")}
			return
		}

		// Exchange the authorization code for tokens.
		tr, err := exchangeCode(tokenEndpoint, clientID, q.Get("code"), redirectURI, codeVerifier)
		if err != nil {
			fmt.Fprint(w, errorPage(err.Error()))
			resultCh <- callbackResult{err: err}
			return
		}

		fmt.Fprint(w, successPage())
		resultCh <- callbackResult{token: tr}
	})

	ln, err := net.Listen("tcp", fmt.Sprintf(":%d", port))
	if err != nil {
		return nil, fmt.Errorf("cannot start callback server on port %d: %w", port, err)
	}
	go srv.Serve(ln)
	defer srv.Shutdown(context.Background())

	select {
	case res := <-resultCh:
		return res.token, res.err
	case <-ctx.Done():
		return nil, fmt.Errorf("login timed out after 5 minutes")
	}
}

// collectConfig gathers login configuration from flags, existing settings, or interactive prompts.
func collectConfig(args []string) (*LoginConfig, error) {
	fs := flag.NewFlagSet("login", flag.ContinueOnError)
	var issuer, clientID, gatewayURL string
	var port int
	fs.StringVar(&issuer, "issuer", "", "OIDC issuer URL")
	fs.StringVar(&clientID, "client-id", "", "OIDC client ID")
	fs.StringVar(&gatewayURL, "gateway-url", "", "LiteLLM gateway URL")
	fs.IntVar(&port, "port", 9876, "Local redirect port")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}

	// Fill from existing settings.json env block.
	settings, _ := LoadClaudeSettings()
	if env, ok := settings["env"].(map[string]interface{}); ok {
		if issuer == "" {
			issuer, _ = env["GATEWAY_ISSUER_URL"].(string)
		}
		if clientID == "" {
			clientID, _ = env["GATEWAY_CLIENT_ID"].(string)
		}
		if gatewayURL == "" {
			gatewayURL, _ = env["ANTHROPIC_BASE_URL"].(string)
		}
		if port == 9876 {
			if portStr, ok := env["GATEWAY_REDIRECT_PORT"].(string); ok {
				fmt.Sscanf(portStr, "%d", &port)
			}
		}
	}

	// Prompt for anything still missing.
	reader := bufio.NewReader(os.Stdin)
	if issuer == "" {
		fmt.Print("OIDC Issuer URL: ")
		issuer, _ = reader.ReadString('\n')
		issuer = strings.TrimSpace(issuer)
	}
	if clientID == "" {
		fmt.Print("Client ID: ")
		clientID, _ = reader.ReadString('\n')
		clientID = strings.TrimSpace(clientID)
	}
	if gatewayURL == "" {
		fmt.Print("LiteLLM Gateway URL: ")
		gatewayURL, _ = reader.ReadString('\n')
		gatewayURL = strings.TrimSpace(gatewayURL)
	}

	issuer = strings.TrimRight(issuer, "/")
	gatewayURL = strings.TrimRight(gatewayURL, "/")

	if issuer == "" || clientID == "" || gatewayURL == "" {
		return nil, fmt.Errorf("--issuer, --client-id, and --gateway-url are required")
	}

	return &LoginConfig{
		IssuerURL:  issuer,
		ClientID:   clientID,
		GatewayURL: gatewayURL,
		Port:       port,
	}, nil
}

func successPage() string {
	return `<!DOCTYPE html><html>
<head><title>Login Successful</title></head>
<body style="font-family:sans-serif;text-align:center;padding:50px">
<h1 style="color:#2e7d32">&#x2713; Login successful!</h1>
<p>You can close this tab.</p>
<p>Claude Code is now connected to the LiteLLM gateway.</p>
</body></html>`
}

func errorPage(reason string) string {
	return fmt.Sprintf(`<!DOCTYPE html><html>
<head><title>Login Failed</title></head>
<body style="font-family:sans-serif;text-align:center;padding:50px">
<h1 style="color:#c62828">&#x2717; Login failed</h1>
<p><code>%s</code></p>
<p>Please close this tab and run <code>gateway-auth login</code> to try again.</p>
</body></html>`, html.EscapeString(reason))
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd gateway-auth && go test ./... -run "TestCallback" -v
```

Expected: all 3 tests PASS.

- [ ] **Step 5: Run the full test suite**

```bash
cd gateway-auth && go test ./... -v
```

Expected: all tests PASS, no compilation errors.

- [ ] **Step 6: Commit**

```bash
git add gateway-auth/login.go gateway-auth/login_test.go
git commit -m "feat: login command with OIDC PKCE flow and callback server"
```

---

## Task 7: Main Entrypoint

**Files:**
- Modify: `gateway-auth/main.go`

- [ ] **Step 1: Replace the stub main.go with the real dispatch**

Write `gateway-auth/main.go`:
```go
package main

import (
	"fmt"
	"os"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(1)
	}

	switch os.Args[1] {
	case "login":
		cfg, err := collectConfig(os.Args[2:])
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error:", err)
			os.Exit(1)
		}
		if err := runLogin(cfg); err != nil {
			fmt.Fprintln(os.Stderr, "Error:", err)
			os.Exit(1)
		}

	case "helper":
		if err := runHelper(); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}

	default:
		fmt.Fprintf(os.Stderr, "Unknown command: %s\n\n", os.Args[1])
		usage()
		os.Exit(1)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, `gateway-auth — OIDC token helper for Claude Code + LiteLLM gateway

Usage:
  gateway-auth login [--issuer URL] [--client-id ID] [--gateway-url URL] [--port N]
  gateway-auth helper

Commands:
  login    Open browser for OIDC login; configure Claude Code to use the gateway
  helper   Print a valid JWT to stdout (called automatically by Claude Code)

Flags for login:
  --issuer      OIDC issuer URL (e.g. https://auth.example.com/realms/myrealm)
  --client-id   OIDC public client ID
  --gateway-url LiteLLM gateway base URL (e.g. http://localhost:8000)
  --port        Local redirect port (default 9876)`)
}
```

- [ ] **Step 2: Build and verify help text**

```bash
cd gateway-auth && go build -o gateway-auth . && ./gateway-auth
```

Expected:
```
gateway-auth — OIDC token helper for Claude Code + LiteLLM gateway
...
exit status 1
```

- [ ] **Step 3: Run the full test suite one more time**

```bash
cd gateway-auth && go test ./... -v
```

Expected: all tests PASS.

- [ ] **Step 4: Verify unknown command exits with error**

```bash
cd gateway-auth && ./gateway-auth bogus; echo "exit: $?"
```

Expected:
```
Unknown command: bogus
...
exit: 1
```

- [ ] **Step 5: Commit**

```bash
git add gateway-auth/main.go
git commit -m "feat: main entrypoint with login/helper dispatch and usage text"
```

---

## Task 8: Cross-Platform Build

**Files:**
- Already created: `gateway-auth/Makefile` (from Task 1)

- [ ] **Step 1: Run the cross-platform build**

```bash
cd gateway-auth && make build-all
```

Expected: five binaries in `dist/`:
```
dist/gateway-auth-darwin-amd64
dist/gateway-auth-darwin-arm64
dist/gateway-auth-linux-amd64
dist/gateway-auth-linux-arm64
dist/gateway-auth-windows-amd64.exe
```

- [ ] **Step 2: Verify the current-platform binary runs**

```bash
cd gateway-auth && make build && ./gateway-auth helper
```

Expected:
```
not configured — run: gateway-auth login
exit status 1
```
(Correct — no token stored yet.)

- [ ] **Step 3: Add dist/ to .gitignore**

Check if the repo root has a `.gitignore`. If it does:
```bash
echo "gateway-auth/dist/" >> .gitignore
```
If it doesn't exist, create it with that one line.

- [ ] **Step 4: Final commit**

```bash
git add .gitignore gateway-auth/
git commit -m "feat: cross-platform build targets and final gateway-auth CLI"
```

---

## Manual Smoke Test (after all tasks)

Run these after the tasks above to verify the end-to-end flow works:

1. Start the test token server from the project root:
   ```bash
   python scripts/gen_test_token.py
   ```
   Note the issuer URL printed (e.g. `http://localhost:9999`).

2. Run login with the test issuer (the gen_test_token.py script serves JWKS but not a full OIDC discovery doc — use a real OIDC provider for a full test):
   ```bash
   ./gateway-auth/gateway-auth login \
     --issuer https://your-real-oidc-provider \
     --client-id your-client-id \
     --gateway-url http://localhost:8000
   ```

3. Verify `~/.claude/settings.json` now contains:
   ```bash
   cat ~/.claude/settings.json | python3 -m json.tool
   ```

4. Run the helper manually:
   ```bash
   GATEWAY_CLIENT_ID=your-client-id GATEWAY_TOKEN_TYPE=access_token ./gateway-auth/gateway-auth helper
   ```
   Expected: JWT printed to stdout with no newline.
