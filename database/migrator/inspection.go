package main

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"hash"
	"os"
	"regexp"
)

// Сравниваем имена и определения, а не физические адреса, OID или время прогона goose.
const definitions = `
WITH relations AS (
 SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=$1
), objects AS (
 SELECT jsonb_build_array('relation',relname,relkind,pg_get_userbyid(relowner),relrowsecurity,
         relforcerowsecurity,reloptions,CASE WHEN relkind IN ('v','m') THEN pg_get_viewdef(oid) END) AS obj FROM relations
 UNION ALL SELECT jsonb_build_array('column',relname,a.attname,format_type(a.atttypid,a.atttypmod),
         a.attnotnull,a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid),a.attcollation::regcollation::text)
 FROM relations r JOIN pg_attribute a ON r.oid=a.attrelid LEFT JOIN pg_attrdef d
 ON d.adrelid=r.oid AND d.adnum=a.attnum WHERE a.attnum>0 AND NOT a.attisdropped AND r.relkind NOT IN ('i','I')
 UNION ALL SELECT jsonb_build_array('index',pg_get_indexdef(indexrelid),indisvalid,indisready,indislive)
 FROM relations r JOIN pg_index i ON r.oid=i.indexrelid
 UNION ALL SELECT jsonb_build_array('constraint',relname,conname,pg_get_constraintdef(c.oid),convalidated)
 FROM relations r JOIN pg_constraint c ON r.oid=c.conrelid
 UNION ALL SELECT jsonb_build_array('trigger',pg_get_triggerdef(t.oid),tgenabled)
 FROM relations r JOIN pg_trigger t ON r.oid=t.tgrelid WHERE NOT tgisinternal
 UNION ALL SELECT jsonb_build_array('routine',pg_get_functiondef(p.oid))
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=$1 AND p.prokind IN ('f','p')
 UNION ALL SELECT jsonb_build_array('enum',t.typname,e.enumlabel,e.enumsortorder)
 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace JOIN pg_enum e ON e.enumtypid=t.oid WHERE n.nspname=$1
 UNION ALL SELECT jsonb_build_array('policy',tablename,policyname,permissive,roles,cmd,qual,with_check)
 FROM pg_policies WHERE schemaname=$1
)
SELECT obj::text FROM objects ORDER BY obj::text COLLATE "C"`

func collect(ctx context.Context, tx *sql.Tx, h hash.Hash, query string, args ...any) error {
	rows, err := tx.QueryContext(ctx, query, args...)
	if err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
		var value string
		if err := rows.Scan(&value); err != nil {
			return err
		}
		fmt.Fprintln(h, value)
	}
	return rows.Err()
}

func measure(ctx context.Context, tx *sql.Tx, schema string, sums map[string]hash.Hash) error {
	if _, err := tx.ExecContext(ctx, "SET LOCAL TIME ZONE 'UTC'; SET LOCAL search_path=pg_catalog; SET LOCAL row_security=off"); err != nil {
		return err
	}
	for _, h := range sums {
		fmt.Fprintln(h, schema)
	}
	if err := collect(ctx, tx, sums["objects"], definitions, schema); err != nil {
		return err
	}
	if err := collect(ctx, tx, sums["history"], "SELECT jsonb_build_array(version_id,is_applied)::text FROM "+schema+".goose_db_version ORDER BY id"); err != nil {
		return err
	}
	var tables []string
	var raw string
	err := tx.QueryRowContext(ctx, `SELECT coalesce(json_agg(format('%I.%I',n.nspname,c.relname)
        ORDER BY c.relname COLLATE "C"),'[]')::text
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=$1 AND c.relkind IN ('r','m') AND c.relname<>'goose_db_version'`, schema).Scan(&raw)
	if err != nil || json.Unmarshal([]byte(raw), &tables) != nil {
		return fmt.Errorf("не удалось получить таблицы")
	}
	for _, table := range tables {
		fmt.Fprintf(sums["data"], "%q\n", table)
		// В поток попадают только хеши. Сортируем и учитываем дубликаты даже без первичного ключа.
		query := "SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') COLLATE \"C\" FROM ONLY " + table + " t ORDER BY 1"
		if err := collect(ctx, tx, sums["data"], query); err != nil {
			return err
		}
	}
	return nil
}

func inspect(ctx context.Context, phases []string, connections map[string]*sql.DB) error {
	sums := map[string]hash.Hash{"objects": sha256.New(), "history": sha256.New(), "data": sha256.New()}
	var snapshot string
	for _, name := range phases {
		tx, err := connections[name].BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead, ReadOnly: true})
		if err != nil {
			return fmt.Errorf("нет снимка %s", name)
		}
		defer tx.Rollback()
		schema := name
		if name == "bootstrap" {
			schema = "public"
			if err := tx.QueryRowContext(ctx, "SELECT pg_export_snapshot()").Scan(&snapshot); err != nil ||
				!regexp.MustCompile("^[0-9A-Fa-f-]+$").MatchString(snapshot) {
				return fmt.Errorf("не удалось экспортировать снимок")
			}
		} else if _, err := tx.ExecContext(ctx, "SET TRANSACTION SNAPSHOT '"+snapshot+"'"); err != nil {
			return fmt.Errorf("несогласованный снимок %s", name)
		}
		if err := measure(ctx, tx, schema, sums); err != nil {
			return fmt.Errorf("неполная сверка %s", name)
		}
	}
	result := map[string]string{}
	for key, h := range sums {
		result[key] = fmt.Sprintf("%x", h.Sum(nil))
	}
	return json.NewEncoder(os.Stdout).Encode(result)
}
