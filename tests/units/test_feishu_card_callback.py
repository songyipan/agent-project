"""Mock 网络边界，验证卡片回调转交、审核验证及工作流恢复。"""

import asyncio
import importlib
import json
from unittest.mock import AsyncMock, Mock

import lark_oapi as lark
import pytest

from deal_pilot.event.card import card_handler
from deal_pilot.feishu.api import CardAPI, MessageAPI
from deal_pilot.feishu.event.models import decode_event
from deal_pilot.feishu.event.worker import run_listener

handler_module = importlib.import_module("deal_pilot.event.card.card_handler")
validation_module = importlib.import_module("deal_pilot.event.card.validation")


@pytest.fixture
def workflow_callback(monkeypatch):
    thread = {
        "metadata": {"workflow_name": "ontology_update"},
        "status": "interrupted",
        "interrupts": {"task-1": [{"id": "review-1", "value": {
            "open_id": "ou_operator", "stage": "fde", "title": "审核",
            "description": "测试", "sparql": "INSERT DATA {}",
        }}]},
    }
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.threads.get.return_value = thread
    monkeypatch.setattr(validation_module, "_get_client", Mock(return_value=client))
    resume = AsyncMock()
    update = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(handler_module, "resume_workflow", resume)
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    monkeypatch.setattr(CardAPI, "update_element", update)
    monkeypatch.setattr(MessageAPI, "send_text", send)
    return thread, client, resume, update, send

@pytest.fixture
def raw_callback():
    return json.dumps({
        "schema": "2.0",
        "header": {"event_type": "card.action.trigger", "event_id": "event-test"},
        "event": {
            "operator": {"open_id": "ou_operator"},
            "action": {
                "value": {
                    "kind": "approval", "decision": "approve", "update_sequence": 8,
                    "open_id": "ou_untrusted",
                    "payload": {
                        "workflow_name": "ontology_update", "thread_id": "thread-1",
                        "interrupt_id": "review-1",
                    },
                },
                "option": "选项一",
                "form_value": {"意见": "同意\n继续", "数量": 2, "确认": True},
            },
            "context": {"open_chat_id": "oc_group", "open_message_id": "om_card"},
            "unknown_field": [None, {"保留": "原值"}],
        },
    }, ensure_ascii=False).encode()


def test_worker_forwards_original_payload_without_custom_response(monkeypatch, raw_callback):
    sender = Mock()
    ordinary = b'{"schema":"2.0","header":{"event_type":"im.message.receive_v1"},"event":{}}'
    legacy = b'{"uuid":"legacy-id","event":{"type":"legacy_event"}}'

    def start_client(*args, **kwargs):
        handler = kwargs["event_handler"]

        def start():
            result = handler._do_without_validation(raw_callback)
            sender.send_bytes.assert_called_once_with(b"E" + raw_callback)
            assert result is None
            for raw in (ordinary, legacy):
                assert handler._do_without_validation(raw) is None
                assert sender.send_bytes.call_args.args == (b"E" + raw,)

        return Mock(start=start)

    monkeypatch.setattr(lark.ws, "Client", start_client)
    run_listener("test-app", "test-secret", sender)
    # run_listener 会将内部异常转换为 X 帧；也检查帧，防止断言失败被吞掉。
    assert [call.args[0] for call in sender.send_bytes.call_args_list] == [
        b"E" + raw_callback, b"E" + ordinary, b"E" + legacy,
    ]
    sender.close.assert_called_once()


def test_worker_reports_failed_handoff(monkeypatch, raw_callback):
    sender = Mock()
    sender.send_bytes.side_effect = BrokenPipeError
    returned = []

    def start_client(*args, **kwargs):
        def start():
            returned.append(kwargs["event_handler"]._do_without_validation(raw_callback))
        return Mock(start=start)

    monkeypatch.setattr(lark.ws, "Client", start_client)
    run_listener("test-app", "test-secret", sender)
    assert returned == []
    sender.close.assert_called_once()


def test_card_handler_validates_then_resumes_with_original_event(workflow_callback, raw_callback):
    _, client, resume, update, send = workflow_callback
    event = decode_event(raw_callback)
    original = json.loads(raw_callback)

    asyncio.run(card_handler(event))

    client.threads.get.assert_awaited_once_with("thread-1")
    client.__aexit__.assert_awaited_once()
    update.assert_awaited_once()
    resume.assert_awaited_once_with("ontology_update", "thread-1", event)
    send.assert_not_awaited()
    assert event.payload == original


@pytest.mark.parametrize("body", [None, {}, {"operator": {}}, {"operator": {"open_id": " "}}])
def test_missing_operator_does_not_send(monkeypatch, body):
    send = AsyncMock()
    monkeypatch.setattr(MessageAPI, "send_text", send)
    event = decode_event(json.dumps({
        "schema": "2.0", "header": {"event_type": "card.action.trigger"}, "event": body,
    }).encode())
    with pytest.raises(ValueError, match="open_id"):
        asyncio.run(card_handler(event))
    send.assert_not_awaited()


def test_resume_failure_propagates(workflow_callback, raw_callback):
    _, _, resume, update, send = workflow_callback
    resume.side_effect = RuntimeError("resume failed")
    with pytest.raises(RuntimeError, match="resume failed"):
        asyncio.run(card_handler(decode_event(raw_callback)))
    update.assert_awaited_once()
    send.assert_not_awaited()


@pytest.mark.parametrize("change, error", [
    ({"metadata": {"workflow_name": "other"}}, ValueError),
    ({"status": "idle"}, ValueError),
    ({"interrupts": {}}, ValueError),
])
def test_stale_or_mismatched_workflow_does_not_update_or_resume(workflow_callback, raw_callback, change, error):
    thread, _, resume, update, _ = workflow_callback
    thread.update(change)
    with pytest.raises(error):
        asyncio.run(card_handler(decode_event(raw_callback)))
    update.assert_not_awaited()
    resume.assert_not_awaited()


def test_unassigned_operator_does_not_update_or_resume(workflow_callback, raw_callback):
    thread, _, resume, update, _ = workflow_callback
    thread["interrupts"]["task-1"][0]["value"]["open_id"] = "ou_assigned"
    with pytest.raises(PermissionError, match="处理人"):
        asyncio.run(card_handler(decode_event(raw_callback)))
    update.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.parametrize("field, value", [
    ("workflow_name", "unknown"), ("thread_id", ""), ("interrupt_id", None),
])
def test_invalid_workflow_payload_fails_before_query(workflow_callback, raw_callback, field, value):
    _, client, resume, update, _ = workflow_callback
    payload = json.loads(raw_callback)
    payload["event"]["action"]["value"]["payload"][field] = value
    with pytest.raises(ValueError, match=field):
        asyncio.run(card_handler(decode_event(json.dumps(payload).encode())))
    client.threads.get.assert_not_awaited()
    update.assert_not_awaited()
    resume.assert_not_awaited()


def test_invalid_decision_fails_before_card_update(workflow_callback, raw_callback):
    _, _, resume, update, _ = workflow_callback
    payload = json.loads(raw_callback)
    payload["event"]["action"]["value"]["decision"] = "unknown"
    with pytest.raises(ValueError, match="decision"):
        asyncio.run(card_handler(decode_event(json.dumps(payload).encode())))
    update.assert_not_awaited()
    resume.assert_not_awaited()


def test_ordinary_card_only_updates_display(workflow_callback, raw_callback):
    _, client, resume, update, send = workflow_callback
    payload = json.loads(raw_callback)
    del payload["event"]["action"]["value"]["payload"]
    asyncio.run(card_handler(decode_event(json.dumps(payload).encode())))
    update.assert_awaited_once()
    client.threads.get.assert_not_awaited()
    resume.assert_not_awaited()
    send.assert_not_awaited()


def test_thread_query_failure_does_not_update_or_resume(workflow_callback, raw_callback):
    _, client, resume, update, _ = workflow_callback
    client.threads.get.side_effect = RuntimeError("query failed")
    with pytest.raises(RuntimeError, match="query failed"):
        asyncio.run(card_handler(decode_event(raw_callback)))
    update.assert_not_awaited()
    resume.assert_not_awaited()


def test_card_callback_is_registered():
    from deal_pilot.event.listener import HANDLERS
    from deal_pilot.event.message.message_handler import message_handler

    assert HANDLERS["card.action.trigger"] is card_handler
    assert HANDLERS["im.message.receive_v1"] is message_handler
