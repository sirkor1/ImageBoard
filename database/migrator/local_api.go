package main

import (
	"context"
	"database/sql"
	"fmt"
)

func provisionLocalApi(ctx context.Context, db *sql.DB, password string) error {
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	if _, err := tx.ExecContext(ctx, "SELECT pg_catalog.pg_advisory_xact_lock($1)", migrationLockID); err != nil {
		return err
	}
	var statement string
	err = tx.QueryRowContext(ctx, `
		SELECT pg_catalog.format(
		    CASE WHEN EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'imageboard_api')
		         THEN 'ALTER ROLE imageboard_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L'
		         ELSE 'CREATE ROLE imageboard_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L'
		    END, $1::text)`, password).Scan(&statement)
	if err != nil {
		return fmt.Errorf("не удалось подготовить локальную роль API")
	}
	if _, err := tx.ExecContext(ctx, statement); err != nil {
		return fmt.Errorf("не удалось настроить локальную роль API")
	}
	if _, err := tx.ExecContext(ctx, `
		GRANT USAGE ON SCHEMA identity TO imageboard_api;
		GRANT SELECT, INSERT ON identity.accounts TO imageboard_api;
		GRANT SELECT, INSERT, DELETE ON identity.sessions TO imageboard_api;`); err != nil {
		return fmt.Errorf("не удалось выдать права локальному API: %w", err)
	}
	return tx.Commit()
}
