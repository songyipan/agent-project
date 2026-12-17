"""真实单节点图和卡片回调，隔离 Server、状态记录及 Agent 通知。"""

import asyncio
import importlib
import json
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent_project.core.contracts.card import _create_interaction_form
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.ask_user import nodes
from agent_project.workflows.interactive.ask_user.graph import factory
from agent_project.workflows.interactive.ask_user.spec import spec

handler = importlib.import_module("agent_project.interfaces.feishu.card.card_handler")
validation = importlib.import_module("agent_project.interfaces.feishu.card.validation")
INPUT = {
    "title": "确认部署方案",
    "description": "当前任务是部署演示环境，请选择部署位置；收到决断后继续准备方案。",
    "options": [{"label": "本地", "value": "local"}, {"label": "云端", "value": "cloud"}],
    "requester_open_id": "ou_user",
}
FORM_INPUT = {
    "title": "确认客户需求", "description": "请填写需求信息，收到后继续准备方案。",
    "kind": "form", "requester_open_id": "ou_user", "submit_label": "确认需求",
    "fields": [
        {"name": "customer", "label": "客户名称", "type": "text", "required": True, "default": "某某科技"},
        {"name": "requirements", "label": "需求说明", "type": "textarea"},
        {"name": "product", "label": "产品", "type": "single_select", "required": True,
         "options": [{"label": "训推一体机", "value": "training"}]},
    ],
}
CONFIG = {"configurable": {"thread_id": "question-thread"}}


def callback(interrupt_id, question, *, form=None, decision="approve", open_id="ou_user"):
    interaction = spec.build_card(question).interaction
    interaction.payload = {
        "workflow_name": "ask_user", "thread_id": "question-thread",
        "interrupt_id": interrupt_id,
    }
    elements = _create_interaction_form(interaction, update_sequence=8)["elements"]
    button = next(item for item in elements if item.get("name") == (
        decision if question.get("kind") == "approval" else ("submit_form" if question.get("kind") == "form" else "submit_choice")
    ))
    return FeishuEvent("card.action.trigger", "event-1", {
        "event": {
            "operator": {"open_id": open_id},
            "context": {"open_message_id": "message-1"},
            "action": {"value": button["behaviors"][0]["value"], "form_value": form or {}},
        },
    })


@pytest.fixture(autouse=True)
def external_services(monkeypatch):
    recorder, sender = AsyncMock(), AsyncMock()
    monkeypatch.setattr(nodes, "record_workflow_status", recorder)
    monkeypatch.setattr(nodes, "send_agent_message", sender)
    return recorder, sender


@pytest.mark.parametrize("kind,form,decision,expected", [
    ("single_select", {"choice": "cloud"}, "approve", {"kind": "single_select", "choice": "cloud"}),
    ("single_select", {"choice": "local", "custom_text": "  暂缓部署  "}, "approve",
     {"kind": "single_select", "custom_text": "暂缓部署"}),
    ("single_select", {"custom_text": "先解释两种方案"}, "approve",
     {"kind": "single_select", "custom_text": "先解释两种方案"}),
    ("approval", {}, "approve", {"kind": "approval", "decision": True}),
    ("approval", {}, "reject", {"kind": "approval", "decision": False}),
    ("form", {"customer": " 客户 A ", "requirements": "一行\n第二行", "product": "training"}, "approve",
     {"kind": "form", "values": {"customer": " 客户 A ", "requirements": "一行\n第二行", "product": "training"}}),
    ("form", {"customer": "客户 A", "product": "training"}, "approve",
     {"kind": "form", "values": {"customer": "客户 A", "product": "training"}}),
])
def test_interrupt_callback_resume_and_nonblocking_notification(
    monkeypatch, external_services, kind, form, decision, expected,
):
    recorder, sender = external_services

    async def run():
        # 模拟 Server 只有一个执行名额：通知必须等工作流归还名额。
        slot = asyncio.Lock()
        delivered = asyncio.Event()

        async def send(*args, **kwargs):
            async with slot:
                delivered.set()

        sender.side_effect = send
        question = {**INPUT, "kind": kind, "options": INPUT["options"] if kind == "single_select" else []}
        if kind == "form":
            question = FORM_INPUT
        saver = InMemorySaver()
        graph = await factory()
        graph.checkpointer = saver
        assert set(graph.nodes) == {"__start__", "ask_user"}
        first = await graph.ainvoke(question, CONFIG)
        pending, = first["__interrupt__"]
        sender.assert_not_awaited()
        recorder.assert_awaited_once()
        card = spec.build_card(pending.value)
        assert card.open_id == "ou_user"
        if kind == "single_select":
            assert card.interaction.allow_custom is True
        event = callback(pending.id, pending.value, form=form, decision=decision)
        original = deepcopy(event.payload)

        client = AsyncMock()
        client.__aenter__.return_value = client
        client.threads.get.return_value = {
            "metadata": {"workflow_name": "ask_user"}, "status": "interrupted",
            "interrupts": {"task": [{"id": pending.id, "value": pending.value}]},
        }
        monkeypatch.setattr(validation, "_get_client", Mock(return_value=client))
        update, error = AsyncMock(), AsyncMock()
        monkeypatch.setattr(handler, "update_card", update)
        monkeypatch.setattr(handler, "update_error", error)
        restored = await factory()
        restored.checkpointer = saver
        results = []

        async def resume(name, thread_id, received, *, wait=False):
            assert name == "ask_user" and thread_id == "question-thread"
            update.assert_awaited_once_with(received)
            results.append(await restored.ainvoke(Command(**spec.build_command(received)), CONFIG))

        monkeypatch.setattr(handler, "resume_workflow", resume)
        async with slot:
            await asyncio.wait_for(handler.card_handler(event), timeout=2)
            assert not delivered.is_set()
            assert results[0]["status"] == "completed"
            assert results[0]["answer"] == expected
            assert not (await restored.aget_state(CONFIG)).next
        await asyncio.wait_for(delivered.wait(), timeout=2)
        await asyncio.gather(*nodes._notification_tasks)
        assert event.payload == original
        assert recorder.await_count == 2  # 恢复不重复记录等待状态。
        error.assert_not_awaited()
        sender.assert_awaited_once()
        args, kwargs = sender.await_args
        assert args[0] == "main_agent"
        assert kwargs == {"user_id": "ou_user", "message_type": "event"}
        message = json.loads(args[1].split("\n", 1)[1])
        assert message["answer"] == expected
        assert message["thread_id"] == "question-thread"
        assert message["description"] == question["description"]
        assert message["options"] == question.get("options", [])
        if kind == "form":
            assert message["fields"] == pending.value["fields"]
            assert card.interaction.submit_label == "确认需求"
            assert "等待用户填写表单" in recorder.await_args_list[0].args[0]
            assert "用户已提交表单" in recorder.await_args_list[1].args[0]

    asyncio.run(run())


@pytest.mark.parametrize("change", [
    {"requester_open_id": "ou_other"}, {"agent_name": "other"}, {"allow_custom": False},
    {"options": []}, {"title": " "}, {"description": 1}, {"kind": "unknown"},
    {"options": [{"label": "A", "value": "x"}, {"label": "B", "value": "x"}]},
    {"options": [{"label": " ", "value": "x"}]},
    {"kind": "approval"},
])
def test_invalid_agent_input(change):
    inputs = {key: value for key, value in INPUT.items() if key != "requester_open_id"}
    with pytest.raises(ValueError):
        spec.validate_agent_input({**inputs, **change})


@pytest.mark.parametrize("answer", [
    True, {}, {"kind": "approval", "decision": True},
    {"kind": "single_select", "choice": "invented"},
    {"kind": "single_select", "custom_text": " "},
])
def test_invalid_resume_does_not_notify(external_services, answer):
    recorder, sender = external_services

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        first = await graph.ainvoke(INPUT, CONFIG)
        pending, = first["__interrupt__"]
        with pytest.raises(ValueError):
            await graph.ainvoke(Command(resume={pending.id: answer}), CONFIG)
        sender.assert_not_awaited()
        assert recorder.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("case", ["wrong_user", "stale", "empty"])
def test_invalid_callbacks_do_not_consume_question(monkeypatch, case):
    question = {**INPUT, "kind": "single_select"}
    event = callback("pending-1", question, form={"choice": "local"})
    body = event.payload["event"]
    if case == "wrong_user":
        body["operator"]["open_id"] = "ou_other"
    elif case == "empty":
        body["action"]["form_value"] = {"custom_text": " "}
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.threads.get.return_value = {
        "metadata": {"workflow_name": "ask_user"},
        "status": "idle" if case == "stale" else "interrupted",
        "interrupts": {"task": [{"id": "pending-1", "value": question}]},
    }
    monkeypatch.setattr(validation, "_get_client", Mock(return_value=client))
    update, error, resume = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(handler, "update_card", update)
    monkeypatch.setattr(handler, "update_error", error)
    monkeypatch.setattr(handler, "resume_workflow", resume)
    if case == "empty":
        asyncio.run(handler.card_handler(event))
        error.assert_awaited_once()
    else:
        with pytest.raises((PermissionError, ValueError)):
            asyncio.run(handler.card_handler(event))
        error.assert_not_awaited()
    update.assert_not_awaited()
    resume.assert_not_awaited()


def test_notification_failure_preserves_answer(external_services, caplog):
    _, sender = external_services
    sender.side_effect = RuntimeError("test notification unavailable")

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(INPUT, CONFIG)
        result = await graph.ainvoke(Command(resume={"kind": "single_select", "choice": "local"}), CONFIG)
        await asyncio.gather(*nodes._notification_tasks)
        assert result["status"] == "completed"
        assert (await graph.aget_state(CONFIG)).values["answer"] == result["answer"]

    asyncio.run(run())
    assert "用户决断通知失败" in caplog.text


@pytest.mark.parametrize("change", [
    {"fields": []},
    {"fields": [{"name": "x", "label": "X", "type": "single_select"}]},
    {"fields": [{"name": "x", "label": "X", "type": "text"}] * 2},
    {"options": [{"label": "错误层级", "value": "x"}]},
    {"submit_label": " "}, {"requester_open_id": "ou_other"},
    {"kind": "approval"}, {"kind": "single_select", "options": INPUT["options"]},
])
def test_invalid_form_agent_input(change):
    inputs = {key: value for key, value in FORM_INPUT.items() if key != "requester_open_id"}
    with pytest.raises(ValueError):
        spec.validate_agent_input({**inputs, **change})


@pytest.mark.parametrize("values", [
    None, [], {"customer": 123}, {},
    {"customer": " ", "product": "training"},
    {"customer": "客户", "product": "invented"},
    {"customer": "客户", "product": "training", "unknown": "x"},
])
def test_invalid_form_resume_does_not_notify(external_services, values):
    recorder, sender = external_services

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        first = await graph.ainvoke(FORM_INPUT, CONFIG)
        pending, = first["__interrupt__"]
        with pytest.raises(ValueError):
            await graph.ainvoke(Command(resume={pending.id: {"kind": "form", "values": values}}), CONFIG)
        sender.assert_not_awaited()
        assert recorder.await_count == 1

    asyncio.run(run())


def test_form_callback_error_then_success(monkeypatch, external_services):
    from agent_project.infra.feishu.api import CardAPI

    recorder, sender = external_services
    batch, update = AsyncMock(), AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    monkeypatch.setattr(CardAPI, "batch_update", batch)
    monkeypatch.setattr(CardAPI, "update_element", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        first = await graph.ainvoke(FORM_INPUT, CONFIG)
        pending, = first["__interrupt__"]
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.threads.get.return_value = {
            "metadata": {"workflow_name": "ask_user"}, "status": "interrupted",
            "interrupts": {"task": [{"id": pending.id, "value": pending.value}]},
        }
        monkeypatch.setattr(validation, "_get_client", Mock(return_value=client))
        results = []

        async def resume(name, thread_id, event, *, wait=False):
            results.append(await graph.ainvoke(Command(**spec.build_command(event)), CONFIG))

        monkeypatch.setattr(handler, "resume_workflow", resume)
        event = callback(pending.id, pending.value, form={"customer": "", "product": "training"})
        await handler.card_handler(event)
        assert "客户名称" in batch.await_args.args[1][0]["params"]["partial_element"]["content"]
        update.assert_not_awaited()
        sender.assert_not_awaited()
        assert (await graph.aget_state(CONFIG)).next == ("ask_user",)
        body = event.payload["event"]
        body["action"]["value"] = batch.await_args.args[1][1]["params"]["partial_element"]["behaviors"][0]["value"]
        body["action"]["form_value"]["customer"] = "客户 A"
        await handler.card_handler(event)
        await asyncio.gather(*nodes._notification_tasks)
        assert results[0]["answer"] == {"kind": "form", "values": {"customer": "客户 A", "product": "training"}}
        assert update.await_args.kwargs["sequence"] == 9
        assert "产品：训推一体机" in update.await_args.args[2]["content"]
        assert recorder.await_count == 2
        sender.assert_awaited_once()

    asyncio.run(run())
