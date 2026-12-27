-- +goose Up
CREATE TABLE users.ignored_tags (
    user_id uuid NOT NULL,
    tag_key varchar(32) COLLATE "C" NOT NULL CHECK (tag_key <> ''),
    CONSTRAINT pk_ignored_tags PRIMARY KEY (user_id, tag_key)
);
