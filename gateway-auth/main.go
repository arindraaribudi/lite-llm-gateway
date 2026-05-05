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
	fmt.Fprintln(os.Stderr, "not yet implemented")
	os.Exit(1)
}

func usage() {
	fmt.Fprintln(os.Stderr, `gateway-auth — OIDC token helper for Claude Code + LiteLLM gateway

Usage:
  gateway-auth login [--issuer URL] [--client-id ID] [--gateway-url URL] [--port N]
  gateway-auth helper`)
}
