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
