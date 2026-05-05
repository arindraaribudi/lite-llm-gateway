package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestLoadClaudeSettingsMissing(t *testing.T) {
	t.Setenv("CLAUDE_HOME", t.TempDir())
	s, err := LoadClaudeSettings()
	if err != nil {
		t.Fatalf("expected empty settings for missing file, got error: %v", err)
	}
	if len(s) != 0 {
		t.Errorf("expected empty map, got %v", s)
	}
}

func TestLoadClaudeSettingsExisting(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("CLAUDE_HOME", dir)

	existing := map[string]interface{}{
		"someOtherKey": "someValue",
		"env": map[string]interface{}{
			"MY_VAR": "hello",
		},
	}
	data, _ := json.Marshal(existing)
	os.WriteFile(filepath.Join(dir, "settings.json"), data, 0600)

	s, err := LoadClaudeSettings()
	if err != nil {
		t.Fatal(err)
	}
	if s["someOtherKey"] != "someValue" {
		t.Errorf("expected someOtherKey=someValue, got %v", s["someOtherKey"])
	}
}

func TestMergeGatewayConfigPreservesExistingKeys(t *testing.T) {
	settings := ClaudeSettings{
		"someOtherKey": "preserved",
		"env": map[string]interface{}{
			"MY_EXISTING_VAR": "keep-me",
		},
	}

	result := MergeGatewayConfig(settings,
		"/usr/local/bin/gateway-auth",
		"http://gateway:8000",
		3600000,
		"https://auth.example.com",
		"my-client",
		9876,
	)

	// Existing top-level key preserved
	if result["someOtherKey"] != "preserved" {
		t.Errorf("someOtherKey was overwritten")
	}

	// apiKeyHelper set
	if result["apiKeyHelper"] != "/usr/local/bin/gateway-auth helper" {
		t.Errorf("apiKeyHelper: got %v", result["apiKeyHelper"])
	}

	// Existing env var preserved
	env := result["env"].(map[string]interface{})
	if env["MY_EXISTING_VAR"] != "keep-me" {
		t.Errorf("MY_EXISTING_VAR was overwritten")
	}

	// Gateway env vars set
	if env["ANTHROPIC_BASE_URL"] != "http://gateway:8000" {
		t.Errorf("ANTHROPIC_BASE_URL: got %v", env["ANTHROPIC_BASE_URL"])
	}
	if env["GATEWAY_CLIENT_ID"] != "my-client" {
		t.Errorf("GATEWAY_CLIENT_ID: got %v", env["GATEWAY_CLIENT_ID"])
	}
	if env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"] != "3600000" {
		t.Errorf("TTL: got %v", env["CLAUDE_CODE_API_KEY_HELPER_TTL_MS"])
	}
	if env["GATEWAY_REDIRECT_PORT"] != "9876" {
		t.Errorf("GATEWAY_REDIRECT_PORT: got %v", env["GATEWAY_REDIRECT_PORT"])
	}
	if env["GATEWAY_TOKEN_TYPE"] != "access_token" {
		t.Errorf("GATEWAY_TOKEN_TYPE: got %v", env["GATEWAY_TOKEN_TYPE"])
	}
}

func TestSaveClaudeSettingsAtomic(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("CLAUDE_HOME", dir)

	s := ClaudeSettings{"key": "value"}
	if err := SaveClaudeSettings(s); err != nil {
		t.Fatal(err)
	}

	// No .tmp file left behind
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if filepath.Ext(e.Name()) == ".tmp" {
			t.Errorf("temp file left behind: %s", e.Name())
		}
	}

	// File is valid JSON
	data, _ := os.ReadFile(filepath.Join(dir, "settings.json"))
	var out map[string]interface{}
	if err := json.Unmarshal(data, &out); err != nil {
		t.Errorf("saved file is not valid JSON: %v", err)
	}
}
