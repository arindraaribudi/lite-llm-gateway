package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// defaultClaudeSettingsDir returns ~/.claude (the directory that holds settings.json).
func defaultClaudeSettingsDir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("cannot find home dir: %w", err)
	}
	return filepath.Join(home, ".claude"), nil
}

// writeClaudeSettings writes (or merges into) settingsDir/settings.json so that
// Claude Code uses the gateway as its backend.
//
// It preserves any existing keys in the file, only patching:
//
//	env.ANTHROPIC_BASE_URL  → gatewayURL
//	env.ANTHROPIC_AUTH_TOKEN → "PLACEHOLDER_REPLACED_BY_GATEWAY_AUTH"
func writeClaudeSettings(settingsDir, gatewayURL string) error {
	if err := os.MkdirAll(settingsDir, 0700); err != nil {
		return fmt.Errorf("cannot create settings dir: %w", err)
	}

	path := filepath.Join(settingsDir, "settings.json")

	// Read existing settings if present
	settings := map[string]any{}
	if data, err := os.ReadFile(path); err == nil {
		_ = json.Unmarshal(data, &settings)
	}

	// Merge env block
	env, ok := settings["env"].(map[string]any)
	if !ok {
		env = map[string]any{}
	}
	env["ANTHROPIC_BASE_URL"] = gatewayURL
	env["ANTHROPIC_AUTH_TOKEN"] = "PLACEHOLDER_REPLACED_BY_GATEWAY_AUTH"
	settings["env"] = env

	data, err := json.MarshalIndent(settings, "", "  ")
	if err != nil {
		return fmt.Errorf("cannot marshal settings: %w", err)
	}
	if err := os.WriteFile(path, data, 0600); err != nil {
		return fmt.Errorf("cannot write settings: %w", err)
	}
	return nil
}
