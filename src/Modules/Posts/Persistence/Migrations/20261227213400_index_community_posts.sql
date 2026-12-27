-- +goose Up
CREATE INDEX ix_posts_community ON posts.posts (community_id, published_at DESC, id DESC)
    WHERE NOT is_hidden AND community_id IS NOT NULL;

-- +goose Down
DROP INDEX posts.ix_posts_community;
