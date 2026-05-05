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
