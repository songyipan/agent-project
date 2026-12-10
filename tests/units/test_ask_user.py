"""真实单节点图和卡片回调，隔离 Server、状态记录及 Agent 通知。"""

import asyncio
import importlib
import json
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from deal_pilot.event.message.card_schema import _create_interaction_form
from deal_pilot.feishu.event import FeishuEvent
from deal_pilot.graphs.ask_user import nodes
from deal_pilot.graphs.ask_user.graph import factory
from deal_pilot.graphs.ask_user.spec import spec

handler = importlib.import_module("deal_pilot.event.card.card_handler")
validation = importlib.import_module("deal_pilot.event.card.validation")
INPUT = {
    "title": "确认部署方案",
    "description": "当前任务是部署演示环境，请选择部署位置；收到决断后继续准备方案。",
    "options": [{"label": "本地", "value": "local"}, {"label": "云端", "value": "cloud"}],
    "requester_open_id": "ou_user",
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
        decision if question.get("kind") == "approval" else "submit_choice"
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

        async def resume(name, thread_id, received):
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
        assert message["description"] == INPUT["description"]
        assert message["options"] == question["options"]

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
