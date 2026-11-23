"""只注册迁移后的 Agent 对话接口，旧会话 CRUD 和聊天接口已移除。"""


def test_only_migrated_chat_routes_are_registered():
    from app.core.discover import get_dynamic_router

    paths = {route.path for route in get_dynamic_router().routes}
    assert "/agents/chat-workspace/projects" in paths
    assert "/agents/chat-workspace/threads" in paths
    assert "/agents/chat-workspace/send" in paths
    assert not any(path.startswith("/ai/chat/") for path in paths)
