package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// ClaudeSettings is the parsed ~/.claude/settings.json as a generic map
// so unknown keys are preserved on read/write.
type ClaudeSettings map[string]interface{}

// claudeSettingsPath returns ~/.claude/settings.json.
// Set CLAUDE_HOME env var to override ~/.claude (used in tests).
func claudeSettingsPath() (string, error) {
	if override := os.Getenv("CLAUDE_HOME"); override != "" {
		return filepath.Join(override, "settings.json"), nil
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("cannot find home dir: %w", err)
	}
	return filepath.Join(home, ".claude", "settings.json"), nil
}

// LoadClaudeSettings reads ~/.claude/settings.json.
// Returns an empty map if the file does not exist.
func LoadClaudeSettings() (ClaudeSettings, error) {
	path, err := claudeSettingsPath()
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return ClaudeSettings{}, nil
	}
	if err != nil {
		return nil, fmt.Errorf("cannot read Claude settings: %w", err)
	}
	var s ClaudeSettings
	if err := json.Unmarshal(data, &s); err != nil {
		return nil, fmt.Errorf("invalid settings.json: %w", err)
	}
	return s, nil
}

// MergeGatewayConfig merges gateway configuration into the settings map.
// It preserves all existing keys it did not set.
func MergeGatewayConfig(settings ClaudeSettings, helperPath, gatewayURL string, ttlMS int64, issuerURL, clientID string, port int) ClaudeSettings {
	settings["apiKeyHelper"] = helperPath + " helper"

	env, _ := settings["env"].(map[string]interface{})
	if env == nil {
		env = make(map[string]interface{})
	}
	env["ANTHROPIC_BASE_URL"] = gatewayURL
	env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"] = fmt.Sprintf("%d", ttlMS)
	env["GATEWAY_ISSUER_URL"] = issuerURL
	env["GATEWAY_CLIENT_ID"] = clientID
	env["GATEWAY_REDIRECT_PORT"] = fmt.Sprintf("%d", port)
	env["GATEWAY_TOKEN_TYPE"] = "access_token"
	settings["env"] = env

	return settings
}

// SaveClaudeSettings atomically writes settings to ~/.claude/settings.json.
func SaveClaudeSettings(settings ClaudeSettings) error {
	path, err := claudeSettingsPath()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return fmt.Errorf("cannot create .claude dir: %w", err)
	}
	data, err := json.MarshalIndent(settings, "", "  ")
	if err != nil {
		return fmt.Errorf("cannot marshal settings: %w", err)
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0600); err != nil {
		return fmt.Errorf("cannot write settings: %w", err)
	}
	return os.Rename(tmp, path)
}
