-- +goose Up
-- +goose StatementBegin
DO $$
DECLARE
    accounts oid;
    columns text[];
BEGIN
    IF to_regclass('identity.accounts') IS NULL THEN
        CREATE TABLE identity.accounts (
            id uuid NOT NULL,
            username varchar(32) NOT NULL,
            normalized_username varchar(32) COLLATE pg_catalog."C" NOT NULL,
            password_hash text NOT NULL,
            CONSTRAINT pk_accounts PRIMARY KEY (id)
        );

        CREATE UNIQUE INDEX ux_accounts_normalized_username ON identity.accounts (normalized_username);
    END IF;

    -- Существующая таблица DVP-11 принимается только после сверки её структуры.
    LOCK TABLE identity.accounts IN ACCESS SHARE MODE;
    accounts := 'identity.accounts'::regclass;
    IF NOT EXISTS (
        SELECT FROM pg_catalog.pg_class
        WHERE oid = accounts AND relkind = 'r' AND relpersistence = 'p' AND NOT relispartition
    ) THEN
        RAISE EXCEPTION 'identity.accounts должна быть обычной постоянной таблицей';
    END IF;

    SELECT array_agg(ARRAY[
        a.attname::text, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attnotnull::text,
        a.attidentity::text, a.attgenerated::text, a.atthasdef::text,
        coalesce(n.nspname || '.' || c.collname, '')
    ] ORDER BY a.attname COLLATE pg_catalog."C")
    INTO columns
    FROM pg_catalog.pg_attribute a
    LEFT JOIN pg_catalog.pg_collation c ON c.oid = a.attcollation
    LEFT JOIN pg_catalog.pg_namespace n ON n.oid = c.collnamespace
    WHERE a.attrelid = accounts AND a.attnum > 0 AND NOT a.attisdropped;

    IF columns IS DISTINCT FROM ARRAY[
        ARRAY['id', 'uuid', 'true', '', '', 'false', ''],
        ARRAY['normalized_username', 'character varying(32)', 'true', '', '', 'false', 'pg_catalog.C'],
        ARRAY['password_hash', 'text', 'true', '', '', 'false', 'pg_catalog.default'],
        ARRAY['username', 'character varying(32)', 'true', '', '', 'false', 'pg_catalog.default']
    ] THEN
        RAISE EXCEPTION 'Колонки identity.accounts не соответствуют схеме DVP-11';
    END IF;

    IF NOT EXISTS (
        SELECT FROM pg_catalog.pg_constraint c
        WHERE c.conrelid = accounts AND c.conname = 'pk_accounts' AND c.contype = 'p'
            AND c.convalidated AND NOT c.condeferrable
            AND pg_catalog.pg_get_constraintdef(c.oid) = 'PRIMARY KEY (id)'
    ) THEN
        RAISE EXCEPTION 'Первичный ключ identity.accounts не соответствует схеме DVP-11';
    END IF;

    IF NOT EXISTS (
        SELECT FROM pg_catalog.pg_index i
        JOIN pg_catalog.pg_class idx ON idx.oid = i.indexrelid
        JOIN pg_catalog.pg_am access_method ON access_method.oid = idx.relam
        JOIN pg_catalog.pg_attribute column_def ON column_def.attrelid = accounts
            AND column_def.attname = 'normalized_username'
        WHERE i.indrelid = accounts AND idx.relname = 'ux_accounts_normalized_username'
            AND access_method.amname = 'btree' AND i.indisunique AND i.indimmediate
            AND i.indisvalid AND i.indisready AND i.indislive
            AND i.indpred IS NULL AND i.indexprs IS NULL AND i.indnatts = 1
            AND i.indkey[0] = column_def.attnum AND i.indcollation[0] = column_def.attcollation
    ) THEN
        RAISE EXCEPTION 'Индекс ux_accounts_normalized_username не соответствует схеме DVP-11';
    END IF;
END
$$;
-- +goose StatementEnd
