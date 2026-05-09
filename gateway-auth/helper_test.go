package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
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
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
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
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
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
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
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
	// No token store and no OIDC env vars → auto-login fails → config error.
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
	t.Setenv("GATEWAY_ISSUER_URL", "")
	t.Setenv("ANTHROPIC_BASE_URL", "")

	err := runHelper()
	if err == nil {
		t.Fatal("expected error for missing store and config")
	}
	if !strings.Contains(err.Error(), "GATEWAY_ISSUER_URL") {
		t.Errorf("expected error to mention GATEWAY_ISSUER_URL, got: %v", err)
	}
}

func TestHelperMissingClientID(t *testing.T) {
	// Without GATEWAY_CLIENT_ID (or any OIDC env vars), auto-login fails with a config error.
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "")
	t.Setenv("GATEWAY_ISSUER_URL", "")
	t.Setenv("ANTHROPIC_BASE_URL", "")

	err := runHelper()
	if err == nil {
		t.Fatal("expected error when not configured")
	}
	if !strings.Contains(err.Error(), "GATEWAY_ISSUER_URL") {
		t.Errorf("expected mention of GATEWAY_ISSUER_URL, got: %v", err)
	}
}

func TestHelperRefreshFails(t *testing.T) {
	// Refresh fails and no OIDC env vars → auto-login fails → error.
	t.Setenv("GATEWAY_AUTH_HOME", t.TempDir())
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
	t.Setenv("GATEWAY_ISSUER_URL", "")
	t.Setenv("ANTHROPIC_BASE_URL", "")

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
	if !strings.Contains(err.Error(), "re-login") {
		t.Errorf("expected 're-login' in error, got: %v", err)
	}
}

func TestLoginFromEnvMissingConfig(t *testing.T) {
	t.Setenv("GATEWAY_ISSUER_URL", "")
	t.Setenv("ANTHROPIC_BASE_URL", "")
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")

	err := loginFromEnv()
	if err == nil {
		t.Fatal("expected error when GATEWAY_ISSUER_URL unset")
	}
	if !strings.Contains(err.Error(), "GATEWAY_ISSUER_URL") {
		t.Errorf("expected error to mention GATEWAY_ISSUER_URL, got: %v", err)
	}
}

func TestHelperAutoLoginOnMissingStore(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("GATEWAY_AUTH_HOME", dir)
	t.Setenv("CLAUDE_HOME", dir)
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")
	t.Setenv("GATEWAY_TOKEN_TYPE", "access_token")
	const callbackPort = 29876
	t.Setenv("GATEWAY_REDIRECT_PORT", fmt.Sprintf("%d", callbackPort))

	// Mock token endpoint.
	tokenSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		json.NewEncoder(w).Encode(TokenResponse{
			AccessToken:  "auto-login-token",
			RefreshToken: "rt-auto",
			ExpiresIn:    3600,
		})
	}))
	defer tokenSrv.Close()

	// Mock OIDC discovery server.
	var issuerURL string
	discoverySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		json.NewEncoder(w).Encode(map[string]string{
			"authorization_endpoint": issuerURL + "/authorize",
			"token_endpoint":         tokenSrv.URL,
		})
	}))
	issuerURL = discoverySrv.URL
	defer discoverySrv.Close()

	t.Setenv("GATEWAY_ISSUER_URL", issuerURL)
	t.Setenv("ANTHROPIC_BASE_URL", "http://gateway:8000")

	// Override browserOpen: parse state from auth URL, hit callback after server binds.
	orig := browserOpen
	browserOpen = func(authURL string) error {
		u, err := url.Parse(authURL)
		if err != nil {
			return err
		}
		state := u.Query().Get("state")
		go func() {
			time.Sleep(50 * time.Millisecond)
			http.Get(fmt.Sprintf("http://localhost:%d/callback?code=test-code&state=%s", callbackPort, state))
		}()
		return nil
	}
	defer func() { browserOpen = orig }()

	var printed string
	var runErr error
	printed = captureStdout(func() {
		runErr = runHelper()
	})

	if runErr != nil {
		t.Fatalf("runHelper returned error: %v", runErr)
	}
	if printed != "auto-login-token" {
		t.Errorf("expected 'auto-login-token', got %q", printed)
	}
}

func TestHelperErrorLog(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("GATEWAY_AUTH_HOME", dir)
	t.Setenv("GATEWAY_CLIENT_ID", "crd-llm-gateway")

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
