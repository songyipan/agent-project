"""通过官方 IM 接口收发消息资源；卡片操作统一在 card 模块。"""

import json
from typing import Literal

from lark_oapi.api.im.v1 import (
    DeleteMessageRequest,
    GetMessageResourceRequest,
    GetMessageResourceResponse,
)
from lark_oapi.core.utils import Files

from agent_project.infra.feishu.api._client import im_client, sdk_response, resource_id
from agent_project.infra.feishu.api._message import send_message
from agent_project.infra.feishu.api.errors import FeishuHTTPError, FeishuResponseError
from agent_project.infra.feishu.api.models import DownloadedMessageResource


class MessageAPI:
    """用户或群聊文本消息；复用 feishu_settings 的应用凭据。"""

    async def download_resource(
        self,
        message_id: str,
        file_key: str,
        *,
        resource_type: Literal["image", "file"] = "file",
    ) -> DownloadedMessageResource:
        """下载指定消息内的图片或文件（含音视频），不解析文件正文。"""
        resource_id(message_id, "message_id")
        resource_id(file_key, "file_key")
        if resource_type not in {"image", "file"}:
            raise ValueError("resource_type 必须为 image 或 file")
        request = (GetMessageResourceRequest.builder().message_id(message_id)
                   .file_key(file_key).type(resource_type).build())
        api = im_client()

        def download() -> GetMessageResourceResponse:
            response = api.message_resource.get(request)
            raw = response.raw
            if raw is not None:
                headers = {key.lower(): value for key, value in raw.headers.items()}
                mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if "content-disposition" in headers:
                    # SDK 的文件名解析区分头名大小写，先规范化后复用官方解析器。
                    response.file_name = Files.parse_file_name({
                        "Content-Disposition": headers["content-disposition"],
                    })
                # JSON 文件本身也是合法附件；有下载头时不能当作 API 错误解析。
                if mime == "application/json" and "content-disposition" not in headers:
                    payload = json.loads(raw.content or b"")
                    if isinstance(payload, dict) and "code" in payload:
                        code = payload["code"]
                        response.code = code if type(code) is int else None
                if type(raw.status_code) is int and not 200 <= raw.status_code < 300:
                    if mime != "application/json":
                        raise FeishuHTTPError(raw.status_code, headers.get("x-tt-logid"))
            return response

        response = await sdk_response(download)
        raw = response.raw
        assert raw is not None
        if not isinstance(raw.content, bytes):
            raise FeishuResponseError("飞书消息资源响应缺少字节数据")
        mime = next((v for k, v in raw.headers.items() if k.lower() == "content-type"), "")
        return DownloadedMessageResource(
            data=raw.content,
            file_name=response.file_name,
            mime=mime.split(";", 1)[0].strip().lower() or "application/octet-stream",
        )

    async def send_text(
        self,
        receive_id: str,
        text: str,
        *,
        receive_id_type: Literal["open_id", "union_id", "user_id", "email", "chat_id"] = "open_id",
        uuid: str | None = None,
    ) -> str:
        """发送一则文本消息，返回飞书 message_id。

        Args:
            receive_id: 与 receive_id_type 匹配的接收者标识，chat_id 时为会话 ID。
            text: 非空白文本，保留原始内容，由本方法序列化为飞书 content。
            receive_id_type: 默认 open_id；也可使用 union_id、user_id 、email 或 chat_id。
            uuid: 可选的发送去重标识，最多 50 个字符；重试同一消息时复用。

        应用须启用机器人并具备发送消息权限，目标用户须满足飞书可达范围。
        不自动重试；取消或网络超时并不表示远端一定未发送。
        参数错误抛 ValueError，其余错误沿用飞书 API 的异常契约。
        """
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text 必须是非空白字符串")
        return await send_message(
            receive_id, "text", json.dumps({"text": text}, ensure_ascii=False),
            receive_id_type=receive_id_type, uuid=uuid,
        )

    async def recall(self, message_id: str) -> None:
        """撤回消息（含卡片）；权限、时间窗和发送身份由飞书校验。"""
        resource_id(message_id, "message_id")
        request = DeleteMessageRequest.builder().message_id(message_id).build()
        api = im_client()
        await sdk_response(lambda: api.message.delete(request))
