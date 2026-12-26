-- +goose Up
CREATE TABLE posts.posts (
    id uuid NOT NULL,
    author_id uuid NOT NULL,
    community_id uuid NOT NULL,
    text varchar(10000) NOT NULL,
    published_at timestamptz NOT NULL,
    is_hidden boolean NOT NULL,
    CONSTRAINT pk_posts PRIMARY KEY (id),
    CONSTRAINT ck_posts_text CHECK (btrim(text) <> '')
);

-- +goose Down
DROP TABLE posts.posts;
