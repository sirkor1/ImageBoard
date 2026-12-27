-- +goose Up
CREATE TABLE moderation.reports (
    id uuid NOT NULL CONSTRAINT pk_reports PRIMARY KEY,
    reporter_id uuid NOT NULL,
    target_type text NOT NULL CONSTRAINT ck_reports_target_type CHECK (target_type IN ('post', 'comment')),
    target_id uuid NOT NULL,
    post_id uuid NOT NULL,
    reason text NOT NULL CONSTRAINT ck_reports_reason CHECK (reason IN ('spam', 'abuse', 'danger', 'other')),
    status text NOT NULL CONSTRAINT ck_reports_status CHECK (status = 'pending'),
    created_at timestamptz NOT NULL,
    CONSTRAINT ck_reports_post CHECK (target_type <> 'post' OR target_id = post_id)
);
CREATE UNIQUE INDEX ux_reports_pending_target ON moderation.reports (reporter_id, target_type, target_id)
    WHERE status = 'pending';
CREATE INDEX ix_reports_queue ON moderation.reports (created_at, id) WHERE status = 'pending';

-- +goose Down
DROP TABLE moderation.reports;
