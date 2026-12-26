-- +goose Up
CREATE SCHEMA IF NOT EXISTS comments;

-- +goose Down
DROP SCHEMA comments;
