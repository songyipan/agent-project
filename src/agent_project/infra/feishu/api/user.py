"""应用身份的飞书用户信息查询。"""

from lark_oapi.api.contact.v3 import GetUserRequest
from pydantic import JsonValue

from agent_project.infra.feishu.api._client import contact_client, object_value, resource_id, sdk_call
from agent_project.infra.feishu.api.errors import FeishuResponseError


class UserAPI:
    async def get_user(self, open_id: str) -> dict[str, JsonValue]:
        """按 OpenID 返回用户原始 JSON 信息；字段由飞书权限决定，失败直接抛出。"""
        open_id = resource_id(open_id, "open_id")
        api = contact_client()
        request = GetUserRequest.builder().user_id(open_id).user_id_type("open_id").build()
        data = await sdk_call(lambda: api.user.get(request))
        user = object_value(data.get("user"), "user")
        if user.get("open_id") != open_id:
            raise FeishuResponseError("飞书用户信息的 open_id 缺失或与请求不一致")
        return user
