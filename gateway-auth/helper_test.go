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
