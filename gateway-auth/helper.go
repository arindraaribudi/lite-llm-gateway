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
// If no valid session exists, it automatically initiates a browser login
// using the env vars injected by Claude Code from ~/.claude/settings.json.
func runHelper() error {
	tokenType := os.Getenv("GATEWAY_TOKEN_TYPE")
	if tokenType == "" {
		tokenType = "access_token"
	}

	ts, err := LoadTokenStore()
	if err != nil {
		// No token store — attempt auto-login using env vars from ~/.claude/settings.json.
		if loginErr := loginFromEnv(); loginErr != nil {
			appendErrorLog(fmt.Sprintf("auto-login failed: %v", loginErr))
			return fmt.Errorf("not configured — add GATEWAY_ISSUER_URL, GATEWAY_CLIENT_ID, ANTHROPIC_BASE_URL to ~/.claude/settings.json env block")
		}
		ts, err = LoadTokenStore()
		if err != nil {
			return fmt.Errorf("login completed but token store unreadable: %v", err)
		}
		return printToken(ts, tokenType)
	}

	// Token still valid with >60s buffer — print and return.
	if time.Until(ts.ExpiresAt) > 60*time.Second {
		return printToken(ts, tokenType)
	}

	// Refresh the token.
	clientID := os.Getenv("GATEWAY_CLIENT_ID")
	newTR, err := refreshTokenGrant(ts.TokenEndpoint, clientID, ts.RefreshToken)
	if err != nil {
		appendErrorLog(fmt.Sprintf("refresh failed: %v", err))
		// Refresh token invalid — attempt auto-login to get a fresh session.
		if loginErr := loginFromEnv(); loginErr != nil {
			appendErrorLog(fmt.Sprintf("auto-login after refresh failure: %v", loginErr))
			return fmt.Errorf("session expired — re-login required")
		}
		ts, err = LoadTokenStore()
		if err != nil {
			return fmt.Errorf("session expired — re-login required")
		}
		return printToken(ts, tokenType)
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

// loginFromEnv initiates a browser-based OIDC login using configuration from
// the environment variables injected by Claude Code via ~/.claude/settings.json.
// This allows the first login to happen automatically when Claude Code starts,
// without requiring the user to run `gateway-auth login` manually.
func loginFromEnv() error {
	issuerURL := os.Getenv("GATEWAY_ISSUER_URL")
	if issuerURL == "" {
		return fmt.Errorf("GATEWAY_ISSUER_URL not set — run: gateway-auth login")
	}
	gatewayURL := os.Getenv("ANTHROPIC_BASE_URL")
	if gatewayURL == "" {
		return fmt.Errorf("ANTHROPIC_BASE_URL not set — run: gateway-auth login")
	}
	clientID := os.Getenv("GATEWAY_CLIENT_ID")
	port := 9876
	if p := os.Getenv("GATEWAY_REDIRECT_PORT"); p != "" {
		fmt.Sscanf(p, "%d", &port)
	}
	fmt.Fprintln(os.Stderr, "[gateway-auth] no valid session — starting browser login...")
	cfg := &LoginConfig{
		IssuerURL:  issuerURL,
		ClientID:   clientID,
		GatewayURL: gatewayURL,
		Port:       port,
	}
	_, err := fetchTokens(cfg)
	return err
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
