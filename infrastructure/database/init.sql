\set ON_ERROR_STOP on
\getenv POSTGRES_DB POSTGRES_DB
BEGIN;
CREATE ROLE ib_clients NOLOGIN;
DO $$
DECLARE
    credentials text[] := string_to_array(btrim(pg_read_file('/run/ib/roles.env'), E'\n'), E'\n');
    role_name text;
    pw text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY[
        'ib_bootstrap','ib_identity','ib_users','ib_communities','ib_posts',
        'ib_comments','ib_voting','ib_moderation','ib_reading_history',
        'imageboard_api','ib_exporter','ib_backup'
    ] LOOP
        IF role_name IN ('ib_exporter', 'ib_backup') THEN
            pw := rtrim(pg_read_file('/run/ib/' || substr(role_name, 4)), E'\n');
        ELSE
            SELECT substr(line, length(role_name) + 2) INTO STRICT pw
            FROM unnest(credentials) line WHERE split_part(line, '=', 1) = role_name;
        END IF;
        IF pw IS NULL OR pw !~ '^[a-zA-Z0-9_-]{24,128}$' THEN
            RAISE EXCEPTION 'invalid role input';
        END IF;
        EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L IN ROLE ib_clients', role_name, pw);
    END LOOP;
END $$;
GRANT pg_monitor TO ib_exporter;
GRANT pg_read_all_data TO ib_backup;
REVOKE ALL ON DATABASE :"POSTGRES_DB" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"POSTGRES_DB" TO ib_clients;
ALTER DATABASE :"POSTGRES_DB" OWNER TO ib_bootstrap;
COMMIT;
