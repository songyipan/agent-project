"""将飞书消息资源保存到可信发送者的私有沙箱卷。"""

import mimetypes
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, TypedDict
from uuid import uuid4

from agent_project.infra.sandbox.backend import SandboxBackend
from agent_project.infra.feishu.api import MessageAPI

UPLOAD_DIRECTORY = "/root/uploads"


@dataclass(frozen=True)
class Attachment:
    file_key: str
    original_name: str | None = None
    resource_type: Literal["image", "file"] = "file"


class SandboxFile(TypedDict):
    original_name: str
    sandbox_path: str


async def save_attachments(
    user_id: str,
    message_id: str,
    attachments: list[Attachment],
) -> list[SandboxFile]:
    """下载并串行保存附件，返回原名与唯一路径的映射。

    user_id 必须来自可信事件的发送者。任一失败立即抛错，已写入的文件
    不回滚；空列表不访问沙箱。没有文件名的资源用资源 Key 和 MIME 后缀代替。
    """
    if not user_id or not user_id.strip():
        raise ValueError("缺少可信发送者 user_id")
    if not attachments:
        return []
    backend = SandboxBackend(id_getter=lambda: user_id)
    result = await backend.aexecute(f"mkdir -p -- {UPLOAD_DIRECTORY}")
    if result.exit_code != 0:
        raise RuntimeError("无法创建沙箱附件目录")
    api = MessageAPI()
    files: list[SandboxFile] = []
    for attachment in attachments:
        resource = await api.download_resource(
            message_id, attachment.file_key, resource_type=attachment.resource_type,
        )
        original_name = attachment.original_name or resource.file_name
        if not original_name:
            original_name = attachment.file_key + (mimetypes.guess_extension(resource.mime) or "")
        # 原名只用于展示；路径只使用 UUID 和简单后缀，避免路径穿越或命令字符。
        suffix = PurePosixPath(original_name.replace("\\", "/")).suffix
        if not re.fullmatch(r"\.[a-zA-Z0-9]{1,16}", suffix):
            suffix = ""
        path = f"{UPLOAD_DIRECTORY}/{uuid4().hex}{suffix}"
        results = await backend.aupload_files([(path, resource.data)])
        if len(results) != 1 or results[0].error is not None:
            raise RuntimeError("附件写入沙箱失败")
        files.append({"original_name": original_name, "sandbox_path": path})
    return files
