-- +goose Up
CREATE TABLE identity.sessions (
    id uuid NOT NULL,
    account_id uuid NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT pk_sessions PRIMARY KEY (id),
    CONSTRAINT fk_sessions_accounts FOREIGN KEY (account_id) REFERENCES identity.accounts (id) ON DELETE CASCADE
);

CREATE INDEX ix_sessions_account_id ON identity.sessions (account_id);
