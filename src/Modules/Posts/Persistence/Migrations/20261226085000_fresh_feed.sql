-- +goose Up
-- В отличие от xmin, идентификатор создавшей транзакции сохраняется при изменении видимости.
ALTER TABLE posts.posts ADD COLUMN created_xid xid8 NOT NULL DEFAULT pg_current_xact_id();
CREATE INDEX ix_posts_fresh ON posts.posts (published_at DESC, id DESC) WHERE NOT is_hidden;

-- +goose Down
DROP INDEX posts.ix_posts_fresh;
ALTER TABLE posts.posts DROP COLUMN created_xid;
