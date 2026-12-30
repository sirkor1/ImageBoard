package main

import (
	"context"
	"database/sql"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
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
	phase := flag.String("phase", "all", "порядок запуска: all, bootstrap, identity, users, communities, posts, comments, voting, moderation, reading_history, release, history или inspect")
	flag.Parse()

	signals, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	ctx, cancel := context.WithTimeout(signals, 5*time.Minute)
	defer cancel()
	if *phase == "history" || *phase == "inspect" || *phase == "release" {
		if err := release(ctx, *root, *phase); err != nil {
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
		return fmt.Errorf("неизвестный этап миграции")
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
		if err := provisionLocalApi(ctx, db, password, phase); err != nil {
			return databaseFailure("настройка локальной роли API", err)
		}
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

var sqlState = regexp.MustCompile(`^[0-9A-Z]{5}$`)

// Драйвер и goose могут включить в ошибку DSN, SQL, значения полей и пути.
// Версия указывает на файл миграции, позиция — на символ внутри оператора.
func databaseFailure(stage string, err error) error {
	var dbError *pgconn.PgError
	if errors.As(err, &dbError) && sqlState.MatchString(dbError.Code) {
		stage += fmt.Sprintf(" (SQLSTATE %s)", dbError.Code)
		if dbError.Position > 0 {
			stage += fmt.Sprintf(" position=%d", dbError.Position)
		}
	}
	var migration *goose.PartialError
	if errors.As(err, &migration) && migration.Failed != nil && migration.Failed.Source != nil {
		stage += fmt.Sprintf(" version=%d", migration.Failed.Source.Version)
	}
	return errors.New(stage)
}

func migrate(ctx context.Context, db *sql.DB, migrations fs.FS, table string) error {
	store, err := database.NewStore(database.DialectPostgres, table)
	if err != nil {
		return databaseFailure("подготовка истории "+table, err)
	}
	locker, err := lock.NewPostgresSessionLocker(lock.WithLockID(migrationLockID))
	if err != nil {
		return databaseFailure("подготовка блокировки "+table, err)
	}
	provider, err := goose.NewProvider("", db, migrations, goose.WithStore(store), goose.WithSessionLocker(locker))
	if err != nil {
		return databaseFailure("подготовка миграций "+table, err)
	}
	results, err := provider.Up(ctx)
	if err != nil {
		return databaseFailure("применение миграций "+table, err)
	}
	log.Printf("%s: новых миграций %d", table, len(results))
	return nil
}

func knownSchema(name string) string {
	for _, module := range modules {
		if name == module.schema {
			return name
		}
	}
	return "external"
}

func checkForeignKeys(ctx context.Context, db *sql.DB) error {
	var source, target string
	err := db.QueryRowContext(ctx, `
		SELECT source_schema.nspname, target_schema.nspname
		FROM pg_catalog.pg_constraint fk
		JOIN pg_catalog.pg_class source_table ON source_table.oid = fk.conrelid
		JOIN pg_catalog.pg_namespace source_schema ON source_schema.oid = source_table.relnamespace
		JOIN pg_catalog.pg_class target_table ON target_table.oid = fk.confrelid
		JOIN pg_catalog.pg_namespace target_schema ON target_schema.oid = target_table.relnamespace
		WHERE fk.contype = 'f' AND source_schema.oid <> target_schema.oid
		  AND (source_schema.nspname IN ('identity', 'users', 'communities', 'posts', 'comments', 'voting', 'moderation', 'reading_history')
		    OR target_schema.nspname IN ('identity', 'users', 'communities', 'posts', 'comments', 'voting', 'moderation', 'reading_history'))
		ORDER BY source_schema.nspname, target_schema.nspname, fk.conname
		LIMIT 1`).Scan(&source, &target)
	if err == sql.ErrNoRows {
		return nil
	}
	if err != nil {
		return databaseFailure("проверка внешних ключей", err)
	}
	return fmt.Errorf("межмодульный внешний ключ: %s → %s", knownSchema(source), knownSchema(target))
}
