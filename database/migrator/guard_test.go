package main

import (
	"testing"
	"time"
)

func TestBackupWindow(t *testing.T) {
	for _, tt := range []struct {
		at   string
		want bool
	}{
		{"01:54:59Z", false},
		{"01:55:00Z", true},
		{"04:59:59+03:00", true},
		{"02:00:00Z", true},
		{"02:04:59Z", true},
		{"02:05:00Z", false},
	} {
		at, err := time.Parse(time.RFC3339, "2026-12-31T"+tt.at)
		if err != nil || backupWindow(at) != tt.want {
			t.Errorf("backup window at %s", tt.at)
		}
	}
}
