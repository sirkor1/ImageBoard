package main

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
)

// Отдельная сессия на весь выпуск. Блокировки goose защищают только одну группу.
const dumpLockID int64 = 4_962_560_060

// Только отказ до первого изменения может вернуть сигнал безопасного переноса.
var errBackupDeferred = errors.New("занята блокировка выгрузки PostgreSQL или наступило окно копирования")

func backupWindow(at time.Time) bool {
	utc := at.UTC()
	minutes := utc.Hour()*60 + utc.Minute()
	return minutes >= 115 && minutes < 125
}

func withDumpGuard(parent context.Context, dsn string, wait bool, migrate func(context.Context) error) error {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return fmt.Errorf("недоступна сессия защиты миграций")
	}
	defer conn.Close(context.Background())
	locked := wait
	if wait {
		// Локальные параллельные запуски завершаются по очереди в пределах общего таймаута.
		_, err = conn.Exec(ctx, "SELECT pg_advisory_lock($1)", dumpLockID)
	} else {
		err = conn.QueryRow(ctx, "SELECT pg_try_advisory_lock($1)", dumpLockID).Scan(&locked)
	}
	if err != nil {
		return fmt.Errorf("не удалось проверить блокировку выгрузки")
	}
	if !locked {
		return errBackupDeferred
	}
	// При обрыве psql отдельный pg_dump мог ещё не закончить работу.
	var active bool
	err = conn.QueryRow(ctx, "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE usename='ib_backup')").Scan(&active)
	if err != nil {
		return fmt.Errorf("не удалось проверить активную выгрузку")
	}
	if active {
		return errBackupDeferred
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
