from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from langchain.agents import create_agent
from langchain.agents.middleware import TodoListMiddleware
# from yuxi.agents import BaseAgent
from app.plugin.module_agents import BaseAgent
from app.plugin.module_agents.backends.composite import create_agent_composite_backend, create_agent_filesystem_middleware, sync_agent_context_skills
from app.plugin.module_agents.backends.paths import runtime_workdir_path
from app.plugin.module_agents.context import DEFAULT_TOOL_RESULT_EVICTION_K_TOKENS
from app.plugin.module_agents.middlewares.model_input import ImageInputCompatibilityMiddleware
from app.plugin.module_agents.middlewares.network_retry import NetworkRetryMiddleware
from app.plugin.module_agents.middlewares.token_usage import TokenUsageMiddleware
from app.plugin.module_agents.middlewares.summary import create_summary_middleware_from_context
from app.plugin.module_agents.middlewares.steer import SteerMiddleware
from app.plugin.module_agents.middlewares.memory import create_memory_middleware

from app.models.chat import load_chat_model, resolve_chat_model_spec
from app.plugin.module_agents.middlewares.skills import SkillsMiddleware
from app.plugin.module_agents.middlewares.subagent_task import create_subagent_task_middleware
from app.plugin.module_agents.tool_approval import create_tool_approval_middleware, normalize_tool_approval_mode
from app.plugin.module_agents.toolkits.service import resolve_configured_runtime_tools

from .context import ChatBotContext
from .prompt import TODO_MID_PROMPT, build_prompt_with_context
from .state import ChatBotState


async def _build_middlewares(context, backend):
    """构建中间件列表"""
    middlewares = [
        SteerMiddleware(),
        create_agent_filesystem_middleware(
            getattr(context, "tool_token_limit", DEFAULT_TOOL_RESULT_EVICTION_K_TOKENS) * 1024,
            backend=backend,
        ),
        SkillsMiddleware(),
    ]
    memory_middleware = await create_memory_middleware(context)
    if memory_middleware:
        middlewares.append(memory_middleware)
    subagent_middleware = await create_subagent_task_middleware(context)
    if subagent_middleware:
        middlewares.append(subagent_middleware)
    middlewares.extend(
        [
            await create_summary_middleware_from_context(context, backend=backend),
            TodoListMiddleware(system_prompt=TODO_MID_PROMPT),
            PatchToolCallsMiddleware(),
            # 网络类错误(断网/连接抖动)按预算(默认600s)持续重试，非网络错误按 max_retries
            # 次数重试——两者合并进 NetworkRetryMiddleware，避免拆成两个中间件后因装配顺序
            # 或外层重试网络错误而放大预算。
            NetworkRetryMiddleware(
                max_retries=getattr(context, "model_retry_times", 2),
            ),
            ImageInputCompatibilityMiddleware(),
            TokenUsageMiddleware(),
        ]
    )
    approval_middleware = create_tool_approval_middleware(
        normalize_tool_approval_mode(getattr(context, "tool_approval_mode", "default")),
        current_project_path=runtime_workdir_path(context.workdir_relative_path),
    )
    if approval_middleware:
        middlewares.append(approval_middleware)
    return middlewares


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础的对话机器人，可以回答问题，可在配置中启用需要的工具。"
    capabilities = ["file_upload", "files", "context_compression"]
    context_schema = ChatBotContext

    async def get_graph(self, *, context, **kwargs):
        """从显式准备的 Context 构建执行图。"""
        if not getattr(context, "_runtime_prepared", False):
            raise ValueError("构图需要已准备的 Context")
        await sync_agent_context_skills(context)

        # DeepAgents 0.7 移除 backend factory：每次 graph 构造创建本 Run 独享的
        # CompositeBackend，filesystem 与 summary middleware 共用同一实例。
        backend = create_agent_composite_backend(context)
        model_spec = resolve_chat_model_spec(context.model)
        graph = create_agent(
            model=await load_chat_model(fully_specified_name=model_spec, session_id=context.thread_id),
            tools=await resolve_configured_runtime_tools(context),
            system_prompt=build_prompt_with_context(context),
            middleware=await _build_middlewares(context, backend),
            state_schema=ChatBotState,
            checkpointer=await self._get_checkpointer(),
        )
        return graph


def main():
    pass


if __name__ == "__main__":
    main()
    # asyncio.run(main())
