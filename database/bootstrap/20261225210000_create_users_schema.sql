-- +goose Up
CREATE SCHEMA IF NOT EXISTS users;

-- +goose Down
DROP SCHEMA users;
