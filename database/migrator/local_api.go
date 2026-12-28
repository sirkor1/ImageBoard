package main

import (
	"context"
	"database/sql"
	"fmt"
)

func provisionLocalApi(ctx context.Context, db *sql.DB, password, phase string) error {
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
	return grantApi(ctx, tx, phase)
}

func grantApi(ctx context.Context, tx *sql.Tx, phase string) error {
	if phase == "all" || phase == "identity" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA identity TO imageboard_api;
			GRANT SELECT, INSERT ON identity.accounts TO imageboard_api;
			GRANT SELECT, INSERT, DELETE ON identity.sessions TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в identity: %w", err)
		}
	}
	if phase == "all" || phase == "users" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA users TO imageboard_api;
			GRANT SELECT, INSERT, DELETE ON users.ignored_tags TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE ON users.profiles TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в users: %w", err)
		}
	}
	if phase == "all" || phase == "communities" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA communities TO imageboard_api;
			GRANT SELECT, INSERT ON communities.communities, communities.memberships TO imageboard_api;
			GRANT SELECT, DELETE ON communities.removable_memberships TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в communities: %w", err)
		}
	}
	if phase == "all" || phase == "posts" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA posts TO imageboard_api;
			GRANT SELECT, INSERT ON posts.post_tags TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (is_hidden) ON posts.posts TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в posts: %w", err)
		}
	}
	if phase == "all" || phase == "comments" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA comments TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (viewed_at), DELETE ON comments.pending_views TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (text, status) ON comments.comments TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в comments: %w", err)
		}
	}
	if phase == "all" || phase == "voting" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA voting TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (viewed_at), DELETE ON voting.pending_views TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (score) ON voting.scores TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (value), DELETE ON voting.votes TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в voting: %w", err)
		}
	}
	if phase == "all" || phase == "reading_history" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA reading_history TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (viewed_at) ON reading_history.marks TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в reading_history: %w", err)
		}
	}
	if phase == "all" || phase == "moderation" {
		if _, err := tx.ExecContext(ctx, `
			GRANT USAGE ON SCHEMA moderation TO imageboard_api;
			GRANT SELECT, INSERT, UPDATE (status) ON moderation.reports TO imageboard_api;
			GRANT SELECT, INSERT ON moderation.decisions TO imageboard_api;`); err != nil {
			return fmt.Errorf("не удалось выдать права локальному API в moderation: %w", err)
		}
	}
	return tx.Commit()
}
