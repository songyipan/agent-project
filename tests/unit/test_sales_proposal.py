"""真实本地图、Deep Agents 假模型与内存检查点；所有外部服务隔离。"""

import asyncio
import importlib
import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Annotated, NotRequired
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
from deepagents import DeepAgentState
from langchain.agents.middleware import AgentMiddleware, TodoListMiddleware
from langchain.agents.middleware.types import PrivateStateAttr
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from agent_project.agents.delivery_agent import DeliveryAgentFactory
from agent_project.agents.proposal_info_agent import ProposalInfoAgentFactory
from agent_project.infra.nacos.nacos_schemas import AgentSpec, WorkflowConfig
from agent_project.core.contracts.card import _create_interaction_form
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.sales_proposal import (
    ask_information, collect_information, generate_proposal, notify_result, spec,
)
from agent_project.workflows.interactive.sales_proposal.graph import factory
from agent_project.core.context import get_user_id
from test_proposal_info_agent_factory import ToolModel, message, response

factories = importlib.import_module("agent_project.agents.base.agent_factory")
validation = importlib.import_module("agent_project.interfaces.feishu.card.validation")
INPUT = {
    **response(False).proposal.customer.model_dump(mode="json"),
    "supervisor_open_id": "ou_supervisor", "sales_owner_open_id": "ou_owner",
}
CONFIG = {"configurable": {"thread_id": "proposal-test", "langgraph_auth_user_id": "shared_workflow"}}
PDF = {
    "status": "completed", "answer": "报价 PDF 已生成并部署。", "gaps": [],
    "artifacts": [{"name": "报价 PDF", "sandbox_path": "/root/workspace/proposal-test/quote.pdf",
                   "url": "https://artifacts.test/owner/proposal-test/quote.pdf", "version": "V1"}],
}
OWNER_ANSWER = {"kind": "form", "values": {"scope_tradeoffs": "分期部署", "peak_concurrency": "8"}}
SUPERVISOR_ANSWER = {"kind": "form", "values": {"payment_terms": "staged"}}


@pytest.fixture(autouse=True)
def external_services(monkeypatch):
    recorder, sender = AsyncMock(), AsyncMock()
    for module in (collect_information, generate_proposal, notify_result):
        monkeypatch.setattr(module, "record_workflow_status", recorder)
    monkeypatch.setattr(notify_result, "send_agent_message", sender)
    monkeypatch.setattr(factories, "get_agent_spec", AsyncMock(side_effect=lambda name: AgentSpec(name=name)))
    return recorder, sender


def fake_agents(monkeypatch, *, rounds=1, delivery=None, info_results=None, delivery_results=None):
    """保留真实 Deep Agents 消息/工具状态通道，仅替换模型与配置。"""
    info_factory, delivery_factory = ProposalInfoAgentFactory(), DeliveryAgentFactory()
    todos = [{"content": "确认销售报价条件", "status": "in_progress"}]
    info_model = ToolModel(responses=[
        AIMessage(content="", tool_calls=[{"id": "todos-1", "name": "write_todos", "args": {"todos": todos}}]),
        *[message(result.model_dump(mode="json"), f"result-{i}") for i, result in enumerate(
            info_results if info_results is not None else [response(True)] * rounds + [response(False)]
        )],
    ])
    delivery_model = ToolModel(responses=[AIMessage(content="", tool_calls=[{
        "id": f"pdf-{index}", "name": "DeliveryResponse", "args": result,
    }]) for index, result in enumerate(delivery_results or [delivery or deepcopy(PDF)])])
    monkeypatch.setattr(info_factory, "_get_model", lambda: info_model)
    monkeypatch.setattr(delivery_factory, "_get_model", lambda: delivery_model)
    inputs, identities = [], []

    class HistoryState(DeepAgentState):
        _test_history: NotRequired[Annotated[int, PrivateStateAttr]]

    class HistoryMiddleware(AgentMiddleware):
        state_schema = HistoryState

        async def abefore_agent(self, state, runtime):
            inputs.append(deepcopy(state))
            identities.append(get_user_id())
            return {"_test_history": state.get("_test_history", 0) + 1}

    monkeypatch.setattr(info_factory, "get_business_middlewares", lambda: [TodoListMiddleware(), HistoryMiddleware()])

    async def create_info_agent(**kwargs):
        return await info_factory.factory(**kwargs)

    async def create_delivery_agent():
        agent = await delivery_factory.factory()

        async def invoke(value, config):
            identities.append(get_user_id())
            return await agent.ainvoke(value, config)

        return RunnableLambda(invoke)

    monkeypatch.setattr(collect_information, "factory", AsyncMock(side_effect=create_info_agent))
    monkeypatch.setattr(generate_proposal, "factory", AsyncMock(side_effect=create_delivery_agent))
    return inputs, identities, todos


async def restored_graph(saver):
    graph = await factory()
    graph.checkpointer = saver
    return graph


@pytest.mark.parametrize("rounds", [0, 2])
def test_complete_loop_survives_factory_rebuild_and_notifies_both(monkeypatch, external_services, rounds):
    recorder, sender = external_services
    inputs, identities, todos = fake_agents(monkeypatch, rounds=rounds)

    async def run():
        saver = InMemorySaver()
        graph = await restored_graph(saver)
        result = await graph.ainvoke(INPUT, CONFIG)
        for index in range(rounds):
            assert len(inputs) == index + 1
            pending_by_user = {item.value["open_id"]: item for item in result["__interrupt__"]}
            assert set(pending_by_user) == {"ou_owner", "ou_supervisor"}
            # 故意先交主管答复，验证按中断 ID 配对且未收齐时不会调用信息 Agent。
            for position, (open_id, answer) in enumerate((("ou_supervisor", SUPERVISOR_ANSWER), ("ou_owner", OWNER_ANSWER))):
                pending = pending_by_user[open_id]
                assert spec.build_card(pending.value).open_id == open_id
                generate_proposal.factory.assert_not_awaited()
                sender.assert_not_awaited()
                graph = await restored_graph(saver)
                result = await graph.ainvoke(Command(resume={pending.id: answer}), CONFIG)
                if position == 0:
                    assert len(inputs) == index + 1
                    assert {item.value["open_id"] for item in result["__interrupt__"]} == {"ou_owner"}
        await asyncio.gather(*notify_result._notification_tasks)
        assert result["status"] == "completed"
        assert not result.get("__interrupt__")
        assert not (await graph.aget_state(CONFIG)).next
        assert result["info_response"]["questions"] == []
        assert result["delivery_response"] == PDF
        assert "info_agent_state" not in result  # 输出不暴露完整 Agent 历史。
        json.dumps(result, ensure_ascii=False)
        assert len(inputs) == rounds + 1
        for index, previous in enumerate(inputs[1:], start=1):
            assert previous["_test_history"] == index
            assert previous["todos"] == todos
            assert any(isinstance(m, ToolMessage) and m.tool_call_id == "todos-1" for m in previous["messages"])
            assert sum(isinstance(m, HumanMessage) for m in previous["messages"]) == index + 1
            feedback = json.loads(previous["messages"][-1].content.split("\n", 1)[1])
            feedback.sort(key=lambda item: item["open_id"])
            assert [item["open_id"] for item in feedback] == ["ou_owner", "ou_supervisor"]
            assert feedback[0]["values"] == OWNER_ANSWER["values"]
            assert feedback[1]["values"] == SUPERVISOR_ANSWER["values"]
            assert feedback[1]["questions"][0]["fields"][0]["options"]
        assert identities == ["ou_owner"] * (rounds + 2)

    asyncio.run(run())
    assert [call.kwargs["user_id"] for call in sender.await_args_list] == ["ou_owner", "ou_supervisor"]
    for call in sender.await_args_list:
        assert call.args[0] == "main_agent"
        assert call.kwargs["message_type"] == "event"
        assert PDF["artifacts"][0]["url"] in call.args[1]
        assert "无需审批" in call.args[1]
    assert sum("本轮报价信息表单已收齐" in call.args[0] for call in recorder.await_args_list) == rounds


@pytest.mark.parametrize("answer", [
    True, {"kind": "approval", "decision": True}, {"kind": "form", "values": {}},
    {"kind": "form", "values": {**OWNER_ANSWER["values"], "invented": "value"}},
])
def test_invalid_answer_never_runs_delivery(monkeypatch, external_services, answer):
    fake_agents(monkeypatch)

    async def run():
        graph = await restored_graph(InMemorySaver())
        first = await graph.ainvoke(INPUT, CONFIG)
        pending = next(item for item in first["__interrupt__"] if item.value["open_id"] == "ou_owner")
        with pytest.raises(ValueError):
            await graph.ainvoke(Command(resume={pending.id: answer}), CONFIG)
        generate_proposal.factory.assert_not_awaited()
        external_services[1].assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["blocked", "partial", "no_artifacts", "no_url", "html", "gaps"])
def test_generation_gaps_return_to_information_agent_until_resolved(monkeypatch, external_services, case):
    delivery = deepcopy(PDF)
    if case in ("blocked", "partial"):
        delivery["status"] = case
    elif case == "no_artifacts":
        delivery["artifacts"] = []
    elif case == "no_url":
        delivery["artifacts"][0]["url"] = None
    elif case == "html":
        delivery["artifacts"][0]["sandbox_path"] = "/root/quote.html"
    else:
        delivery["gaps"] = ["版式检查尚未完成"]
    inputs, _, _ = fake_agents(
        monkeypatch, info_results=[response(False), response(True), response(False)],
        delivery_results=[delivery, PDF],
    )

    async def run():
        graph = await restored_graph(InMemorySaver())
        result = await graph.ainvoke(INPUT, CONFIG)
        assert len(result["__interrupt__"]) == 2
        assert "delivery_response" not in result
        assert "gaps" not in result
        assert "generation_feedback" not in result
        assert len(inputs) == 2
        feedback = json.loads(inputs[1]["messages"][-1].content.split("\n", 1)[1])
        assert feedback["delivery_response"] == delivery
        assert feedback["gaps"]
        external_services[1].assert_not_awaited()
        result = await graph.ainvoke(Command(resume={
            item.id: OWNER_ANSWER if item.value["open_id"] == "ou_owner" else SUPERVISOR_ANSWER
            for item in result["__interrupt__"]
        }), CONFIG)
        assert result["status"] == "completed"
        assert result["delivery_response"] == PDF
        assert generate_proposal.factory.await_count == 2
        await asyncio.gather(*notify_result._notification_tasks)

    asyncio.run(run())
    assert all("已完成 PDF" in call.args[1] for call in external_services[1].await_args_list)


def test_notifications_do_not_wait_for_server_slot_and_deduplicate(monkeypatch, external_services):
    fake_agents(monkeypatch, rounds=0)
    sender = external_services[1]

    async def run():
        slot = asyncio.Lock()
        delivered = []

        async def send(*args, **kwargs):
            async with slot:
                delivered.append(kwargs["user_id"])

        sender.side_effect = send
        graph = await restored_graph(InMemorySaver())
        async with slot:
            result = await asyncio.wait_for(graph.ainvoke({**INPUT, "supervisor_open_id": "ou_owner"}, CONFIG), 5)
            assert result["status"] == "completed"
            assert result["notifications_scheduled"] == ["ou_owner"]
            assert not delivered
        await asyncio.gather(*notify_result._notification_tasks)
        assert delivered == ["ou_owner"]

    asyncio.run(run())


def test_notification_failure_is_isolated(monkeypatch, external_services, caplog):
    fake_agents(monkeypatch, rounds=0)
    delivered = []

    async def send(*args, **kwargs):
        if kwargs["user_id"] == "ou_owner":
            raise RuntimeError("notification unavailable")
        delivered.append(kwargs["user_id"])

    external_services[1].side_effect = send

    async def run():
        graph = await restored_graph(InMemorySaver())
        result = await graph.ainvoke(INPUT, CONFIG)
        assert result["status"] == "completed"
        await asyncio.gather(*notify_result._notification_tasks)
        assert not notify_result._notification_tasks

    asyncio.run(run())
    assert delivered == ["ou_supervisor"]
    assert "销售报价结果通知失败" in caplog.text


def test_cross_user_sandbox_is_rejected_before_agent_creation(monkeypatch):
    fake_agents(monkeypatch)

    async def run():
        graph = await restored_graph(InMemorySaver())
        config = {"configurable": {"thread_id": "spoof", "langgraph_auth_user_id": "ou_attacker"}}
        with pytest.raises(PermissionError):
            await graph.ainvoke(INPUT, config)
        collect_information.factory.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("module", [collect_information, generate_proposal])
def test_agent_failure_propagates_without_completion(monkeypatch, external_services, module):
    fake_agents(monkeypatch, rounds=0)
    error = RuntimeError("model service unavailable")
    monkeypatch.setattr(module, "factory", AsyncMock(side_effect=error))

    async def run():
        graph = await restored_graph(InMemorySaver())
        with pytest.raises(RuntimeError) as caught:
            await graph.ainvoke(INPUT, CONFIG)
        assert caught.value is error
        assert (await graph.aget_state(CONFIG)).values.get("status") != "completed"

    asyncio.run(run())
    external_services[1].assert_not_awaited()


def callback(pending):
    interaction = spec.build_card(pending.value).interaction
    interaction.payload = {"workflow_name": "sales_proposal", "thread_id": "proposal-test", "interrupt_id": pending.id}
    elements = _create_interaction_form(interaction, update_sequence=8)["elements"]
    button = next(item for item in elements if item.get("name") == "submit_form")
    return FeishuEvent("card.action.trigger", "event-1", {"event": {
        "operator": {"open_id": "ou_owner"},
        "action": {"value": button["behaviors"][0]["value"], "form_value": deepcopy(OWNER_ANSWER["values"])},
    }})


@pytest.mark.parametrize("change", [None, "wrong_user", "stale", "tampered_fields"])
def test_form_callback_uses_pending_definition_and_operator(monkeypatch, change):
    fake_agents(monkeypatch)

    async def run():
        graph = await restored_graph(InMemorySaver())
        result = await graph.ainvoke(INPUT, CONFIG)
        pending = next(item for item in result["__interrupt__"] if item.value["open_id"] == "ou_owner")
        event = callback(pending)
        if change == "wrong_user":
            event.payload["event"]["operator"]["open_id"] = "ou_supervisor"
        if change == "tampered_fields":
            event.payload["event"]["action"]["value"]["fields"][0]["required"] = False

        class Client:
            threads = SimpleNamespace(get=AsyncMock(return_value={
                "metadata": {"workflow_name": "sales_proposal"}, "status": "interrupted",
                "interrupts": {} if change == "stale" else {"task": [{"id": pending.id, "value": pending.value}]},
            }))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

        monkeypatch.setattr(validation, "_get_client", Client)
        if change:
            with pytest.raises((ValueError, PermissionError)):
                await validation.validate_callback(event)
        else:
            assert await validation.validate_callback(event) is None
            original = deepcopy(event.payload)
            next_result = await graph.ainvoke(Command(**spec.build_command(event)), CONFIG)
            assert next_result["__interrupt__"][0].value["open_id"] == "ou_supervisor"
            assert event.payload == original

    asyncio.run(run())


@pytest.mark.parametrize("config", [
    {},
    {"sales_proposal": {}},
    {"sales_proposal": {"supervisor_open_id": ""}},
    {"sales_proposal": {"supervisor_open_id": " \t\n"}},
])
def test_missing_supervisor_falls_back_to_authenticated_owner(monkeypatch, config):
    business = {key: INPUT[key] for key in spec.CUSTOMER_FIELDS}
    original = deepcopy(business)
    monkeypatch.setattr(spec, "get_user_id", lambda: "ou_owner")
    monkeypatch.setattr(spec, "get_config", AsyncMock(return_value=WorkflowConfig.model_validate(config)))
    converted = asyncio.run(spec.convert_agent_input(business))
    spec.validate_input(converted)
    assert converted == {**business, "sales_owner_open_id": "ou_owner", "supervisor_open_id": "ou_owner"}
    assert spec.get_related_open_ids(converted) == ["ou_owner"]
    assert business == original


@pytest.mark.parametrize("supervisor", ["ou with spaces", " ou_supervisor", "ou_supervisor\n"])
def test_invalid_supervisor_is_configuration_error(monkeypatch, supervisor):
    monkeypatch.setattr(spec, "get_user_id", lambda: "ou_owner")
    monkeypatch.setattr(spec, "get_config", AsyncMock(return_value=WorkflowConfig.model_validate({
        "sales_proposal": {"supervisor_open_id": supervisor},
    })))
    with pytest.raises(RuntimeError, match="supervisor_open_id"):
        asyncio.run(spec.convert_agent_input({key: INPUT[key] for key in spec.CUSTOMER_FIELDS}))


def test_agent_input_conversion_and_schema_compatibility(monkeypatch):
    business = {key: INPUT[key] for key in spec.CUSTOMER_FIELDS}
    original = deepcopy(business)
    monkeypatch.setattr(spec, "get_user_id", lambda: "ou_owner")
    fetch = AsyncMock(return_value=WorkflowConfig.model_validate({"sales_proposal": {"supervisor_open_id": "ou_supervisor"}}))
    monkeypatch.setattr(spec, "get_config", fetch)
    spec.validate_agent_input(business)
    converted = asyncio.run(spec.convert_agent_input(business))
    spec.validate_input(converted)
    assert converted == INPUT
    assert business == original
    assert spec.get_related_open_ids(converted) == ["ou_owner", "ou_supervisor"]
    assert WorkflowConfig.model_validate({"ontology_update": {}}).sales_proposal.supervisor_open_id == ""
    assert set(type(WorkflowConfig().sales_proposal).model_fields) == {"supervisor_open_id"}
    fetch.assert_awaited_once_with("workflow_config", WorkflowConfig)


@pytest.mark.parametrize("field", ["sales_owner_open_id", "supervisor_open_id", "info_agent_state", "status"])
def test_model_cannot_supply_internal_fields(field):
    with pytest.raises(ValueError, match=field):
        spec.validate_agent_input({**{key: INPUT[key] for key in spec.CUSTOMER_FIELDS}, field: "invented"})


@pytest.mark.parametrize("field", list(INPUT))
def test_required_input_is_checked_before_model(monkeypatch, field):
    fake_agents(monkeypatch)

    async def run():
        graph = await restored_graph(InMemorySaver())
        with pytest.raises(ValueError, match=field):
            await graph.ainvoke({**INPUT, field: " "}, CONFIG)
        collect_information.factory.assert_not_awaited()

    asyncio.run(run())


def test_remote_validation_error_is_not_model_input_error(monkeypatch):
    monkeypatch.setattr(spec, "get_user_id", lambda: "ou_owner")
    with pytest.raises(ValidationError) as caught:
        WorkflowConfig.model_validate({"sales_proposal": {"supervisor_open_id": []}})
    monkeypatch.setattr(spec, "get_config", AsyncMock(side_effect=caught.value))
    with pytest.raises(RuntimeError) as converted:
        asyncio.run(spec.convert_agent_input({key: INPUT[key] for key in spec.CUSTOMER_FIELDS}))
    assert converted.value.__cause__ is caught.value


def test_separate_workflow_threads_do_not_share_information_state(monkeypatch):
    inputs, _, _ = fake_agents(monkeypatch, rounds=2)

    async def run():
        saver = InMemorySaver()
        for thread_id in ("proposal-one", "proposal-two"):
            graph = await restored_graph(saver)
            result = await graph.ainvoke(INPUT, {
                "configurable": {**CONFIG["configurable"], "thread_id": thread_id},
            })
            assert len(result["__interrupt__"]) == 2
        assert len(inputs) == 2
        assert all(not state.get("_test_history") for state in inputs)
        assert all(len(state["messages"]) == 1 for state in inputs)

    asyncio.run(run())


def test_registered_tool_converts_sales_input_before_starting(monkeypatch):
    from agent_project.agents.tools.workflow import run_workflow
    from agent_project.domains.workflow_engine import service

    business = {key: INPUT[key] for key in spec.CUSTOMER_FIELDS}
    monkeypatch.setattr(spec, "get_config", AsyncMock(return_value=WorkflowConfig.model_validate({
        "sales_proposal": {"supervisor_open_id": "ou_supervisor"},
    })))
    starter = AsyncMock(return_value="new-proposal-thread")
    monkeypatch.setattr(service, "run_workflow", starter)
    result = asyncio.run(run_workflow.ainvoke(
        {"workflow_name": "sales_proposal", "input": business},
        {"configurable": {"langgraph_auth_user_id": "ou_owner"}},
    ))
    starter.assert_awaited_once_with("sales_proposal", INPUT)
    assert result["thread_id"] == "new-proposal-thread"


@pytest.mark.parametrize("person_count", [3, 5])
def test_dynamic_fanout_waits_for_every_recipient(monkeypatch, person_count):
    from agent_project.workflows.interactive.sales_proposal import route_questions

    inputs, _, _ = fake_agents(monkeypatch)
    supervisors = [f"ou_supervisor_{index}" for index in range(person_count - 1)]
    monkeypatch.setattr(route_questions, "get_role_open_ids", lambda state: {
        "sales_owner": ["ou_owner"], "sales_supervisor": supervisors,
    })

    async def run():
        saver = InMemorySaver()
        graph = await restored_graph(saver)
        result = await graph.ainvoke(INPUT, CONFIG)
        pending = list(reversed(result["__interrupt__"]))
        assert len(pending) == person_count
        assert len({item.id for item in pending}) == person_count
        for index, item in enumerate(pending):
            graph = await restored_graph(saver)
            result = await graph.ainvoke(Command(resume={
                item.id: OWNER_ANSWER if item.value["open_id"] == "ou_owner" else SUPERVISOR_ANSWER,
            }), CONFIG)
            if index < person_count - 1:
                assert len(inputs) == 1
                assert len(result["__interrupt__"]) == person_count - index - 1
                generate_proposal.factory.assert_not_awaited()
        assert result["status"] == "completed"
        feedback = json.loads(inputs[1]["messages"][-1].content.split("\n", 1)[1])
        assert {item["open_id"] for item in feedback} == {"ou_owner", *supervisors}
        await asyncio.gather(*notify_result._notification_tasks)

    asyncio.run(run())


def test_same_person_gets_one_form_for_both_roles(monkeypatch):
    fake_agents(monkeypatch)

    async def run():
        graph = await restored_graph(InMemorySaver())
        result = await graph.ainvoke({**INPUT, "supervisor_open_id": "ou_owner"}, CONFIG)
        pending, = result["__interrupt__"]
        assert {field["name"] for field in pending.value["fields"]} == {
            "scope_tradeoffs", "peak_concurrency", "payment_terms",
        }
        result = await graph.ainvoke(Command(resume={pending.id: {"kind": "form", "values": {
            **OWNER_ANSWER["values"], **SUPERVISOR_ANSWER["values"],
        }}}), CONFIG)
        assert result["status"] == "completed"
        await asyncio.gather(*notify_result._notification_tasks)

    asyncio.run(run())


def test_simultaneous_callbacks_are_serialized_without_losing_an_answer(monkeypatch):
    from agent_project.domains.workflow_engine import service
    handler = importlib.import_module("agent_project.interfaces.feishu.card.card_handler")
    inputs, _, _ = fake_agents(monkeypatch)
    update = AsyncMock()
    monkeypatch.setattr(handler, "update_card", update)
    monkeypatch.setattr(service, "record_workflow_status", AsyncMock())
    # 初次发卡已有记录；部分恢复返回剩余中断时不应再创建卡片。
    monkeypatch.setattr(service, "get_sent_card", AsyncMock(return_value="already-sent"))
    create_card = AsyncMock(side_effect=AssertionError("不应重复发卡"))
    monkeypatch.setattr(service.Card, "create", create_card)

    async def run():
        graph = await restored_graph(InMemorySaver())
        first = await graph.ainvoke(INPUT, CONFIG)
        active = False
        run_count = 0

        class Client:
            def __init__(self):
                self.threads = SimpleNamespace(get=self.get_thread)
                self.runs = SimpleNamespace(wait=self.wait)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get_thread(self, thread_id):
                snapshot = await graph.aget_state(CONFIG)
                return {
                    "metadata": {"workflow_name": "sales_proposal"},
                    "status": "busy" if active else ("interrupted" if snapshot.interrupts else "idle"),
                    "interrupts": {"tasks": [{"id": item.id, "value": item.value} for item in snapshot.interrupts]},
                }

            async def wait(self, thread_id, name, **kwargs):
                nonlocal active, run_count
                assert not active
                active = True
                run_count += 1
                try:
                    await asyncio.sleep(0.01)
                    result = await graph.ainvoke(Command(**kwargs["command"]), CONFIG)
                    if result.get("__interrupt__"):
                        result["__interrupt__"] = [{"id": item.id, "value": item.value} for item in result["__interrupt__"]]
                    return result
                finally:
                    active = False

        monkeypatch.setattr(service, "_get_client", Client)
        monkeypatch.setattr(validation, "_get_client", Client)
        events = []
        for pending in first["__interrupt__"]:
            event = callback(pending)
            event.payload["event"]["operator"]["open_id"] = pending.value["open_id"]
            if pending.value["open_id"] == "ou_supervisor":
                event.payload["event"]["action"]["form_value"] = SUPERVISOR_ANSWER["values"]
            events.append(event)
        await asyncio.wait_for(asyncio.gather(*(handler.card_handler(event) for event in reversed(events))), 5)
        assert run_count == 2
        assert len(inputs) == 2
        assert (await graph.aget_state(CONFIG)).values["status"] == "completed"
        assert update.await_count == 2
        create_card.assert_not_awaited()
        await asyncio.gather(*notify_result._notification_tasks)
        with pytest.raises(ValueError, match="没有待处理"):
            await handler.card_handler(events[0])
        assert update.await_count == 2

    asyncio.run(run())
