-- +goose Up
CREATE TABLE posts.post_tags (
    post_id uuid NOT NULL,
    tag_key varchar(32) COLLATE "C" NOT NULL CHECK (tag_key <> ''),
    tag_order integer NOT NULL CHECK (tag_order BETWEEN 0 AND 4),
    CONSTRAINT pk_post_tags PRIMARY KEY (post_id, tag_key),
    CONSTRAINT fk_post_tags_post FOREIGN KEY (post_id) REFERENCES posts.posts (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX ux_post_tags_position ON posts.post_tags (post_id, tag_order);
CREATE INDEX ix_post_tags_key ON posts.post_tags (tag_key, post_id);
