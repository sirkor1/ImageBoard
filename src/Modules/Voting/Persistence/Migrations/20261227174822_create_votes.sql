-- +goose Up
CREATE TABLE voting.scores (
    kind text NOT NULL CONSTRAINT ck_scores_kind CHECK (kind IN ('post', 'comment')),
    target_id uuid NOT NULL,
    score bigint NOT NULL,
    CONSTRAINT pk_scores PRIMARY KEY (kind, target_id)
);

CREATE TABLE voting.votes (
    kind text NOT NULL,
    target_id uuid NOT NULL,
    user_id uuid NOT NULL,
    value smallint NOT NULL CONSTRAINT ck_votes_value CHECK (value IN (-1, 1)),
    CONSTRAINT pk_votes PRIMARY KEY (kind, target_id, user_id),
    CONSTRAINT fk_votes_score FOREIGN KEY (kind, target_id) REFERENCES voting.scores (kind, target_id)
);

-- +goose Down
DROP TABLE voting.votes;
DROP TABLE voting.scores;
