-- +goose Up
CREATE TABLE comments.comments (
    id uuid NOT NULL,
    post_id uuid NOT NULL,
    parent_id uuid,
    author_id uuid NOT NULL,
    text varchar(2000) NOT NULL,
    created_at timestamptz NOT NULL,
    CONSTRAINT pk_comments PRIMARY KEY (id),
    CONSTRAINT uq_comments_post_id UNIQUE (post_id, id),
    CONSTRAINT fk_comments_parent FOREIGN KEY (post_id, parent_id)
        REFERENCES comments.comments (post_id, id),
    CONSTRAINT ck_comments_parent CHECK (parent_id <> id),
    CONSTRAINT ck_comments_text CHECK (btrim(text) <> '')
);

CREATE INDEX ix_comments_post_created ON comments.comments (post_id, created_at, id);

-- +goose Down
DROP TABLE comments.comments;
