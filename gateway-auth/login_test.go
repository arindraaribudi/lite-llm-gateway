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
		tr, err := startCallbackServer(ctx, port, state, "verifier-xyz", tokenSrv.URL, "crd-llm-gateway")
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
