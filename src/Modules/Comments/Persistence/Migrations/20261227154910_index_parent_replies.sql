-- +goose Up
CREATE INDEX ix_comments_post_parent_created ON comments.comments (post_id, parent_id, created_at, id);

-- +goose Down
DROP INDEX comments.ix_comments_post_parent_created;
