package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
)

// Режим history читает только каталоги и истории. Goose не должен создавать таблицу при проверке.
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
	if mode == "history" {
		applied := []string{}
		for _, name := range phases {
			schema := name
			if name == "bootstrap" {
				schema = "public"
			}
			var exists bool
			db := connections[name]
			if err := db.QueryRowContext(ctx, `
                SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
                    WHERE n.nspname=$1 AND c.relname='goose_db_version')`, schema).Scan(&exists); err != nil {
				return fmt.Errorf("каталог %s", name)
			}
			if !exists {
				continue
			}
			// Имя схемы только из статического списка модулей.
			rows, err := db.QueryContext(ctx, "SELECT version_id,is_applied FROM "+schema+".goose_db_version WHERE version_id > 0 ORDER BY version_id")
			if err != nil {
				return fmt.Errorf("история %s", name)
			}
			for rows.Next() {
				var version int64
				var up bool
				if err := rows.Scan(&version, &up); err != nil || !up {
					rows.Close()
					return fmt.Errorf("неизвестное состояние %s", name)
				}
				applied = append(applied, fmt.Sprintf("%s/%d", name, version))
			}
			rows.Close()
			if rows.Err() != nil {
				return fmt.Errorf("неполная история %s", name)
			}
		}
		if len(applied) == 0 {
			var populated bool
			err = owner.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM pg_tables
                WHERE schemaname NOT IN ('pg_catalog','information_schema') AND tablename <> 'goose_db_version')`).Scan(&populated)
			if err != nil || populated {
				return fmt.Errorf("непустая база без истории")
			}
		}
		return json.NewEncoder(os.Stdout).Encode(applied)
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
