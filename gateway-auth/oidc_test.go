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

	tr, err := exchangeCode(srv.URL, "crd-llm-gateway", "auth-code-123", "http://localhost:9876/callback", "my-verifier")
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

	tr, err := refreshTokenGrant(srv.URL, "crd-llm-gateway", "rt-old")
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
