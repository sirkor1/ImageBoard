-- +goose Up
ALTER TABLE comments.comments
    ADD COLUMN depth smallint,
    ADD COLUMN legacy_depth integer,
    ADD COLUMN status smallint;

-- В длинной цепочке полное чтение таблицы на каждом уровне слишком дорого.
-- В пределах транзакции миграции используем поиск по (post_id, parent_id).
SET LOCAL enable_hashjoin = off;
SET LOCAL enable_mergejoin = off;

-- Старые ветки могут быть глубже лимита для новых ответов.
WITH RECURSIVE tree (post_id, id, depth) AS (
    SELECT post_id, id, 0
    FROM comments.comments
    WHERE parent_id IS NULL
    UNION ALL
    SELECT child.post_id, child.id, tree.depth + 1
    FROM tree
    JOIN comments.comments child ON child.post_id = tree.post_id AND child.parent_id = tree.id
)
UPDATE comments.comments c
SET depth = LEAST(tree.depth, 32767),
    legacy_depth = CASE WHEN tree.depth > 32767 THEN tree.depth END,
    status = 0
FROM tree
WHERE c.post_id = tree.post_id AND c.id = tree.id;

-- Недостижимые из корня записи остаются с NULL и останавливают миграцию.
ALTER TABLE comments.comments
    ALTER COLUMN depth SET NOT NULL,
    ALTER COLUMN status SET NOT NULL,
    ADD CONSTRAINT ck_comments_depth CHECK (
        (parent_id IS NULL AND depth = 0) OR (parent_id IS NOT NULL AND depth > 0)
    ),
    ADD CONSTRAINT ck_comments_legacy_depth CHECK (
        legacy_depth IS NULL OR (depth = 32767 AND legacy_depth > 32767)
    ),
    ADD CONSTRAINT ck_comments_status CHECK (status IN (0, 1, 2)),
    ADD CONSTRAINT ck_comments_deleted_text CHECK (
        (status <> 1 OR text = 'Комментарий удалён пользователем') AND
        (status <> 2 OR text = 'Комментарий удалён модератором')
    );

-- +goose Down
-- Не допускаем потери сведений об удалении при откате.
ALTER TABLE comments.comments ADD CONSTRAINT ck_comments_rollback_active CHECK (status = 0);
ALTER TABLE comments.comments DROP COLUMN status, DROP COLUMN legacy_depth, DROP COLUMN depth;
