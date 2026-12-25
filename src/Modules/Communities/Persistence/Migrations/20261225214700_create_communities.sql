-- +goose Up
CREATE TABLE communities.communities (
    id uuid CONSTRAINT pk_communities PRIMARY KEY,
    name varchar(100) NOT NULL,
    normalized_name text COLLATE "C" NOT NULL,
    rules varchar(4000) NOT NULL
);
CREATE UNIQUE INDEX ux_communities_normalized_name ON communities.communities (normalized_name);

CREATE TABLE communities.memberships (
    community_id uuid NOT NULL CONSTRAINT fk_memberships_communities REFERENCES communities.communities (id),
    user_id uuid NOT NULL,
    role text NOT NULL CHECK (role = 'owner'),
    CONSTRAINT pk_memberships PRIMARY KEY (community_id, user_id)
);

-- +goose Down
DROP TABLE communities.memberships;
DROP TABLE communities.communities;
