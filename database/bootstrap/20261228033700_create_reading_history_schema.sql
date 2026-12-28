-- +goose Up
CREATE SCHEMA IF NOT EXISTS reading_history;

-- +goose Down
DROP SCHEMA reading_history;
