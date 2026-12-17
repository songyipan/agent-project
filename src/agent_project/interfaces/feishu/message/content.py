"""解析飞书正文和附件引用，再构造交给 Agent 的内容块。"""

import json
from dataclasses import dataclass

from pydantic import JsonValue, TypeAdapter

from agent_project.interfaces.feishu.message.attachments import Attachment, SandboxFile

_content_adapter = TypeAdapter(dict[str, JsonValue])


@dataclass(frozen=True)
class ParsedMessage:
    text: str
    attachments: list[Attachment]


def parse_message(message_type: str, content: str) -> ParsedMessage:
    """解析 text/file/image/audio/media/post；不下载资源，不改变原始事件。"""
    body = _content_adapter.validate_json(content)
    attachments: dict[str, Attachment] = {}

    def add_attachment(value: dict[str, JsonValue], *, image: bool = False) -> None:
        if value.get("is_folder"):
            raise ValueError("暂不支持飞书文件夹附件，请先压缩为文件")
        key = value.get("image_key" if image else "file_key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("飞书附件缺少资源 Key")
        name = value.get("file_name")
        name = name if isinstance(name, str) and name else None
        previous = attachments.get(key)
        if previous is None or (previous.original_name is None and name is not None):
            attachments[key] = Attachment(key, name, "image" if image else "file")

    if message_type == "text":
        text = body.get("text")
        if not isinstance(text, str):
            raise ValueError("飞书文本消息缺少 text")
    elif message_type in {"file", "image", "audio", "media"}:
        add_attachment(body, image=message_type == "image")
        text = ""
    elif message_type == "post":
        # 传统正文保留 img/media 等独立元素；不要再拼接同一正文的 content_v2。
        rows = body.get("content", body.get("content_v2", []))
        if not isinstance(rows, list):
            raise ValueError("飞书富文本 content 必须为段落数组")
        title = body.get("title", "")
        if not isinstance(title, str):
            raise ValueError("飞书富文本 title 必须为字符串")
        paragraphs = [title] if title else []
        for row in rows:
            if not isinstance(row, list):
                raise ValueError("飞书富文本段落必须为数组")
            parts: list[str] = []
            for element in row:
                if not isinstance(element, dict):
                    raise ValueError("飞书富文本元素必须为对象")
                tag = element.get("tag")
                match tag:
                    case "text" | "md" | "code_block":
                        value = element.get("text", "")
                    case "a":
                        value = f"[{element.get('text', '')}]({element.get('href', '')})"
                    case "at":
                        value = f"@{element.get('user_name') or element.get('user_id', '')}"
                    case "img" | "file" | "media" | "audio":
                        add_attachment(element, image=tag == "img")
                        value = ""
                    case "hr":
                        value = "---"
                    case "emotion":
                        value = f"[{element.get('emoji_type', '')}]"
                    case _:
                        raise ValueError(f"暂不支持的飞书富文本元素：{tag}")
                if not isinstance(value, str):
                    raise ValueError("飞书富文本元素内容必须为字符串")
                parts.append(value)
            paragraphs.append("".join(parts))
        files = body.get("files", [])
        if not isinstance(files, list):
            raise ValueError("飞书富文本 files 必须为数组")
        for file in files:
            if not isinstance(file, dict):
                raise ValueError("飞书附件必须为对象")
            add_attachment(file)
        text = "\n".join(paragraphs)
    else:
        raise ValueError(f"暂不支持的飞书消息类型：{message_type}")
    return ParsedMessage(text=text, attachments=list(attachments.values()))


def build_content_blocks(text: str, files: list[SandboxFile]) -> list[dict[str, JsonValue]]:
    """正文和附件映射分别作为 text block；沙箱路径不是模型文件 URL。"""
    blocks: list[dict[str, JsonValue]] = []
    if text.strip():
        blocks.append({"type": "text", "text": text})
    if files:
        blocks.append({
            "type": "text",
            "text": "用户附件已保存到当前用户沙箱，以下为原始文件名和沙箱路径：\n"
                    + json.dumps(files, ensure_ascii=False, indent=2),
        })
    if not blocks:
        raise ValueError("飞书消息没有正文或可用附件")
    return blocks
