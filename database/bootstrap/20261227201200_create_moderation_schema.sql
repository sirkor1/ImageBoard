-- +goose Up
CREATE SCHEMA IF NOT EXISTS moderation;

-- +goose Down
DROP SCHEMA moderation;
