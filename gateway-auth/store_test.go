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
