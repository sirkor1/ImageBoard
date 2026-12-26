-- +goose Up
ALTER TABLE posts.posts ALTER COLUMN community_id DROP NOT NULL;
CREATE INDEX ix_posts_personal ON posts.posts (author_id, published_at DESC, id DESC)
    WHERE community_id IS NULL AND NOT is_hidden;

-- +goose Down
ALTER TABLE posts.posts ALTER COLUMN community_id SET NOT NULL;
DROP INDEX posts.ix_posts_personal;
