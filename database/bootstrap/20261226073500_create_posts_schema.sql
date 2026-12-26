-- +goose Up
CREATE SCHEMA IF NOT EXISTS posts;

-- +goose Down
DROP SCHEMA posts;
