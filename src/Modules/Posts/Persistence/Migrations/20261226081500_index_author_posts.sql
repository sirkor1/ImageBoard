-- +goose Up
CREATE INDEX ix_posts_author ON posts.posts (author_id, published_at DESC, id DESC)
    WHERE NOT is_hidden;
DROP INDEX posts.ix_posts_personal;

-- +goose Down
CREATE INDEX ix_posts_personal ON posts.posts (author_id, published_at DESC, id DESC)
    WHERE community_id IS NULL AND NOT is_hidden;
DROP INDEX posts.ix_posts_author;
