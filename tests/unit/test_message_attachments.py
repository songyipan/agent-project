"""验证消息附件到用户卷及 Agent 内容块；不连接飞书、沙箱或模型。"""

import asyncio
import importlib
import json
from contextlib import asynccontextmanager
from pathlib import PurePosixPath
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_project.interfaces.feishu.message.attachments import Attachment, save_attachments
from agent_project.interfaces.feishu.message.content import build_content_blocks, parse_message
from agent_project.infra.feishu.api.models import DownloadedMessageResource
from agent_project.infra.feishu.event.models import FeishuEvent

attachments_module = importlib.import_module("agent_project.interfaces.feishu.message.attachments")
backend_module = importlib.import_module("agent_project.infra.sandbox.backend")
handler_module = importlib.import_module("agent_project.interfaces.feishu.message.message_handler")


@pytest.fixture
def sandbox_boundary(monkeypatch):
    writes = []
    mounts = []

    @asynccontextmanager
    async def enter(key, *, volume_configs):
        mounts.append((key, volume_configs))

        async def write(path, data):
            writes.append((key, path, data))

        yield SimpleNamespace(
            commands=SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(exit_code=0))),
            files=SimpleNamespace(write_file=AsyncMock(side_effect=write)),
        )

    monkeypatch.setattr(backend_module, "enter_sandbox", enter)
    monkeypatch.setattr(backend_module, "get_config", AsyncMock(
        return_value=SimpleNamespace(command_timeout_seconds=30),
    ))
    download = AsyncMock(return_value=DownloadedMessageResource(
        data=b"original\x00\xff", file_name="download.pdf", mime="application/pdf",
    ))
    monkeypatch.setattr(attachments_module.MessageAPI, "download_resource", download)
    return writes, mounts, download


def event(message_type, content, *, open_id="ou_sender"):
    return FeishuEvent("im.message.receive_v1", "evt", {
        "event": {
            "sender": {"sender_id": {"open_id": open_id}},
            "message": {"message_id": "om_test", "message_type": message_type,
                        "content": json.dumps(content)},
        },
    })


def test_post_extracts_body_and_all_resources_once():
    parsed = parse_message("post", json.dumps({
        "title": "文件检查",
        "content": [
            [{"tag": "text", "text": "请检查"}, {"tag": "a", "text": "参考", "href": "https://example.com"}],
            [{"tag": "file", "file_key": "file_a"}],
            [{"tag": "img", "image_key": "img_a"}],
        ],
        "content_v2": [[{"tag": "text", "text": "不应重复追加"}]],
        "files": [
            {"file_key": "file_a", "file_name": "需求.pdf", "is_folder": False},
            {"file_key": "file_b", "file_name": "报价.xlsx"},
        ],
    }))
    assert "文件检查\n请检查[参考](https://example.com)" in parsed.text
    assert "不应重复追加" not in parsed.text
    assert parsed.attachments == [
        Attachment("file_a", "需求.pdf"), Attachment("img_a", resource_type="image"),
        Attachment("file_b", "报价.xlsx"),
    ]


@pytest.mark.parametrize("message_type,content,expected", [
    ("file", {"file_key": "f", "file_name": "a.zip"}, Attachment("f", "a.zip")),
    ("image", {"image_key": "i"}, Attachment("i", resource_type="image")),
    ("audio", {"file_key": "a", "duration": 1000}, Attachment("a")),
    ("media", {"file_key": "v", "image_key": "cover", "file_name": "a.mp4"}, Attachment("v", "a.mp4")),
])
def test_standalone_resources(message_type, content, expected):
    parsed = parse_message(message_type, json.dumps(content))
    assert parsed.text == ""
    assert parsed.attachments == [expected]


def test_save_preserves_bytes_original_names_and_user_volumes(sandbox_boundary):
    writes, mounts, download = sandbox_boundary
    name = '../../同名\n"文件.pdf'

    async def scenario():
        first = await save_attachments("ou_alice", "om_a", [Attachment("a", name), Attachment("b", name)])
        second = await save_attachments("ou_bob", "om_b", [Attachment("c", name)])
        return first + second

    files = asyncio.run(scenario())
    assert len({file["sandbox_path"] for file in files}) == 3
    for file in files:
        path = PurePosixPath(file["sandbox_path"])
        assert file["original_name"] == name
        assert path.parent.as_posix() == "/root/uploads"
        assert path.suffix == ".pdf"
        assert len(path.stem) == 32
    assert [write[0] for write in writes] == ["ou_alice", "ou_alice", "ou_bob"]
    assert all(write[2] == b"original\x00\xff" for write in writes)
    for user_id, volumes in mounts:
        assert [(v.mount_path, v.name, v.readonly) for v in volumes] == [
            ("/root", user_id.replace("_", "-"), False),
            ("/shared", "sandbox-shared-data", True),
        ]
    assert download.await_args_list[0].args == ("om_a", "a")
    assert download.await_args_list[-1].args == ("om_b", "c")
    block = build_content_blocks("问题", files)[1]["text"]
    assert json.loads(block.split("\n", 1)[1]) == files


@pytest.mark.parametrize("text", ["请分析附件", ""])
def test_handler_delivers_text_and_saved_files(sandbox_boundary, monkeypatch, text):
    writes, _, _ = sandbox_boundary
    reply = AsyncMock()
    monkeypatch.setattr(handler_module, "reply", reply)
    asyncio.run(handler_module.message_handler(event("post", {
        "content": [[{"tag": "text", "text": text}]],
        "files": [{"file_key": "a", "file_name": "需求.pdf"}, {"file_key": "b", "file_name": "报价.xlsx"}],
    })))
    user_id, blocks = reply.await_args.args
    assert user_id == "ou_sender"
    assert len(blocks) == (2 if text else 1)
    assert len(writes) == 2
    if text:
        assert blocks[0] == {"type": "text", "text": text}
    for _, path, _ in writes:
        assert path in blocks[-1]["text"]
    assert "需求.pdf" in blocks[-1]["text"] and "报价.xlsx" in blocks[-1]["text"]


def test_plain_text_does_not_use_sandbox(sandbox_boundary, monkeypatch):
    writes, mounts, download = sandbox_boundary
    reply = AsyncMock()
    monkeypatch.setattr(handler_module, "reply", reply)
    asyncio.run(handler_module.message_handler(event("text", {"text": "你好"})))
    reply.assert_awaited_once_with("ou_sender", [{"type": "text", "text": "你好"}])
    assert not writes and not mounts
    download.assert_not_awaited()


@pytest.mark.parametrize("stage", ["download", "upload", "directory"])
def test_failed_attachment_does_not_invoke_agent(sandbox_boundary, monkeypatch, stage):
    _, _, download = sandbox_boundary
    reply = AsyncMock()
    monkeypatch.setattr(handler_module, "reply", reply)
    if stage == "download":
        download.side_effect = RuntimeError("download failed")
    elif stage == "upload":
        monkeypatch.setattr(backend_module.SandboxBackend, "aupload_files", AsyncMock(
            return_value=[SimpleNamespace(error="write failed")],
        ))
    else:
        monkeypatch.setattr(backend_module.SandboxBackend, "aexecute", AsyncMock(
            return_value=SimpleNamespace(exit_code=1),
        ))
    with pytest.raises(RuntimeError):
        asyncio.run(handler_module.message_handler(event("file", {"file_key": "f"})))
    reply.assert_not_awaited()


def test_missing_sender_is_rejected_before_upload(sandbox_boundary, monkeypatch):
    _, mounts, download = sandbox_boundary
    with pytest.raises(ValueError, match="OpenID"):
        asyncio.run(handler_module.message_handler(event("file", {"file_key": "f"}, open_id="")))
    assert not mounts
    download.assert_not_awaited()


@pytest.mark.parametrize("message_type,content", [
    ("file", {}), ("post", {"content": "invalid"}),
    ("post", {"files": [{"file_key": "f", "is_folder": True}]}),
    ("merge_forward", {}),
])
def test_unsupported_or_malformed_messages_are_explicit_errors(message_type, content):
    with pytest.raises(ValueError):
        parse_message(message_type, json.dumps(content))
