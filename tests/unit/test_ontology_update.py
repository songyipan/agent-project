import asyncio
import importlib
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent_project.core.contracts.card import ApprovalInteraction
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.ontology_update import nodes
from agent_project.workflows.interactive.ontology_update.graph import factory, factory_with_trace
from agent_project.workflows.interactive.ontology_update.spec import spec


INPUT = {
    "title": "补充业务关系审核",
    "sparql": "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
    "description": "补充业务关系",
    "supervisor_open_id": "ou_supervisor",
    "fde_open_id": "ou_fde",
    "requester_open_id": "ou_requester",
}
USER_INFO = {"open_id": "ou_requester", "name": "申请人", "avatar": {"avatar_72": "https://example.com/avatar.png"}}
USERS = {
    "ou_requester": USER_INFO,
    "ou_fde": {"open_id": "ou_fde", "name": "FDE 工程师"},
    "ou_supervisor": {"open_id": "ou_supervisor", "name": "主管"},
}
CONFIG = {"configurable": {"thread_id": "ontology-update-test"}}


@pytest.fixture(autouse=True)
def notification_sender(monkeypatch):
    sender = AsyncMock()
    monkeypatch.setattr(nodes, "send_agent_message", sender)
    return sender


@pytest.fixture(autouse=True)
def status_recorder(monkeypatch):
    recorder = AsyncMock()
    monkeypatch.setattr(nodes, "record_workflow_status", recorder)
    return recorder


@pytest.fixture(autouse=True)
def user_lookup(monkeypatch):
    lookup = AsyncMock(side_effect=lambda open_id: USERS[open_id])
    monkeypatch.setattr(nodes.UserAPI, "get_user", lookup)
    return lookup


def assert_review(result, stage):
    pending, = result["__interrupt__"]
    assert pending.value == {
        "title": INPUT["title"],
        "stage": stage,
        "open_id": INPUT[f"{stage}_open_id"],
        "sparql": INPUT["sparql"],
        "description": INPUT["description"],
        "requester_open_id": INPUT["requester_open_id"],
        "requester_info": USER_INFO,
        "fde_info": USERS[INPUT["fde_open_id"]],
        "supervisor_info": USERS[INPUT["supervisor_open_id"]],
    }
    original = deepcopy(pending.value)
    card = spec.build_card(pending.value)
    assert pending.value == original
    assert card.open_id == INPUT[f"{stage}_open_id"]
    assert card.status == ("等待 FDE 审核" if stage == "fde" else "等待主管审核")
    assert all(INPUT[field] in card.content for field in ("title", "description"))
    if stage == "fde":
        assert f"```sparql\n{INPUT['sparql']}\n```" in card.content
    else:
        assert INPUT["sparql"] not in card.content
        assert "```sparql" not in card.content
    assert isinstance(card.interaction, ApprovalInteraction)
    assert card.interaction.payload == {}


def test_sequential_reviews_survive_graph_recreation(monkeypatch, user_lookup, status_recorder):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        saver = InMemorySaver()
        graph = await factory()
        graph.checkpointer = saver
        result = await graph.ainvoke(INPUT, CONFIG)
        assert_review(result, "fde")
        status_recorder.assert_awaited_once()
        message = status_recorder.await_args.args[0]
        assert "等待FDE 审核" in message
        assert "审核人：FDE 工程师" in message
        assert "OpenID：ou_fde" in message
        assert INPUT["title"] in message
        assert INPUT["description"] in message
        for role in ("requester", "fde", "supervisor"):
            assert result[f"{role}_info"] == USERS[INPUT[f"{role}_open_id"]]
        update.assert_not_awaited()

        graph = await factory()
        graph.checkpointer = saver
        result = await graph.ainvoke(Command(resume=True), CONFIG)
        assert_review(result, "supervisor")
        assert status_recorder.await_count == 3
        approved = status_recorder.await_args_list[1].args[0]
        assert "FDE 审核已通过" in approved
        assert "审核人：FDE 工程师" in approved
        assert "OpenID：ou_fde" in approved
        message = status_recorder.await_args.args[0]
        assert "等待主管审核" in message
        assert "审核人：主管" in message
        assert "OpenID：ou_supervisor" in message
        assert result["status"] == "fde_approved"
        assert result["requester_info"] == USER_INFO
        assert result["skip_self_review"] is False
        update.assert_not_awaited()

        graph = await factory()
        graph.checkpointer = saver
        result = await graph.ainvoke(Command(resume=True), CONFIG)
        assert result["status"] == "completed"
        assert status_recorder.await_count == 4
        approved = status_recorder.await_args.args[0]
        assert "主管审核已通过" in approved
        assert "审核人：主管" in approved
        assert "OpenID：ou_supervisor" in approved
        assert sum("已中断" in item.args[0] for item in status_recorder.await_args_list) == 2
        assert result["title"] == INPUT["title"]
        for role in ("requester", "fde", "supervisor"):
            assert result[f"{role}_info"] == USERS[INPUT[f"{role}_open_id"]]
        assert not result.get("__interrupt__")
        assert not (await graph.aget_state(CONFIG)).next
        update.assert_awaited_once_with(INPUT["sparql"])

    asyncio.run(run())
    assert user_lookup.await_args_list == [
        call(INPUT[f"{role}_open_id"]) for role in ("requester", "fde", "supervisor")
    ]


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
def test_rejection_stops_without_writing(monkeypatch, status_recorder, stage):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        result = await graph.ainvoke(INPUT, CONFIG)
        if stage == "supervisor":
            result = await graph.ainvoke(Command(resume=True), CONFIG)
        assert_review(result, stage)
        result = await graph.ainvoke(Command(resume=False), CONFIG)
        assert result["status"] == "rejected"
        assert not result.get("__interrupt__")
        assert not (await graph.aget_state(CONFIG)).next
        assert status_recorder.await_count == (2 if stage == "fde" else 4)
        rejected = status_recorder.await_args.args[0]
        assert ("FDE 审核已拒绝" if stage == "fde" else "主管审核已拒绝") in rejected
        assert USERS[INPUT[f"{stage}_open_id"]]["name"] in rejected
        assert INPUT[f"{stage}_open_id"] in rejected

    asyncio.run(run())
    update.assert_not_awaited()


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_card_command_resumes_target_interrupt(monkeypatch, stage, decision):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        result = await graph.ainvoke(INPUT, CONFIG)
        if stage == "supervisor":
            result = await graph.ainvoke(Command(resume=True), CONFIG)
        pending, = result["__interrupt__"]
        event = FeishuEvent("card.action.trigger", "event-1", {
            "event": {"action": {"value": {
                "kind": "approval", "decision": decision,
                "payload": {"interrupt_id": pending.id},
            }}},
        })
        sdk_command = spec.build_command(event)
        # 本地图调用使用 langgraph.types.Command；Server SDK 接收上面的字典。
        result = await graph.ainvoke(Command(resume=sdk_command["resume"]), CONFIG)
        if decision == "reject":
            assert result["status"] == "rejected"
            assert not result.get("__interrupt__")
        elif stage == "fde":
            assert_review(result, "supervisor")
        else:
            assert result["status"] == "completed"
            assert not result.get("__interrupt__")

    asyncio.run(run())
    if stage == "supervisor" and decision == "approve":
        update.assert_awaited_once_with(INPUT["sparql"])
    else:
        update.assert_not_awaited()


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
@pytest.mark.parametrize("decision", ["true", 1, {"approved": True}])
def test_non_boolean_cannot_approve(monkeypatch, status_recorder, notification_sender, stage, decision):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        result = await graph.ainvoke(INPUT, CONFIG)
        if stage == "supervisor":
            result = await graph.ainvoke(Command(resume=True), CONFIG)
        assert_review(result, stage)
        count_before = status_recorder.await_count
        notification_sender.reset_mock()
        with pytest.raises(ValueError, match="布尔值"):
            await graph.ainvoke(Command(resume=decision), CONFIG)
        assert status_recorder.await_count == count_before
        notification_sender.assert_not_awaited()

    asyncio.run(run())
    update.assert_not_awaited()


@pytest.mark.parametrize("field", list(INPUT))
@pytest.mark.parametrize("invalid", [None, "  "])
def test_required_fields_are_checked_before_review(monkeypatch, user_lookup, field, invalid):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)
    inputs = INPUT.copy()
    if invalid is None:
        del inputs[field]
    else:
        inputs[field] = invalid

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        with pytest.raises(ValueError, match=field):
            await graph.ainvoke(inputs, CONFIG)

    asyncio.run(run())
    update.assert_not_awaited()
    user_lookup.assert_not_awaited()


@pytest.mark.parametrize("skip", [None, False, True])
@pytest.mark.parametrize("same_roles", [(), ("fde",), ("supervisor",), ("fde", "supervisor")])
def test_self_review_config_applies_to_each_stage(monkeypatch, user_lookup, status_recorder, notification_sender, skip, same_roles):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)
    inputs = INPUT.copy()
    for role in same_roles:
        inputs[f"{role}_open_id"] = inputs["requester_open_id"]
    if skip is not None:
        inputs["skip_self_review"] = skip
    expected = [role for role in ("fde", "supervisor") if not (skip and role in same_roles)]

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        result = await graph.ainvoke(inputs, CONFIG)
        for role in expected:
            update.assert_not_awaited()
            pending, = result["__interrupt__"]
            assert pending.value["stage"] == role
            assert pending.value["open_id"] == inputs[f"{role}_open_id"]
            for user_role in ("requester", "fde", "supervisor"):
                assert pending.value[f"{user_role}_info"] == USERS[inputs[f"{user_role}_open_id"]]
            result = await graph.ainvoke(Command(resume=True), CONFIG)
        assert result["status"] == "completed"
        for role in ("requester", "fde", "supervisor"):
            assert result[f"{role}_info"] == USERS[inputs[f"{role}_open_id"]]
        assert not result.get("__interrupt__")

    asyncio.run(run())
    assert status_recorder.await_count == 2 * len(expected)
    recipients = []
    for role in expected:
        targets = [inputs["requester_open_id"]]
        if role == "supervisor":
            targets.insert(0, inputs["fde_open_id"])
        recipients.extend(dict.fromkeys(targets))
    assert [item.kwargs["user_id"] for item in notification_sender.await_args_list] == recipients
    update.assert_awaited_once_with(INPUT["sparql"])
    assert user_lookup.await_args_list == [
        call(inputs[f"{role}_open_id"]) for role in ("requester", "fde", "supervisor")
    ]


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("same_recipient", [False, True])
def test_review_result_notifications(monkeypatch, notification_sender, stage, approved, same_recipient):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)
    inputs = INPUT.copy()
    if same_recipient:
        inputs["fde_open_id"] = inputs["requester_open_id"]

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(inputs, CONFIG)
        notification_sender.assert_not_awaited()
        if stage == "supervisor":
            await graph.ainvoke(Command(resume=True), CONFIG)
        notification_sender.reset_mock()
        await graph.ainvoke(Command(resume=approved), CONFIG)

    asyncio.run(run())
    recipients = [inputs["requester_open_id"]]
    if stage == "supervisor" and not same_recipient:
        recipients.insert(0, inputs["fde_open_id"])
    assert [item.kwargs["user_id"] for item in notification_sender.await_args_list] == recipients
    for sent in notification_sender.await_args_list:
        assert sent.args[0] == "main_agent"
        message = sent.args[1]
        label = "FDE 审核" if stage == "fde" else "主管审核"
        assert f"{label}已{'通过' if approved else '拒绝'}" in message
        assert INPUT["title"] in message
        assert INPUT["description"] in message
        assert inputs[f"{stage}_open_id"] in message
        assert "本体更新尚未执行" not in message


def test_notification_failure_does_not_block_update_or_other_recipient(monkeypatch, notification_sender, caplog):
    error = RuntimeError("notification unavailable")
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def send(agent_name, message, *, user_id):
        if user_id == INPUT["fde_open_id"]:
            raise error

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(INPUT, CONFIG)
        await graph.ainvoke(Command(resume=True), CONFIG)
        await asyncio.gather(*nodes._notification_tasks)
        notification_sender.reset_mock()
        notification_sender.side_effect = send
        result = await graph.ainvoke(Command(resume=True), CONFIG)
        await asyncio.gather(*nodes._notification_tasks)
        assert result["status"] == "completed"
        assert not nodes._notification_tasks

    asyncio.run(run())
    update.assert_awaited_once_with(INPUT["sparql"])
    assert [item.kwargs["user_id"] for item in notification_sender.await_args_list] == [
        INPUT["fde_open_id"], INPUT["requester_open_id"],
    ]
    assert "本体更新审核结果通知失败" in caplog.text
    assert INPUT["fde_open_id"] in caplog.text
    assert "notification unavailable" in caplog.text


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
@pytest.mark.parametrize("approved", [True, False])
def test_notification_waiting_for_single_slot_does_not_block_review(monkeypatch, notification_sender, stage, approved):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        # 模拟 Server 只有一个运行名额：通知 Agent 必须等图的本轮运行退出。
        slot = asyncio.Semaphore(1)
        started = asyncio.Event()
        delivered = []

        async def send(agent_name, message, *, user_id):
            started.set()
            async with slot:
                delivered.append(user_id)

        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(INPUT, CONFIG)
        if stage == "supervisor":
            await graph.ainvoke(Command(resume=True), CONFIG)
            await asyncio.gather(*nodes._notification_tasks)
        notification_sender.side_effect = send
        async with slot:
            result = await asyncio.wait_for(graph.ainvoke(Command(resume=approved), CONFIG), timeout=2)
            await asyncio.wait_for(started.wait(), timeout=2)
            assert not delivered
            assert nodes._notification_tasks
            if not approved:
                assert result["status"] == "rejected"
            elif stage == "fde":
                assert_review(result, "supervisor")
            else:
                assert result["status"] == "completed"
        await asyncio.wait_for(asyncio.gather(*nodes._notification_tasks), timeout=2)
        expected = [INPUT["requester_open_id"]]
        if stage == "supervisor":
            expected.insert(0, INPUT["fde_open_id"])
        assert delivered == expected
        assert not nodes._notification_tasks

    asyncio.run(run())


def test_interrupt_record_failure_propagates(monkeypatch, status_recorder):
    error = RuntimeError("store unavailable")
    status_recorder.side_effect = error
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        with pytest.raises(RuntimeError) as caught:
            await graph.ainvoke(INPUT, CONFIG)
        assert caught.value is error

    asyncio.run(run())
    status_recorder.assert_awaited_once()
    update.assert_not_awaited()


@pytest.mark.parametrize("stage", ["fde", "supervisor"])
def test_approval_record_failure_prevents_next_step(monkeypatch, status_recorder, stage):
    error = RuntimeError("store unavailable")
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(INPUT, CONFIG)
        if stage == "supervisor":
            await graph.ainvoke(Command(resume=True), CONFIG)
        count_before = status_recorder.await_count
        status_recorder.side_effect = error
        with pytest.raises(RuntimeError) as caught:
            await graph.ainvoke(Command(resume=True), CONFIG)
        assert caught.value is error
        assert status_recorder.await_count == count_before + 1
        snapshot = await graph.aget_state(CONFIG)
        assert snapshot.values["status"] == ("initialized" if stage == "fde" else "fde_approved")

    asyncio.run(run())
    assert "已通过" in status_recorder.await_args.args[0]
    update.assert_not_awaited()


def test_missing_reviewer_name_does_not_block_interrupt(user_lookup, status_recorder):
    user_lookup.side_effect = lambda open_id: {"open_id": open_id}

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        result = await graph.ainvoke(INPUT, CONFIG)
        assert result["__interrupt__"][0].value["stage"] == "fde"

    asyncio.run(run())
    message = status_recorder.await_args.args[0]
    assert "审核人：未提供姓名" in message
    assert "OpenID：ou_fde" in message


@pytest.mark.parametrize("decision", ["true", 1, None])
def test_invalid_skip_config_fails_before_lookup(monkeypatch, user_lookup, decision):
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        with pytest.raises(ValueError, match="skip_self_review"):
            await graph.ainvoke({**INPUT, "skip_self_review": decision}, CONFIG)

    asyncio.run(run())
    user_lookup.assert_not_awaited()
    update.assert_not_awaited()


@pytest.mark.parametrize("failed_role", ["requester", "fde", "supervisor"])
def test_lookup_failure_prevents_reviews_and_execution(monkeypatch, user_lookup, failed_role):
    error = RuntimeError("user lookup failed")

    def lookup(open_id):
        if open_id == INPUT[f"{failed_role}_open_id"]:
            raise error
        return USERS[open_id]

    user_lookup.side_effect = lookup
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        with pytest.raises(RuntimeError) as caught:
            await graph.ainvoke({**INPUT, "skip_self_review": True}, CONFIG)
        assert caught.value is error
        snapshot = await graph.aget_state(CONFIG)
        assert all(f"{role}_info" not in snapshot.values for role in ("requester", "fde", "supervisor"))
        assert snapshot.next == ("initialize",)

    asyncio.run(run())
    update.assert_not_awaited()


def test_database_failure_propagates_without_completion(monkeypatch):
    error = RuntimeError("database unavailable")
    update = AsyncMock(side_effect=error)
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        graph = await factory()
        graph.checkpointer = InMemorySaver()
        await graph.ainvoke(INPUT, CONFIG)
        await graph.ainvoke(Command(resume=True), CONFIG)
        with pytest.raises(RuntimeError) as caught:
            await graph.ainvoke(Command(resume=True), CONFIG)
        assert caught.value is error
        assert (await graph.aget_state(CONFIG)).values["status"] == "supervisor_approved"

    asyncio.run(run())
    update.assert_awaited_once_with(INPUT["sparql"])


def test_service_entry_traces_initial_run_and_both_resumes(monkeypatch):
    wrapper = importlib.import_module("agent_project.infra.observability.trace_wrapper")
    handlers = []

    class RecordingHandler(BaseCallbackHandler):
        def __init__(self, **kwargs):
            self.metadata = []
            handlers.append(self)

        def on_chain_start(self, serialized, inputs, *, run_id, **kwargs):
            self.metadata.append(kwargs.get("metadata", {}))

    monkeypatch.setattr(wrapper, "CallbackHandler", RecordingHandler)
    monkeypatch.setattr(wrapper, "get_thread_id", lambda: "ontology-update-test")
    update = AsyncMock()
    monkeypatch.setattr(nodes, "execute_sparql_update", update)

    async def run():
        saver = InMemorySaver()
        runtime = SimpleNamespace(user=SimpleNamespace(identity="requester"))
        for inputs in (INPUT, Command(resume=True), Command(resume=True)):
            async with factory_with_trace(CONFIG, runtime) as graph:
                # 本地测试模拟 Server 为每次工厂结果注入共享 checkpointer。
                graph.checkpointer = saver
                result = await graph.ainvoke(inputs, CONFIG)
        assert result["status"] == "completed"

    asyncio.run(run())
    assert len(handlers) == 3
    for handler in handlers:
        assert handler.metadata
        assert all(item["langfuse_user_id"] == "requester" for item in handler.metadata)
        assert all(item["langfuse_session_id"] == "ontology-update-test" for item in handler.metadata)
    update.assert_awaited_once_with(INPUT["sparql"])
    config = json.loads((Path(__file__).parents[2] / "langgraph.json").read_text())
    assert config["graphs"]["ontology_update"] == "agent_project.workflows.interactive.ontology_update.graph:factory_with_trace"
