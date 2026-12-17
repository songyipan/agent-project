from agent_project.infra.feishu.event.models import FeishuEvent
from agent_project.interfaces.feishu.message.attachments import save_attachments
from agent_project.interfaces.feishu.message.content import build_content_blocks, parse_message
from agent_project.interfaces.feishu.message.reply import reply


async def message_handler(event: FeishuEvent) -> None:
    body = event.payload.get("event")
    if not isinstance(body, dict):
        raise ValueError("飞书消息缺少 event")
    sender, message = body.get("sender"), body.get("message")
    if not isinstance(sender, dict) or not isinstance(message, dict):
        raise ValueError("飞书消息缺少 sender/message")
    sender_id = sender.get("sender_id")
    open_id = sender_id.get("open_id") if isinstance(sender_id, dict) else None
    if not isinstance(open_id, str) or not open_id.strip():
        raise ValueError("飞书消息缺少可信发送者 OpenID")
    message_id, message_type, content = (
        message.get("message_id"), message.get("message_type"), message.get("content"),
    )
    if not isinstance(message_id, str) or not message_id:
        raise ValueError("飞书消息缺少 message_id")
    if not isinstance(message_type, str) or not isinstance(content, str):
        raise ValueError("飞书消息缺少 message_type/content")
    parsed = parse_message(message_type, content)
    files = await save_attachments(open_id, message_id, parsed.attachments)
    await reply(open_id, build_content_blocks(parsed.text, files))
