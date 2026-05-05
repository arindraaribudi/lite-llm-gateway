package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestWriteClaudeSettings(t *testing.T) {
	dir := t.TempDir()
	settingsDir := filepath.Join(dir, ".claude")

	if err := writeClaudeSettings(settingsDir, "https://gw.example.com"); err != nil {
		t.Fatalf("writeClaudeSettings: %v", err)
	}

	path := filepath.Join(settingsDir, "settings.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read settings: %v", err)
	}

	var s map[string]any
	if err := json.Unmarshal(data, &s); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	env, ok := s["env"].(map[string]any)
	if !ok {
		t.Fatal("missing or wrong-type env key")
	}
	if env["ANTHROPIC_BASE_URL"] != "https://gw.example.com" {
		t.Errorf("ANTHROPIC_BASE_URL: got %v", env["ANTHROPIC_BASE_URL"])
	}
	if env["ANTHROPIC_AUTH_TOKEN"] != "PLACEHOLDER_REPLACED_BY_GATEWAY_AUTH" {
		t.Errorf("ANTHROPIC_AUTH_TOKEN: got %v", env["ANTHROPIC_AUTH_TOKEN"])
	}
}

func TestWriteClaudeSettingsMergesExisting(t *testing.T) {
	dir := t.TempDir()
	settingsDir := filepath.Join(dir, ".claude")
	if err := os.MkdirAll(settingsDir, 0700); err != nil {
		t.Fatal(err)
	}

	// Write existing settings with some content
	existing := map[string]any{
		"theme": "dark",
		"env": map[string]any{
			"SOME_OTHER_VAR": "existing-value",
		},
	}
	existingData, _ := json.Marshal(existing)
	os.WriteFile(filepath.Join(settingsDir, "settings.json"), existingData, 0644)

	if err := writeClaudeSettings(settingsDir, "https://gw.example.com"); err != nil {
		t.Fatal(err)
	}

	data, _ := os.ReadFile(filepath.Join(settingsDir, "settings.json"))
	var s map[string]any
	json.Unmarshal(data, &s)

	// Existing non-env key preserved
	if s["theme"] != "dark" {
		t.Errorf("theme lost: got %v", s["theme"])
	}

	env := s["env"].(map[string]any)
	// Existing env var preserved
	if env["SOME_OTHER_VAR"] != "existing-value" {
		t.Errorf("SOME_OTHER_VAR lost: got %v", env["SOME_OTHER_VAR"])
	}
	// New vars written
	if env["ANTHROPIC_BASE_URL"] != "https://gw.example.com" {
		t.Errorf("ANTHROPIC_BASE_URL: got %v", env["ANTHROPIC_BASE_URL"])
	}
}

func TestWriteClaudeSettingsCreatesDir(t *testing.T) {
	dir := t.TempDir()
	settingsDir := filepath.Join(dir, "nested", "dirs", ".claude")

	if err := writeClaudeSettings(settingsDir, "https://gw.example.com"); err != nil {
		t.Fatalf("should create nested dirs: %v", err)
	}

	if _, err := os.Stat(filepath.Join(settingsDir, "settings.json")); err != nil {
		t.Fatal("settings.json should exist")
	}
}

func TestDefaultClaudeSettingsDir(t *testing.T) {
	dir, err := defaultClaudeSettingsDir()
	if err != nil {
		t.Fatal(err)
	}
	if dir == "" {
		t.Error("dir should not be empty")
	}
	// Should end in .claude
	if filepath.Base(dir) != ".claude" {
		t.Errorf("expected dir to end in .claude, got %q", dir)
	}
}
