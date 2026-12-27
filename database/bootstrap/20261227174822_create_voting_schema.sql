-- +goose Up
CREATE SCHEMA IF NOT EXISTS voting;

-- +goose Down
DROP SCHEMA voting;
