-- +goose Up
ALTER TABLE moderation.reports DROP CONSTRAINT ck_reports_status,
    ADD CONSTRAINT ck_reports_status CHECK (status IN ('pending', 'closed'));

CREATE TABLE moderation.decisions (
    report_id uuid NOT NULL CONSTRAINT pk_decisions PRIMARY KEY,
    moderator_id uuid NOT NULL,
    action text NOT NULL CONSTRAINT ck_decisions_action CHECK (action IN ('dismiss', 'hide')),
    decided_at timestamptz NOT NULL,
    CONSTRAINT fk_decisions_reports FOREIGN KEY (report_id) REFERENCES moderation.reports(id)
);

-- +goose Down
-- Откат схемы допустим только до первого решения.
ALTER TABLE moderation.decisions ADD CONSTRAINT ck_decisions_empty CHECK (false);
ALTER TABLE moderation.reports DROP CONSTRAINT ck_reports_status,
    ADD CONSTRAINT ck_reports_status CHECK (status = 'pending');
DROP TABLE moderation.decisions;
