-- 为 tasks 表补充持久化任务执行、租约和重试相关字段。
-- 适用数据库：PostgreSQL

BEGIN;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS handler_version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(64),
    ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS worker_id VARCHAR(128),
    ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMP,
    ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMP,
    ADD COLUMN IF NOT EXISTS timeout_seconds DOUBLE PRECISION NOT NULL DEFAULT 21600.0,
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMP NOT NULL
        DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL
        DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC');

CREATE INDEX IF NOT EXISTS ix_tasks_created_at ON tasks (created_at);

COMMENT ON COLUMN tasks.handler_version IS '任务处理器版本';
COMMENT ON COLUMN tasks.dedupe_key IS '任务去重键';
COMMENT ON COLUMN tasks.attempt_count IS '任务执行尝试次数';
COMMENT ON COLUMN tasks.worker_id IS '执行任务的工作节点 ID';
COMMENT ON COLUMN tasks.heartbeat_at IS '最近心跳时间';
COMMENT ON COLUMN tasks.lease_expires_at IS '任务租约过期时间';
COMMENT ON COLUMN tasks.timeout_seconds IS '任务超时时间（秒）';
COMMENT ON COLUMN tasks.created_at IS '任务创建时间';
COMMENT ON COLUMN tasks.updated_at IS '任务更新时间';

COMMIT;
