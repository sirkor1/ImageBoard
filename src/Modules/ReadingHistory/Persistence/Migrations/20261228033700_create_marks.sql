-- +goose Up
CREATE TABLE reading_history.marks (
    user_id uuid NOT NULL,
    post_id uuid NOT NULL,
    viewed_at timestamptz,
    CONSTRAINT pk_marks PRIMARY KEY (user_id, post_id)
);
CREATE INDEX ix_marks_recent ON reading_history.marks (user_id, viewed_at DESC, post_id DESC)
    WHERE viewed_at IS NOT NULL;

-- +goose Down
DROP TABLE reading_history.marks;
