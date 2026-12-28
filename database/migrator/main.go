package main

import (
	"context"
	"database/sql"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
	"github.com/pressly/goose/v3"
	"github.com/pressly/goose/v3/database"
	"github.com/pressly/goose/v3/lock"
)

// Одна блокировка на базу для goose и подготовки локальной роли API.
const migrationLockID int64 = 4_962_560_059

var modules = []struct{ name, schema string }{
	{"Identity", "identity"},
	{"Users", "users"},
	{"Communities", "communities"},
	{"Posts", "posts"},
	{"Comments", "comments"},
	{"Voting", "voting"},
	{"Moderation", "moderation"},
	{"ReadingHistory", "reading_history"},
}

func main() {
	root := flag.String("root", "../..", "корень репозитория или каталога поставки с SQL")
	phase := flag.String("phase", "all", "порядок запуска: all, bootstrap, identity, users, communities, posts, comments, voting, moderation, reading_history, release или history")
	flag.Parse()

	signals, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	ctx, cancel := context.WithTimeout(signals, 5*time.Minute)
	defer cancel()
	if *phase == "history" || *phase == "release" {
		if err := release(ctx, *root, *phase == "history"); err != nil {
			log.Fatal(err)
		}
		return
	}
	if err := run(ctx, *root, *phase); err != nil {
		log.Fatal(err)
	}
}

func run(ctx context.Context, root, phase string) error {
	if phase != "all" && phase != "bootstrap" && phase != "identity" && phase != "users" && phase != "communities" && phase != "posts" && phase != "comments" && phase != "voting" && phase != "moderation" && phase != "reading_history" {
		return fmt.Errorf("неизвестный этап миграции: %s", phase)
	}
	config, err := pgx.ParseConfig(os.Getenv("IMAGEBOARD_MIGRATOR_DSN"))
	if err != nil {
		return fmt.Errorf("некорректная конфигурация подключения к PostgreSQL")
	}
	db := stdlib.OpenDB(*config)
	defer db.Close()
	if err := apply(ctx, root, phase, db); err != nil {
		return err
	}
	if password := os.Getenv("IMAGEBOARD_LOCAL_API_PASSWORD"); password != "" && phase != "bootstrap" {
		return provisionLocalApi(ctx, db, password, phase)
	}
	return nil
}

func apply(ctx context.Context, root, phase string, db *sql.DB) error {
	if phase == "all" || phase == "bootstrap" {
		if err := migrate(ctx, db, os.DirFS(filepath.Join(root, "database/bootstrap")), "public.goose_db_version"); err != nil {
			return err
		}
	}
	if phase == "bootstrap" {
		return nil
	}
	if err := checkForeignKeys(ctx, db); err != nil {
		return err
	}
	for _, module := range modules {
		if phase != "all" && phase != module.schema {
			continue
		}
		directory := filepath.Join(root, "src", "Modules", module.name, "Persistence", "Migrations")
		if err := migrate(ctx, db, os.DirFS(directory), module.schema+".goose_db_version"); err != nil {
			return err
		}
	}
	if err := checkForeignKeys(ctx, db); err != nil {
		return err
	}

	return nil
}

func migrate(ctx context.Context, db *sql.DB, migrations fs.FS, table string) error {
	store, err := database.NewStore(database.DialectPostgres, table)
	if err != nil {
		return err
	}
	locker, err := lock.NewPostgresSessionLocker(lock.WithLockID(migrationLockID))
	if err != nil {
		return err
	}
	provider, err := goose.NewProvider("", db, migrations, goose.WithStore(store), goose.WithSessionLocker(locker))
	if err != nil {
		return fmt.Errorf("подготовка миграций %s: %w", table, err)
	}
	results, err := provider.Up(ctx)
	if err != nil {
		return fmt.Errorf("применение миграций %s: %w", table, err)
	}
	log.Printf("%s: новых миграций %d", table, len(results))
	return nil
}

func checkForeignKeys(ctx context.Context, db *sql.DB) error {
	var constraint, source, target string
	err := db.QueryRowContext(ctx, `
		SELECT fk.conname, source_schema.nspname, target_schema.nspname
		FROM pg_catalog.pg_constraint fk
		JOIN pg_catalog.pg_class source_table ON source_table.oid = fk.conrelid
		JOIN pg_catalog.pg_namespace source_schema ON source_schema.oid = source_table.relnamespace
		JOIN pg_catalog.pg_class target_table ON target_table.oid = fk.confrelid
		JOIN pg_catalog.pg_namespace target_schema ON target_schema.oid = target_table.relnamespace
		WHERE fk.contype = 'f' AND source_schema.oid <> target_schema.oid
		  AND (source_schema.nspname IN ('identity', 'users', 'communities', 'posts', 'comments', 'voting', 'moderation', 'reading_history')
		    OR target_schema.nspname IN ('identity', 'users', 'communities', 'posts', 'comments', 'voting', 'moderation', 'reading_history'))
		ORDER BY source_schema.nspname, target_schema.nspname, fk.conname
		LIMIT 1`).Scan(&constraint, &source, &target)
	if err == sql.ErrNoRows {
		return nil
	}
	if err != nil {
		return fmt.Errorf("проверка внешних ключей: %w", err)
	}
	return fmt.Errorf("межмодульный внешний ключ %s: %s → %s", constraint, source, target)
}
