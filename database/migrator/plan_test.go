package main

import (
	"slices"
	"testing"

	"github.com/pressly/goose/v3"
	"github.com/pressly/goose/v3/database"
)

func versions(ids ...int64) []*database.ListMigrationsResult {
	var rows []*database.ListMigrationsResult
	for _, id := range ids {
		rows = append(rows, &database.ListMigrationsResult{Version: id, IsApplied: true})
	}
	return rows
}

func TestPlanUsesPhaseOrderAndGooseSources(t *testing.T) {
	sources := []*goose.Source{{Version: 10}, {Version: 20}}
	var plan migrationPlan
	for _, step := range []struct {
		name string
		rows []*database.ListMigrationsResult
	}{
		{"bootstrap", versions(20, 10, 0)},
		{"users", versions(10, 0)},
		{"comments", nil},
	} {
		if err := plan.add(step.name, step.rows, sources); err != nil {
			t.Fatal(err)
		}
	}
	if !slices.Equal(plan.Applied, []string{"bootstrap/10", "bootstrap/20", "users/10"}) ||
		!slices.Equal(plan.Pending, []string{"users/20", "comments/10", "comments/20"}) {
		t.Fatal(plan)
	}
}

func TestPlanRejectsUnknownOrDamagedHistory(t *testing.T) {
	sources := []*goose.Source{{Version: 10}, {Version: 20}}
	down := versions(10, 0)
	down[0].IsApplied = false
	for _, rows := range [][]*database.ListMigrationsResult{
		down, versions(-1, 0), versions(10, 10, 0), versions(20, 0),
		versions(30, 20, 10, 0), versions(10, 20, 0), versions(0, 0), versions(10),
	} {
		var plan migrationPlan
		if err := plan.add("users", rows, sources); err == nil {
			t.Fatalf("принята повреждённая история %v", rows)
		}
	}
}

func TestHistoryAllowsNewerCompatibleVersionsForRollback(t *testing.T) {
	var plan migrationPlan
	if err := plan.add("users", versions(30, 10, 0), nil); err != nil ||
		!slices.Equal(plan.Applied, []string{"users/10", "users/30"}) || len(plan.Pending) != 0 {
		t.Fatal(plan, err)
	}
}
