package main

import (
	"context"
	"database/sql"
	"fmt"

	"github.com/pressly/goose/v3"
	"github.com/pressly/goose/v3/database"
)

type migrationPlan struct {
	Applied []string `json:"applied"`
	Pending []string `json:"pending"`
}

// ListMigrations возвращает последние записи первыми. Нулевая версия служебная.
// При откате history читает и версии, которых ещё не было в прежнем образе.
func (p *migrationPlan) add(phase string, rows []*database.ListMigrationsResult, sources []*goose.Source) error {
	var previous int64 = -1
	count := 0
	for i := len(rows) - 1; i >= 0; i-- {
		row := rows[i]
		if !row.IsApplied || row.Version <= previous || (previous == -1 && row.Version != 0) {
			return fmt.Errorf("повреждена история %s", phase)
		}
		previous = row.Version
		if row.Version == 0 {
			continue
		}
		if sources != nil && (count >= len(sources) || sources[count].Version != row.Version) {
			return fmt.Errorf("история %s расходится с SQL", phase)
		}
		p.Applied = append(p.Applied, fmt.Sprintf("%s/%d", phase, row.Version))
		count++
	}
	for ; count < len(sources); count++ {
		p.Pending = append(p.Pending, fmt.Sprintf("%s/%d", phase, sources[count].Version))
	}
	return nil
}

// Status и Up могут создать таблицу версий. Для плана используем только чтение.
func readPlan(ctx context.Context, root string, phases []string, connections map[string]*sql.DB, withSources bool) (migrationPlan, error) {
	plan := migrationPlan{Applied: []string{}, Pending: []string{}}
	for _, phase := range phases {
		db := connections[phase]
		store, err := migrationStore(phase)
		if err != nil {
			return plan, fmt.Errorf("хранилище истории %s", phase)
		}
		catalog, ok := store.(database.StoreExtender)
		if !ok {
			return plan, fmt.Errorf("нет проверки таблицы %s", phase)
		}
		exists, err := catalog.TableExists(ctx, db)
		if err != nil {
			return plan, fmt.Errorf("каталог %s", phase)
		}
		var rows []*database.ListMigrationsResult
		if exists {
			rows, err = store.ListMigrations(ctx, db)
			if err != nil || len(rows) == 0 {
				return plan, fmt.Errorf("неполная история %s", phase)
			}
		}
		var sources []*goose.Source
		if withSources {
			provider, err := providerFor(db, root, phase, store)
			if err != nil {
				return plan, databaseFailure("подготовка миграций "+phase, err)
			}
			sources = provider.ListSources()
			if len(sources) == 0 {
				return plan, fmt.Errorf("нет SQL %s", phase)
			}
		}
		if err := plan.add(phase, rows, sources); err != nil {
			return plan, err
		}
	}
	if len(plan.Applied) == 0 {
		var populated bool
		err := connections["bootstrap"].QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM pg_tables
            WHERE schemaname NOT IN ('pg_catalog','information_schema') AND tablename <> 'goose_db_version')`).Scan(&populated)
		if err != nil || populated {
			return plan, fmt.Errorf("непустая база без истории")
		}
	}
	return plan, nil
}
