-- +goose Up
ALTER TABLE communities.memberships
    DROP CONSTRAINT memberships_role_check,
    ADD CONSTRAINT memberships_role_check CHECK (role IN ('owner', 'member'));

-- Роль API может удалять строки только через это представление.
CREATE VIEW communities.removable_memberships AS
    SELECT community_id, user_id FROM communities.memberships WHERE role = 'member';

-- +goose Down
-- При наличии участников ограничение остановит откат без потери данных.
ALTER TABLE communities.memberships
    DROP CONSTRAINT memberships_role_check,
    ADD CONSTRAINT memberships_role_check CHECK (role = 'owner');
DROP VIEW communities.removable_memberships;
