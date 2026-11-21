"""保留扩展业务响应字段，并补充后台统一响应协议。"""

from fastapi.responses import JSONResponse


class ExtensionResponse(JSONResponse):
    """将扩展接口的成功响应适配为后台协议。"""

    def render(self, content) -> bytes:
        if isinstance(content, dict) and content.get("success") is True:
            content = {"code": 0, "msg": content.get("message", "操作成功"), **content}
        return super().render(content)
