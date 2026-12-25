-- +goose Up
CREATE TABLE users.profiles (
    user_id uuid CONSTRAINT pk_profiles PRIMARY KEY,
    display_name varchar(64),
    bio varchar(500)
);

-- +goose Down
DROP TABLE users.profiles;
