-- +goose Up
CREATE TABLE voting.pending_views (
    user_id uuid NOT NULL,
    post_id uuid NOT NULL,
    viewed_at timestamptz NOT NULL,
    CONSTRAINT pk_pending_views PRIMARY KEY (user_id, post_id)
);

-- +goose Down
DROP TABLE voting.pending_views;
