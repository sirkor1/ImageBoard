-- +goose Up
CREATE INDEX ix_memberships_user_community ON communities.memberships (user_id, community_id);

-- +goose Down
DROP INDEX communities.ix_memberships_user_community;
