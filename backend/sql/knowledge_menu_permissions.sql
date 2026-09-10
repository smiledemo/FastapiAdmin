-- =============================================================================
-- 知识库（knowledge_base）与知识库共享权限（knowledge_share）
-- 菜单 + 按钮权限初始化脚本
--
-- 适用：PostgreSQL / MySQL 均可执行（采用 NOT EXISTS 幂等写法，可重复执行）
-- 父菜单：AI管理（platform_menu.id = 6, route_path = /ai）
--   - knowledge_base：1 个菜单(type=2) + 12 个按钮(type=3)
--   - knowledge_share：2 个按钮(type=3)（挂在知识库菜单下，因共享配置为抽屉操作，无独立页面）
--
-- 显式 ID 取高位段（9101~9112），避免与既有自增 ID（当前序列值 220）冲突。
-- 如已存在同名/同权限菜单，本脚本不会重复插入。
-- =============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. 知识库管理 菜单（type=2，挂在 AI管理 id=6 下）
-- ---------------------------------------------------------------------------
INSERT INTO platform_menu (
    name, type, "order", permission, icon, route_name, route_path,
    component_path, redirect, hidden, keep_alive, always_show, title, params,
    affix, client, link, is_iframe, is_hide_tab, active_path, show_badge,
    show_text_badge, scope, status, description, parent_id, id, uuid,
    is_deleted, created_time, updated_time, deleted_time
)
SELECT
    '知识库管理', 2, 4, 'module_knowledge_bases:knowledge_bases:query',
    'ri:book-open-line', 'KnowledgeBase', 'knowledge-base',
    'module_ai/knowledge_base/index', NULL, false, true, false, '知识库管理', NULL,
    false, 'pc', NULL, false, false, NULL, false,
    NULL, 'platform', 0, '知识库基础信息管理', 6, 9101,
    'a1b2c3d4-0001-4aaa-8bbb-000000000001',
    false, now(), now(), NULL
WHERE NOT EXISTS (SELECT 1 FROM platform_menu WHERE id = 9101);

-- ---------------------------------------------------------------------------
-- 2. knowledge_base 按钮权限（type=3，parent_id = 9101）
-- ---------------------------------------------------------------------------
INSERT INTO platform_menu (
    name, type, "order", permission, icon, route_name, route_path,
    component_path, redirect, hidden, keep_alive, always_show, title, params,
    affix, client, link, is_iframe, is_hide_tab, active_path, show_badge,
    show_text_badge, scope, status, description, parent_id, id, uuid,
    is_deleted, created_time, updated_time, deleted_time
)
SELECT * FROM (VALUES
    ('新增',         3, 1, 'module_knowledge_bases:knowledge_bases:create',        NULL, NULL, NULL, NULL, NULL, false, true, false, '新增',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '新增知识库', 9101, 9102, 'a1b2c3d4-0001-4aaa-8bbb-000000000002', false, now(), now(), NULL),
    ('编辑',         3, 2, 'module_knowledge_bases:knowledge_bases:update',        NULL, NULL, NULL, NULL, NULL, false, true, false, '编辑',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '编辑知识库', 9101, 9103, 'a1b2c3d4-0001-4aaa-8bbb-000000000003', false, now(), now(), NULL),
    ('删除',         3, 3, 'module_knowledge_bases:knowledge_bases:delete',        NULL, NULL, NULL, NULL, NULL, false, true, false, '删除',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '删除知识库', 9101, 9104, 'a1b2c3d4-0001-4aaa-8bbb-000000000004', false, now(), now(), NULL),
    ('查询',         3, 4, 'module_knowledge_bases:knowledge_bases:query',         NULL, NULL, NULL, NULL, NULL, false, true, false, '查询',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '查询知识库列表/详情', 9101, 9105, 'a1b2c3d4-0001-4aaa-8bbb-000000000005', false, now(), now(), NULL),
    ('状态变更',     3, 5, 'module_knowledge_bases:knowledge_bases:patch',         NULL, NULL, NULL, NULL, NULL, false, true, false, '状态变更',     NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '批量设置知识库状态', 9101, 9106, 'a1b2c3d4-0001-4aaa-8bbb-000000000006', false, now(), now(), NULL),
    ('导入',         3, 6, 'module_knowledge_bases:knowledge_bases:import',        NULL, NULL, NULL, NULL, NULL, false, true, false, '导入',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '导入知识库', 9101, 9107, 'a1b2c3d4-0001-4aaa-8bbb-000000000007', false, now(), now(), NULL),
    ('导出',         3, 7, 'module_knowledge_bases:knowledge_bases:export',        NULL, NULL, NULL, NULL, NULL, false, true, false, '导出',         NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '导出知识库', 9101, 9108, 'a1b2c3d4-0001-4aaa-8bbb-000000000008', false, now(), now(), NULL),
    ('下载模板',     3, 8, 'module_knowledge_bases:knowledge_bases:download',      NULL, NULL, NULL, NULL, NULL, false, true, false, '下载模板',     NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '下载导入模板', 9101, 9109, 'a1b2c3d4-0001-4aaa-8bbb-000000000009', false, now(), now(), NULL),
    ('分块策略',     3, 9, 'module_knowledge_bases:knowledge_bases:chunk_presets', NULL, NULL, NULL, NULL, NULL, false, true, false, '分块策略',     NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '获取预设分块策略', 9101, 9110, 'a1b2c3d4-0001-4aaa-8bbb-000000000010', false, now(), now(), NULL),
    ('共享配置查看', 3, 10, 'module_knowledge_share:knowledge_share:query',       NULL, NULL, NULL, NULL, NULL, false, true, false, '共享配置查看', NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '查看知识库共享配置', 9101, 9111, 'a1b2c3d4-0001-4aaa-8bbb-000000000011', false, now(), now(), NULL),
    ('共享配置保存', 3, 11, 'module_knowledge_share:knowledge_share:update',      NULL, NULL, NULL, NULL, NULL, false, true, false, '共享配置保存', NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '保存知识库共享配置', 9101, 9112, 'a1b2c3d4-0001-4aaa-8bbb-000000000012', false, now(), now(), NULL),
    ('文件列表',     3, 12, 'module_knowledge_bases:documents:get',               NULL, NULL, NULL, NULL, NULL, false, true, false, '文件列表',     NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '查询知识库文件列表', 9101, 9113, 'a1b2c3d4-0001-4aaa-8bbb-000000000013', false, now(), now(), NULL),
    ('统计信息',     3, 13, 'module_knowledge_bases:kb_databases_info:get',       NULL, NULL, NULL, NULL, NULL, false, true, false, '统计信息',     NULL, false, 'pc', NULL, false, false, NULL, false, NULL, 'platform', 0, '查询知识库文件统计信息', 9101, 9114, 'a1b2c3d4-0001-4aaa-8bbb-000000000014', false, now(), now(), NULL)
) AS t(
    name, type, "order", permission, icon, route_name, route_path,
    component_path, redirect, hidden, keep_alive, always_show, title, params,
    affix, client, link, is_iframe, is_hide_tab, active_path, show_badge,
    show_text_badge, scope, status, description, parent_id, id, uuid,
    is_deleted, created_time, updated_time, deleted_time
)
WHERE NOT EXISTS (SELECT 1 FROM platform_menu WHERE id = t.id);

-- ---------------------------------------------------------------------------
-- 3. 角色菜单授权（关联到超级管理员角色 role_id = 1）
--    sys_role_menus 仅有 (role_id, menu_id) 两列，幂等插入。
--    如需授权给其他角色，请自行追加或通过角色管理页面勾选。
-- ---------------------------------------------------------------------------
INSERT INTO sys_role_menus (role_id, menu_id)
SELECT 1, m.id
FROM platform_menu m
WHERE m.id IN (9101, 9102, 9103, 9104, 9105, 9106, 9107, 9108, 9109, 9110, 9111, 9112, 9113, 9114)
  AND NOT EXISTS (SELECT 1 FROM sys_role_menus r WHERE r.role_id = 1 AND r.menu_id = m.id);

-- ---------------------------------------------------------------------------
-- 4. （仅 PostgreSQL）推进自增序列到当前最大 ID，避免后续自增冲突
--    MySQL 的 AUTO_INCREMENT 会随显式插入自动调整，无需此语句。
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'platform_menu_id_seq') THEN
        EXECUTE (SELECT 'SELECT setval(''platform_menu_id_seq'', COALESCE((SELECT MAX(id) FROM platform_menu), 1), true)');
    END IF;
END $$;

COMMIT;

-- =============================================================================
-- 回滚脚本（如需撤销，取消注释执行）
-- DELETE FROM sys_role_menus WHERE menu_id BETWEEN 9101 AND 9114;
-- DELETE FROM platform_menu WHERE id BETWEEN 9101 AND 9114;
-- =============================================================================
