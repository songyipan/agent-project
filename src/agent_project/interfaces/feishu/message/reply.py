from pydantic import JsonValue

from agent_project.agents.runner import send_agent_message


async def reply(receive_id: str, receive_text: str | list[dict[str, JsonValue]]) -> None:
    """以可信飞书事件的发送者 OpenID 运行主 Agent，并更新单聊卡片。"""
    await send_agent_message(
        "main_agent",
        receive_text,
        user_id=receive_id,
        message_type="user",
    )
