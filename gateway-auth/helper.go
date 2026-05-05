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
