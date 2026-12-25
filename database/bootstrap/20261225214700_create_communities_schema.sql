-- +goose Up
CREATE SCHEMA IF NOT EXISTS communities;

-- +goose Down
DROP SCHEMA communities;
