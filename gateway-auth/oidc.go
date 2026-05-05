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
