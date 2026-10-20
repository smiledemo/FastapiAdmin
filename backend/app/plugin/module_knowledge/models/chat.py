
from app.agent.models import load_chat_model
from app.core.logger import logger
from langchain_core.messages import convert_to_messages

from app.core.exceptions import CustomException
from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper
from app.plugin.module_model_provider.model_provider.schema import ModelsManagerOutSchema

class GeneralResponse:
    def __init__(self, content):
        self.content = content
        self.is_full = False

class LangChainChatAdapter:
    """定义LangChain聊天适配器类，用于将不同模型提供商的API适配为统一的聊天接口"""

    def __init__(self, model, *, model_name: str, base_url: str | None = None, info: dict | None = None):
        # model: LangChain的聊天模型实例（如ChatOpenAI、ChatAnthropic等）
        self.model = model
        # model_name: 模型名称标识（如"gpt-4"、"claude-3"等）
        self.model_name = model_name
        # base_url: 模型API的基础URL，可选（用于自定义代理或本地部署）
        self.base_url = base_url
        # info: 额外元信息字典，可选（如版本、参数配置等），默认为空字典
        self.info = info or {}

    @staticmethod
    def _normalize_messages(message):
        """静态方法：消息格式规范化，不依赖实例状态"""
        if isinstance(message, str):
            # 如果输入是字符串，直接返回（可能是简单问答场景）
            return message
        # 否则调用convert_to_messages函数转换为LangChain标准消息格式
        return convert_to_messages(message)

    async def call(self, message, stream=False):
        """异步方法：核心调用接口，处理模型请求"""

        # 规范化输入消息，支持字符串或结构化消息
        messages = self._normalize_messages(message)
        try:
            # 如果启用流式响应（stream=True）
            if stream:
                # 返回异步生成器对象，逐块产生响应
                return self._stream_response(messages)
            # 非流式：异步调用模型并等待完整响应
            response = await self.model.ainvoke(messages)
            # 包装为GeneralResponse统一响应对象
            return GeneralResponse(response.text)
        except Exception as e:
            err = f"Error calling model: {e}, URL: {self.base_url}, Model: {self.model_name}"
            logger.error(err)
            raise CustomException(msg=f"error: {err}")

    async def _stream_response(self, messages):
        """异步生成器方法：处理流式响应"""

        # astream是LangChain模型的异步流式调用方法
        async for chunk in self.model.astream(messages):
            # 检查chunk是否有文本内容
            if chunk.text:
                # 每次yield一个包含文本块的GeneralResponse对象
                yield GeneralResponse(chunk.text)

def _langchain_kwargs(provider_type: str, kwargs: dict) -> dict:
    """处理LangChain模型初始化时的参数"""

    # 从kwargs中弹出"model_params"键，如果不存在则返回空字典
    # model_params用于存放模型特定参数（如temperature、max_tokens等）
    langchain_kwargs = dict(kwargs.pop("model_params", {}) or {})
    langchain_kwargs.update(kwargs)

    # 处理Anthropic提供商的特殊参数兼容性
    # Anthropic使用max_tokens，但某些调用可能传max_completion_tokens（类似OpenAI风格）
    if provider_type == "anthropic" and "max_completion_tokens" in langchain_kwargs:
        langchain_kwargs.setdefault("max_tokens", langchain_kwargs.pop("max_completion_tokens"))
    return langchain_kwargs

async def select_model(model_spec: str, **kwargs) -> LangChainChatAdapter:
    if not model_spec:
        raise ValueError("model_spec 不能为空")

    info = await ModelProviderMapper.get_model_info(model_spec)
    if not info:
        available = await ModelProviderMapper.get_all_specs("chat")
        available_ids = [item.spec for item in available[:10]]
        raise ValueError(f"未找到模型: '{model_spec}'。可用聊天模型 ({len(available)}): {available_ids}")

    if info.model_type != "chat":
        raise ValueError(f"Model {model_spec} is not a chat model (type={info.model_type})")

    logger.info(f"Selecting model: {model_spec} (provider_type={info.provider_type})")

    model = load_chat_model(
        info,
        **_langchain_kwargs(info.provider_type, kwargs),
    )
    return LangChainChatAdapter(
        model,
        model_name=info.model_id,
        base_url=info.base_url,
        info={"provider_type": info.provider_type, "provider_id": info.provider_id},
    )


async def test_chat_model_status_by_spec(spec: str) -> dict:
    try:
        logger.debug(f"Testing model status by spec: {spec}")
        model = await select_model(model_spec=spec)

        test_messages = [{"role": "user", "content": "Say 1"}]
        response = await model.call(test_messages, stream=False)

        if response and response.content:
            return {"spec": spec, "status": "available", "message": "连接正常"}
        return {"spec": spec, "status": "unavailable", "message": "响应无效"}

    except Exception as e:
        logger.error(f"测试模型状态失败 {spec}: {e}")
        return {"spec": spec, "status": "error", "message": str(e)}


if __name__ == "__main__":
    pass

