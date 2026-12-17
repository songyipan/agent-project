"""Mock 网络边界，验证卡片回调转交、审核验证及工作流恢复。"""

import asyncio
import importlib
import json
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import lark_oapi as lark
import pytest

from agent_project.interfaces.feishu.card import card_handler
from agent_project.core.contracts.card import FormField, FormInteraction, SelectOption, _create_interaction_form
from agent_project.domains.workflow_engine.registry import WORKFLOWS
from agent_project.domains.workflow_engine.spec import WorkflowCardConfig
from agent_project.infra.feishu.api import CardAPI, MessageAPI
from agent_project.infra.feishu.event.models import decode_event
from agent_project.infra.feishu.event.worker import run_listener

handler_module = importlib.import_module("agent_project.interfaces.feishu.card.card_handler")
validation_module = importlib.import_module("agent_project.interfaces.feishu.card.validation")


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
    resume.assert_awaited_once_with("ontology_update", "thread-1", event, wait=True)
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
    from agent_project.interfaces.feishu.listener import HANDLERS
    from agent_project.interfaces.feishu.message.message_handler import message_handler

    assert HANDLERS["card.action.trigger"] is card_handler
    assert HANDLERS["im.message.receive_v1"] is message_handler


@pytest.fixture
def form_callback(workflow_callback, monkeypatch):
    thread, client, resume, update, _ = workflow_callback
    config = WorkflowCardConfig(
        open_id="ou_operator", status="等待填写", content="请确认需求",
        interaction=FormInteraction(fields=[
            FormField(name="name", label="客户名称", type="text", required=True),
            FormField(name="product", label="产品", type="single_select",
                      options=[SelectOption(label="训推一体机", value="training")]),
        ], payload={"workflow_name": "ontology_update", "thread_id": "thread-1", "interrupt_id": "review-1"}),
    )
    monkeypatch.setattr(WORKFLOWS["ontology_update"], "build_card", lambda value: config)
    build = Mock(return_value={"resume": {"review-1": {"name": "客户"}}})
    monkeypatch.setattr(WORKFLOWS["ontology_update"], "build_command", build)
    batch = AsyncMock()
    monkeypatch.setattr(CardAPI, "batch_update", batch)
    value = _create_interaction_form(config.interaction, update_sequence=8)["elements"][-1]["behaviors"][0]["value"]
    raw = {"schema": "2.0", "header": {"event_type": "card.action.trigger"}, "event": {
        "operator": {"open_id": "ou_operator"}, "context": {"open_message_id": "om_card"},
        "action": {"value": value, "form_value": {"name": "客户", "product": "training"}},
    }}
    return thread, client, resume, update, batch, build, raw


@pytest.mark.parametrize("values, message", [
    ({}, "客户名称"),
    ({"name": "客户", "product": "invalid"}, "有效选项"),
    ({"name": 123}, "文本"),
    ({"name": "客户", "other": "x"}, "未定义"),
])
def test_workflow_form_errors_keep_form_and_do_not_resume(form_callback, values, message):
    _, client, resume, update, batch, build, raw = form_callback
    raw["event"]["action"]["form_value"] = values
    event = decode_event(json.dumps(raw).encode())
    snapshot = deepcopy(event.payload)
    asyncio.run(card_handler(event))
    client.threads.get.assert_awaited_once()
    assert event.payload == snapshot
    assert message in batch.await_args.args[1][0]["params"]["partial_element"]["content"]
    update.assert_not_awaited()
    build.assert_not_called()
    resume.assert_not_awaited()


@pytest.mark.parametrize("change, error", [
    ("operator", PermissionError), ("expired", ValueError), ("kind", ValueError),
    ("fields", ValueError), ("label", ValueError),
])
def test_workflow_form_checks_authority_before_displaying_errors(form_callback, change, error):
    thread, _, resume, update, batch, build, raw = form_callback
    raw["event"]["action"]["form_value"] = {}  # 空提交也不能绕过权限/规格校验。
    if change == "operator":
        raw["event"]["operator"]["open_id"] = "ou_other"
    elif change == "expired":
        thread["status"] = "idle"
    elif change == "kind":
        raw["event"]["action"]["value"].update(kind="single_select", allow_custom=True)
    elif change == "fields":
        raw["event"]["action"]["value"]["fields"][0]["required"] = False
    else:
        raw["event"]["action"]["value"]["fields"][0]["label"] = "伪造标签"
    with pytest.raises(error):
        asyncio.run(card_handler(decode_event(json.dumps(raw).encode())))
    batch.assert_not_awaited()
    update.assert_not_awaited()
    build.assert_not_called()
    resume.assert_not_awaited()


def test_workflow_form_business_error_is_inline_then_can_retry(form_callback):
    _, _, resume, update, batch, build, raw = form_callback
    build.side_effect = ValueError("客户信息不完整")
    event = decode_event(json.dumps(raw).encode())
    asyncio.run(card_handler(event))
    assert "客户信息不完整" in batch.await_args.args[1][0]["params"]["partial_element"]["content"]
    resume.assert_not_awaited()
    update.assert_not_awaited()
    raw["event"]["action"]["value"] = batch.await_args.args[1][1]["params"]["partial_element"]["behaviors"][0]["value"]
    build.side_effect = None
    event = decode_event(json.dumps(raw).encode())
    asyncio.run(card_handler(event))
    assert update.await_args.kwargs["sequence"] == 9
    resume.assert_awaited_once_with("ontology_update", "thread-1", event, wait=True)


def test_workflow_form_service_error_does_not_become_input_error(form_callback):
    _, client, resume, update, batch, build, raw = form_callback
    client.threads.get.side_effect = RuntimeError("service unavailable")
    with pytest.raises(RuntimeError, match="service unavailable"):
        asyncio.run(card_handler(decode_event(json.dumps(raw).encode())))
    batch.assert_not_awaited()
    update.assert_not_awaited()
    build.assert_not_called()
    resume.assert_not_awaited()
