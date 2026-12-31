package main

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
)

// Отдельная сессия на весь выпуск. Блокировки goose защищают только одну группу.
const dumpLockID int64 = 4_962_560_060

func backupWindow(at time.Time) bool {
	utc := at.UTC()
	minutes := utc.Hour()*60 + utc.Minute()
	return minutes >= 115 && minutes < 125
}

func withDumpGuard(parent context.Context, dsn string, migrate func(context.Context) error) error {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return fmt.Errorf("недоступна сессия защиты миграций")
	}
	defer conn.Close(context.Background())
	var locked bool
	err = conn.QueryRow(ctx, "SELECT pg_try_advisory_lock($1)", dumpLockID).Scan(&locked)
	if err != nil || !locked {
		return fmt.Errorf("занята блокировка выгрузки PostgreSQL")
	}

	done := make(chan struct{})
	stop := make(chan struct{})
	go func() {
		defer close(done)
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-stop:
				return
			case <-ctx.Done():
				return
			case <-ticker.C:
				if !healthy(ctx, conn) {
					cancel()
					return
				}
			}
		}
	}()
	err = migrate(ctx)
	close(stop)
	<-done
	if ctx.Err() != nil || !healthy(ctx, conn) {
		return fmt.Errorf("прервана защита миграций, проверьте историю")
	}
	return err
}

func healthy(ctx context.Context, conn *pgx.Conn) bool {
	check, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	return conn.Ping(check) == nil
}
