SELECT pg_database_size(current_database()) AS database_bytes,
       (SELECT sum(pg_indexes_size(relid)) FROM pg_stat_user_tables) AS index_bytes,
       (SELECT sum(size) FROM pg_ls_waldir()) AS wal_bytes,
       temp_bytes AS cumulative_temp_bytes
FROM pg_stat_database WHERE datname = current_database();
