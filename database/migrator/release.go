package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
)

func release(ctx context.Context, root, mode string) error {
	phases := []string{"bootstrap"}
	for _, module := range modules {
		phases = append(phases, module.schema)
	}
	connections := map[string]*sql.DB{}
	var target string
	for _, phase := range phases {
		dsn := os.Getenv("IMAGEBOARD_DSN_" + strings.ToUpper(phase))
		config, err := pgx.ParseConfig(dsn)
		if err != nil || dsn == "" {
			return fmt.Errorf("не задано подключение %s", phase)
		}
		endpoint := fmt.Sprintf("%s:%d/%s", config.Host, config.Port, config.Database)
		if target != "" && endpoint != target {
			return fmt.Errorf("разные базы фаз")
		}
		target = endpoint
		db := stdlib.OpenDB(*config)
		defer db.Close()
		connections[phase] = db
		var valid bool
		err = db.QueryRowContext(ctx, `
          SELECT current_user = $1 AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
          FROM pg_roles WHERE rolname = current_user`, "ib_"+phase).Scan(&valid)
		if err != nil || !valid {
			return fmt.Errorf("недоступна роль %s", phase)
		}
	}
	owner := connections["bootstrap"]
	var unsafe bool
	err := owner.QueryRowContext(ctx, `
        SELECT rolsuper OR rolcreatedb OR rolcreaterole OR has_database_privilege(oid,current_database(),'CREATE')
        OR EXISTS (SELECT FROM pg_namespace n WHERE has_schema_privilege('imageboard_api',n.oid,'CREATE')
                    AND n.nspname NOT LIKE 'pg_%')
        FROM pg_roles WHERE rolname='imageboard_api'`).Scan(&unsafe)
	if err != nil || unsafe {
		return fmt.Errorf("проверьте права роли API")
	}
	if mode == "inspect" {
		return inspect(ctx, phases, connections)
	}
	if mode == "release" {
		return withDumpGuard(ctx, os.Getenv("IMAGEBOARD_DSN_BOOTSTRAP"), func(ctx context.Context) error {
			return migrateRelease(ctx, root, phases, connections, mode)
		})
	}
	return migrateRelease(ctx, root, phases, connections, mode)
}

func migrateRelease(ctx context.Context, root string, phases []string, connections map[string]*sql.DB, mode string) error {
	owner := connections["bootstrap"]
	plan, err := readPlan(ctx, root, phases, connections, mode != "history")
	if err != nil {
		return err
	}
	switch mode {
	case "history":
		return json.NewEncoder(os.Stdout).Encode(plan.Applied)
	case "plan":
		return json.NewEncoder(os.Stdout).Encode(plan)
	case "release":
		// Только после проверки историй всех фаз разрешены GRANT и Up.
		if len(plan.Pending) > 0 && backupWindow(time.Now()) {
			return fmt.Errorf("окно выгрузки PostgreSQL, повторите после 02:05 UTC")
		}
	default:
		return fmt.Errorf("неизвестный режим выпуска")
	}
	for _, phase := range phases {
		log.Printf("Migrate Up %s", phase)
		db := connections[phase]
		if phase != "bootstrap" {
			// bootstrap владеет схемой, модуль владеет только объектами внутри неё.
			_, err = owner.ExecContext(ctx, "GRANT USAGE,CREATE ON SCHEMA "+phase+" TO ib_"+phase+
				"; GRANT USAGE ON SCHEMA "+phase+" TO imageboard_api")
			if err != nil {
				return fmt.Errorf("права на схему %s", phase)
			}
		}
		if err := apply(ctx, root, phase, db); err != nil {
			return fmt.Errorf("ошибка миграции %s: %w", phase, err)
		}
		if phase != "bootstrap" {
			tx, err := db.BeginTx(ctx, nil)
			if err != nil {
				return fmt.Errorf("транзакция %s", phase)
			}
			if err := grantApi(ctx, tx, phase); err != nil {
				tx.Rollback()
				return fmt.Errorf("права API в %s", phase)
			}
		}
	}
	return nil
}
