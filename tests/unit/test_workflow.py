import asyncio
import importlib
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from langgraph_sdk.client import LangGraphClient
from pydantic import SecretStr, ValidationError

from agent_project.core.contracts.card import CONTENT_ID, STATUS_ID, FormField, FormInteraction, SelectOption, SingleSelectInteraction
from agent_project.infra.feishu.api import Card, CardAPI
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.ontology_update.spec import build_card, build_command, convert_agent_input, get_related_open_ids, spec, validate_agent_input, validate_input
from agent_project.domains.workflow_engine.registry import WORKFLOWS, WorkflowName
from agent_project.domains.workflow_engine.service import resume_workflow, run_workflow
from agent_project.domains.workflow_engine.spec import WorkflowCardConfig, WorkflowSpec
from agent_project.core.security.agent_token import verify_agent_token

workflow_module = importlib.import_module("agent_project.domains.workflow_engine.service")


INPUT = {
    "title": "补充业务关系审核",
    "sparql": "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
    "description": "补充业务关系",
    "supervisor_open_id": "ou_supervisor",
    "fde_open_id": "ou_fde",
    "requester_open_id": "ou_requester",
}
INTERRUPT = {
    "id": "review-1",
    "value": {**INPUT, "stage": "fde", "open_id": "ou_fde"},
}


def review_event(decision: str = "reject") -> FeishuEvent:
    return FeishuEvent("card.action.trigger", "event-1", {
        "event": {"action": {"value": {
            "kind": "approval", "decision": decision, "payload": {"interrupt_id": "review-1"},
        }}},
    })


@pytest.fixture(autouse=True)
def status_recorder(monkeypatch):
    recorder = AsyncMock()
    monkeypatch.setattr(workflow_module, "record_workflow_status", recorder)
    return recorder


@pytest.fixture(autouse=True)
def sent_cards(monkeypatch):
    cards = {}

    async def read(thread_id, interrupt_id):
        return cards.get((thread_id, interrupt_id))

    async def write(thread_id, interrupt_id, card_id):
        cards[thread_id, interrupt_id] = card_id

    monkeypatch.setattr(workflow_module, "get_sent_card", AsyncMock(side_effect=read))
    monkeypatch.setattr(workflow_module, "record_sent_card", AsyncMock(side_effect=write))
    return cards


@pytest.fixture(autouse=True)
def card_api(monkeypatch):
    """保留真实 Card 和表单生成逻辑，只替换飞书网络接口。"""
    api = Mock()
    for name in ("create", "send_card", "patch_element", "update_settings", "add_elements", "id_from_message", "update_element"):
        method = AsyncMock()
        api.attach_mock(method, name)
        monkeypatch.setattr(CardAPI, name, method)
    api.create.side_effect = [f"card-{i}" for i in range(1, 10)]
    api.send_card.return_value = "message-1"
    api.id_from_message.return_value = "original-card"
    return api


@pytest.fixture(autouse=True)
def client_setup(monkeypatch):
    monkeypatch.setattr(workflow_module.agent_settings, "server_url", "http://workflow.test")
    monkeypatch.setattr(workflow_module.agent_settings, "token_secret", SecretStr("workflow-test-secret-" * 3))
    clients = []
    server = SimpleNamespace(
        requests=[], result={"status": "completed"}, thread_status=200,
        wait_handler=None, thread_count=0,
    )

    async def handle(request):
        scheme, token = request.headers["Authorization"].split(" ", 1)
        assert scheme == "Bearer"
        assert verify_agent_token(token) == "shared_workflow"
        server.requests.append(request)
        if request.method == "GET" and request.url.path == "/threads/existing-thread":
            return httpx.Response(200, json={
                "metadata": {"workflow_name": "ontology_update"}, "status": "interrupted",
                "interrupts": {"task-1": [INTERRUPT]},
            })
        assert request.method == "POST"
        if request.url.path == "/threads":
            server.thread_count += 1
            return httpx.Response(server.thread_status, json={
                "thread_id": f"thread-{server.thread_count}",
            })
        if request.url.path.endswith("/runs/wait"):
            if server.wait_handler is not None:
                return await server.wait_handler(request)
            return httpx.Response(200, json=server.result)
        pytest.fail(f"不应请求此路径：{request.url.path}")

    def create_client(**kwargs):
        client = httpx.AsyncClient(
            base_url=kwargs["url"], headers=kwargs["headers"],
            transport=httpx.MockTransport(handle),
        )
        clients.append(client)
        return LangGraphClient(client)

    factory = Mock(side_effect=create_client)
    factory.server = server
    monkeypatch.setattr(workflow_module, "get_client", factory)
    return factory, clients


def test_registry_matches_names_and_server_entries():
    config = json.loads((Path(__file__).parents[2] / "langgraph.json").read_text())
    assert set(WORKFLOWS) == set(get_args(WorkflowName.__value__))
    for name in WORKFLOWS:
        assert name in config["graphs"]
    assert WORKFLOWS["ontology_update"] is spec


def test_spec_requires_callable_validator():
    with pytest.raises(ValidationError, match="validate_input"):
        WorkflowSpec(get_title_and_description=spec.get_title_and_description, get_related_open_ids=get_related_open_ids, convert_agent_input=convert_agent_input, validate_agent_input=validate_agent_input, validate_input=None, build_card=build_card, build_command=build_command)


@pytest.mark.parametrize("kwargs", [{}, {"validate_agent_input": None}])
def test_spec_requires_agent_input_validator(kwargs):
    with pytest.raises(ValidationError, match="validate_agent_input"):
        WorkflowSpec(
            get_title_and_description=spec.get_title_and_description,
            get_related_open_ids=get_related_open_ids,
            convert_agent_input=convert_agent_input,
            validate_input=validate_input, build_card=build_card,
            build_command=build_command, **kwargs,
        )


def test_agent_input_accepts_only_business_fields_without_mutation():
    inputs = {
        "title": "本体更新流程测试",
        "description": "测试用户信息初始化和审核卡片发送，不修改数据库数据。",
        "sparql": "INSERT DATA {}",
    }
    original = deepcopy(inputs)
    assert spec.validate_agent_input(inputs) is None
    assert inputs == original
    # Agent 输入通过不代表满足完整工作流输入要求。
    with pytest.raises(ValueError, match="supervisor_open_id"):
        spec.validate_input(inputs)


@pytest.mark.parametrize("kwargs", [{}, {"convert_agent_input": None}])
def test_spec_requires_input_converter(kwargs):
    with pytest.raises(ValidationError, match="convert_agent_input"):
        WorkflowSpec(
            get_title_and_description=spec.get_title_and_description,
            get_related_open_ids=get_related_open_ids,
            validate_agent_input=validate_agent_input, validate_input=validate_input,
            build_card=build_card, build_command=build_command, **kwargs,
        )


@pytest.mark.parametrize("field", ["title", "description", "sparql"])
@pytest.mark.parametrize("value", [None, "", " \n", 1, True, [], {}])
def test_agent_input_rejects_invalid_business_fields(field, value):
    inputs = {name: INPUT[name] for name in ("title", "description", "sparql")}
    inputs[field] = value
    original = deepcopy(inputs)
    with pytest.raises(ValueError, match=field):
        spec.validate_agent_input(inputs)
    assert inputs == original


@pytest.mark.parametrize("field", ["title", "description", "sparql"])
def test_agent_input_rejects_missing_fields(field):
    inputs = {name: INPUT[name] for name in ("title", "description", "sparql") if name != field}
    with pytest.raises(ValueError, match=field):
        spec.validate_agent_input(inputs)


@pytest.mark.parametrize("field", [
    "requester_open_id", "fde_open_id", "supervisor_open_id",
    "skip_self_review", "status", "unknown",
])
def test_agent_input_rejects_internal_and_unknown_fields(field):
    inputs = {name: INPUT[name] for name in ("title", "description", "sparql")}
    inputs[field] = "forbidden"
    original = deepcopy(inputs)
    with pytest.raises(ValueError, match=field):
        spec.validate_agent_input(inputs)
    assert inputs == original


def test_spec_requires_callable_card_builder():
    with pytest.raises(ValidationError, match="build_card"):
        WorkflowSpec(get_title_and_description=spec.get_title_and_description, get_related_open_ids=get_related_open_ids, convert_agent_input=convert_agent_input, validate_agent_input=validate_agent_input, validate_input=validate_input, build_card=None, build_command=build_command)


def test_spec_requires_callable_command_builder():
    with pytest.raises(ValidationError, match="build_command"):
        WorkflowSpec(
            get_title_and_description=spec.get_title_and_description,
            get_related_open_ids=get_related_open_ids,
            convert_agent_input=convert_agent_input,
            validate_agent_input=validate_agent_input,
            validate_input=validate_input,
            build_card=build_card, build_command=None,
        )


@pytest.mark.parametrize("value, error", [
    (None, "审批卡片"),
    ({"kind": "single_select"}, "审批卡片"),
    ({"kind": "approval"}, "decision"),
    ({"kind": "approval", "decision": True}, "decision"),
    ({"kind": "approval", "decision": "unknown"}, "decision"),
    ({"kind": "approval", "decision": "approve"}, "interrupt_id"),
    ({"kind": "approval", "decision": "approve", "payload": []}, "interrupt_id"),
    ({"kind": "approval", "decision": "reject", "payload": {"interrupt_id": " "}}, "interrupt_id"),
    ({"kind": "approval", "decision": "reject", "payload": {"interrupt_id": 123}}, "interrupt_id"),
])
def test_command_builder_rejects_invalid_callback(value, error):
    event = FeishuEvent("card.action.trigger", "event-1", {"event": {"action": {"value": value}}})
    with pytest.raises(ValueError, match=error):
        spec.build_command(event)


@pytest.mark.parametrize("event_type, payload", [
    ("im.message.receive_v1", {}),
    ("card.action.trigger", {}),
    ("card.action.trigger", {"event": {"action": []}}),
])
def test_command_builder_rejects_wrong_event_or_missing_action(event_type, payload):
    with pytest.raises(ValueError):
        spec.build_command(FeishuEvent(event_type, "event-1", payload))


def test_form_card_config_round_trip():
    interaction = FormInteraction(fields=[
        FormField(name="customer", label="客户名称", type="text", required=True, default="某某科技"),
        FormField(name="requirements", label="需求说明", type="textarea"),
        FormField(name="product", label="产品", type="single_select",
                  options=[SelectOption(label="训推一体机", value="training")], default="training"),
    ])
    config = WorkflowCardConfig(
        open_id="ou_user", status="等待填写", content="请确认需求", interaction=interaction,
    )
    restored = WorkflowCardConfig.model_validate_json(config.model_dump_json())
    assert isinstance(restored.interaction, FormInteraction)
    assert restored == config
    assert [field.name for field in restored.interaction.fields] == ["customer", "requirements", "product"]
    assert restored.interaction.submit_label == "提交"


@pytest.mark.parametrize("interaction", [
    {"fields": []},
    {"fields": [{"name": "x", "label": "X", "type": "number"}]},
    {"fields": [{"name": "x", "label": "X", "type": "text"}] * 2},
    {"fields": [{"name": "x", "label": "X", "type": "single_select"}]},
    {"fields": [{"name": "x", "label": "X", "type": "single_select",
                 "options": [{"label": "A", "value": "a"}] * 2}]},
    {"fields": [{"name": "x", "label": "X", "type": "single_select",
                 "options": [{"label": "A", "value": "a"}], "default": "b"}]},
    {"fields": [{"name": "x", "label": "X", "type": "text",
                 "options": [{"label": "A", "value": "a"}]}]},
    {"submit_label": "提交"},
])
def test_invalid_form_does_not_fall_back_to_approval(interaction):
    with pytest.raises(ValidationError):
        WorkflowCardConfig.model_validate({
            "open_id": "ou_user", "status": "等待填写", "content": "请确认需求",
            "interaction": interaction,
        })


@pytest.mark.parametrize("reuse", [False, True])
def test_form_workflow_sends_and_resumes_with_submitted_fields(client_setup, card_api, monkeypatch, reuse):
    handler = importlib.import_module("agent_project.interfaces.feishu.card.card_handler")
    factory, _ = client_setup
    factory.server.result = {"__interrupt__": [INTERRUPT]}
    config = WorkflowCardConfig(
        open_id="ou_fde", status="等待填写", content="请确认需求",
        interaction=FormInteraction(fields=[
            FormField(name="customer", label="客户名称", type="text", required=True),
            FormField(name="notes", label="补充说明", type="textarea"),
            FormField(name="product", label="产品", type="single_select", required=True,
                      options=[SelectOption(label="训推一体机", value="training")]),
        ]),
    )
    monkeypatch.setattr(spec, "build_card", lambda value: config)
    build = Mock(side_effect=lambda event: {"resume": {
        "review-1": deepcopy(event.payload["event"]["action"]["form_value"]),
    }})
    monkeypatch.setattr(spec, "build_command", build)
    card = Card("existing-card", sequence=10) if reuse else None
    values = {"customer": "某某科技", "notes": "第一行\n第二行", "product": "training"}

    async def run():
        await workflow_module._execute_workflow_run(
            "ontology_update", "existing-thread", input=INPUT, card=card,
        )
        form = card_api.add_elements.await_args.args[1][1]
        callback = form["elements"][-1]["behaviors"][0]["value"]
        assert callback["kind"] == "form"
        assert callback["payload"] == {
            "workflow_name": "ontology_update", "thread_id": "existing-thread", "interrupt_id": "review-1",
        }
        assert config.interaction.payload == {}
        event = FeishuEvent("card.action.trigger", "event-1", {"event": {
            "operator": {"open_id": "ou_fde"},
            "context": {"open_message_id": "om_card"},
            "action": {"value": callback, "form_value": values},
        }})
        snapshot = deepcopy(event.payload)
        factory.server.result = {"status": "completed"}
        await handler.card_handler(event)
        await asyncio.gather(*_workflow_tasks())
        assert event.payload == snapshot
        assert card_api.update_element.await_args.kwargs["sequence"] == callback["update_sequence"]

    asyncio.run(run())
    if reuse:
        card_api.create.assert_not_awaited()
        assert card.sequence == 14
    else:
        card_api.create.assert_awaited_once()
        card_api.send_card.assert_awaited_once()
    assert build.call_count == 2  # 提交校验及实际恢复转换各一次。
    content = card_api.update_element.await_args.args[2]["content"]
    assert "客户名称：某某科技" in content
    assert "产品：训推一体机" in content
    assert json.loads(factory.server.requests[-1].content)["command"] == {"resume": {"review-1": values}}


def test_card_config_preserves_single_select_settings():
    interaction = SingleSelectInteraction(
        options=[SelectOption(label="重新提交", value="revise")],
        allow_custom=True,
    )
    config = WorkflowCardConfig(
        open_id="ou_reviewer", status="等待选择", content="请选择处理方式", interaction=interaction,
    )
    assert isinstance(config.interaction, SingleSelectInteraction)
    assert config.interaction.options == interaction.options
    assert config.interaction.allow_custom is True


@pytest.mark.parametrize("field", ["open_id", "stage", "title", "description", "sparql"])
@pytest.mark.parametrize("invalid", [None, "  ", 123])
def test_card_builder_rejects_invalid_interrupt_fields(field, invalid):
    value = {**INPUT, "stage": "fde", "open_id": "ou_fde"}
    if invalid is None:
        del value[field]
    else:
        value[field] = invalid
    with pytest.raises(ValueError, match=field):
        spec.build_card(value)


def test_card_builder_rejects_unknown_stage():
    with pytest.raises(ValueError, match="stage"):
        spec.build_card({**INPUT, "stage": "unknown", "open_id": "ou_fde"})


@pytest.mark.parametrize("skip", [None, False, True])
def test_validation_preserves_input_and_does_not_insert_defaults(skip):
    inputs = {**INPUT, "extra": {"items": [1, "保留"]}}
    if skip is not None:
        inputs["skip_self_review"] = skip
    before = deepcopy(inputs)
    assert validate_input(inputs) is None
    assert inputs == before


@pytest.mark.parametrize("field", list(INPUT))
@pytest.mark.parametrize("invalid", [None, "  ", 123])
def test_run_workflow_rejects_invalid_business_input(field, invalid):
    inputs = INPUT.copy()
    if invalid is None:
        del inputs[field]
    else:
        inputs[field] = invalid
    with pytest.raises(ValueError, match=field):
        asyncio.run(run_workflow("ontology_update", inputs))


@pytest.mark.parametrize("invalid", [None, 0, 1, "true"])
def test_run_workflow_rejects_non_boolean_skip(invalid):
    with pytest.raises(ValueError, match="skip_self_review"):
        asyncio.run(run_workflow("ontology_update", {**INPUT, "skip_self_review": invalid}))


@pytest.mark.parametrize("name", ["", "unknown", "main_agent", None, []])
def test_unknown_workflow_fails_before_business_validation(monkeypatch, name):
    validator = Mock()
    monkeypatch.setitem(WORKFLOWS, "ontology_update", WorkflowSpec(
        get_title_and_description=spec.get_title_and_description,
        get_related_open_ids=get_related_open_ids,
        convert_agent_input=convert_agent_input,
        validate_agent_input=validate_agent_input,
        validate_input=validator, build_card=build_card, build_command=build_command,
    ))
    with pytest.raises(ValueError, match="工作流名称"):
        asyncio.run(run_workflow(name, INPUT))
    validator.assert_not_called()


@pytest.mark.parametrize("inputs", [None, [], "input", 1])
def test_run_workflow_requires_dictionary(inputs):
    with pytest.raises(ValueError, match="input 必须是字典"):
        asyncio.run(run_workflow("ontology_update", inputs))


def test_registered_validator_error_propagates_unchanged(monkeypatch):
    error = ValueError("工作流自定义校验失败")
    validator = Mock(side_effect=error)
    monkeypatch.setitem(WORKFLOWS, "ontology_update", WorkflowSpec(
        get_title_and_description=spec.get_title_and_description,
        get_related_open_ids=get_related_open_ids,
        convert_agent_input=convert_agent_input,
        validate_agent_input=validate_agent_input,
        validate_input=validator, build_card=build_card, build_command=build_command,
    ))
    with pytest.raises(ValueError) as caught:
        asyncio.run(run_workflow("ontology_update", INPUT))
    assert caught.value is error
    validator.assert_called_once_with(INPUT)


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("result", [
    {"status": "completed"},
    {"status": "rejected"},
    {"__interrupt__": [INTERRUPT]},
])
def test_start_and_resume_wait_for_output_and_close_client(client_setup, status_recorder, resume, result):
    factory, clients = client_setup
    factory.server.result = result
    if resume:
        output = asyncio.run(workflow_module._execute_workflow_run(
            "ontology_update", "existing-thread", command={"resume": False},
        ))
    else:
        output = asyncio.run(workflow_module._execute_workflow_run(
            "ontology_update", "new-thread", input=INPUT,
        ))
    assert output == result
    if "__interrupt__" in result:
        status_recorder.assert_not_awaited()
    else:
        status_recorder.assert_awaited_once()
        recorded = status_recorder.await_args
        assert recorded.kwargs["thread_id"] == ("existing-thread" if resume else "new-thread")
        message = recorded.args[0]
        assert "已执行完成" in message
        assert json.loads(message.split("执行结果：\n", 1)[1]) == result
    factory.assert_called_once()
    kwargs = factory.call_args.kwargs
    assert kwargs["url"] == "http://workflow.test"
    scheme, token = kwargs["headers"]["Authorization"].split(" ", 1)
    assert scheme == "Bearer"
    assert verify_agent_token(token) == "shared_workflow"
    assert "timeout" not in kwargs
    assert len(clients) == 1
    assert clients[0].is_closed
    request, = factory.server.requests
    assert request.url.path == f"/threads/{'existing-thread' if resume else 'new-thread'}/runs/wait"
    body = json.loads(request.content)
    assert body["assistant_id"] == "ontology_update"
    assert body["multitask_strategy"] == "reject"
    assert body["on_disconnect"] == "continue"
    assert "webhook" not in body
    if resume:
        assert body["command"] == {"resume": False}
        assert "input" not in body
    else:
        assert body["input"] == INPUT
        assert "command" not in body


def _workflow_tasks():
    """只在测试中从事件循环查找本轮工作流任务，供等待和取消。"""
    return tuple(task for task in asyncio.all_tasks() if task.get_name().startswith("workflow:"))


@pytest.mark.parametrize("reuse", [False, True])
def test_workflow_sends_or_reuses_card_and_hands_off_sequence(client_setup, card_api, reuse):
    factory, _ = client_setup
    factory.server.result = {"__interrupt__": [INTERRUPT]}
    original = Card("existing-card", sequence=10) if reuse else None

    async def run():
        thread_id = await run_workflow("ontology_update", INPUT, card=original)
        await asyncio.gather(*_workflow_tasks())
        return thread_id

    thread_id = asyncio.run(run())
    config = spec.build_card(INTERRUPT["value"])
    if reuse:
        card_api.create.assert_not_awaited()
        card_api.send_card.assert_not_awaited()
        card_id, last_sequence = "existing-card", 14
        assert original.sequence == last_sequence
        assert [item[0] for item in card_api.mock_calls] == [
            "patch_element", "patch_element", "update_settings", "add_elements",
        ]
        assert card_api.patch_element.await_args_list[0].args == (
            card_id, CONTENT_ID, {"content": config.content},
        )
    else:
        card_id, last_sequence = "card-1", 3
        assert [item[0] for item in card_api.mock_calls] == [
            "create", "send_card", "patch_element", "update_settings", "add_elements",
        ]
        body = card_api.create.await_args.args[0]
        assert next(item for item in body["body"]["elements"] if item.get("element_id") == CONTENT_ID)["content"] == config.content
        assert card_api.send_card.await_args.args == (
            "ou_fde", {"type": "card", "data": {"card_id": card_id}},
        )
    assert card_api.patch_element.await_args.args == (
        card_id, STATUS_ID, {"content": "<font color='grey'>等待 FDE 审核</font>"},
    )
    assert card_api.update_settings.await_args.args == (
        card_id, {"config": {"streaming_mode": False}},
    )
    assert card_api.update_settings.await_args.kwargs["sequence"] == last_sequence - 1
    added = card_api.add_elements.await_args
    assert added.kwargs["sequence"] == last_sequence
    assert added.kwargs["target_element_id"] == CONTENT_ID
    for button in added.args[1][1]["elements"]:
        callback = button["behaviors"][0]["value"]
        assert callback["update_sequence"] == last_sequence + 1
        assert callback["payload"] == {
            "workflow_name": "ontology_update", "thread_id": thread_id, "interrupt_id": "review-1",
        }
        event = FeishuEvent("card.action.trigger", "event-1", {
            "event": {"action": {"value": deepcopy(callback)}},
        })
        original_event = deepcopy(event.payload)
        command = spec.build_command(event)
        assert command == {"resume": {"review-1": callback["decision"] == "approve"}}
        assert event.payload == original_event


def test_resume_sends_new_supervisor_card(client_setup, card_api):
    factory, _ = client_setup
    factory.server.result = {"__interrupt__": [{
        "id": "review-2", "value": {**INPUT, "stage": "supervisor", "open_id": "ou_supervisor"},
    }]}
    event = FeishuEvent("card.action.trigger", "event-1", {
        "event": {"action": {"value": {
            "kind": "approval", "decision": "approve", "payload": {"interrupt_id": "review-1"},
        }}},
    })

    async def run():
        await resume_workflow("ontology_update", "existing-thread", event)
        await asyncio.gather(*_workflow_tasks())

    asyncio.run(run())
    request, = factory.server.requests
    assert request.url.path == "/threads/existing-thread/runs/wait"
    assert json.loads(request.content)["command"] == {"resume": {"review-1": True}}
    assert factory.server.thread_count == 0
    assert card_api.send_card.await_args.args[0] == "ou_supervisor"
    content = next(item for item in card_api.create.await_args.args[0]["body"]["elements"] if item.get("element_id") == CONTENT_ID)["content"]
    assert INPUT["sparql"] not in content
    assert "等待主管审核" in card_api.patch_element.await_args.args[2]["content"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_feishu_callback_resumes_server_and_processes_next_output(client_setup, card_api, decision):
    from agent_project.interfaces.feishu.card import card_handler

    factory, _ = client_setup
    factory.server.result = {"status": "rejected"} if decision == "reject" else {
        "__interrupt__": [{
            "id": "review-2", "value": {**INPUT, "stage": "supervisor", "open_id": "ou_supervisor"},
        }],
    }
    event = FeishuEvent("card.action.trigger", "callback-1", {"event": {
        "operator": {"open_id": "ou_fde"},
        "context": {"open_message_id": "original-message"},
        "action": {"value": {
            "kind": "approval", "decision": decision, "update_sequence": 8,
            "payload": {
                "workflow_name": "ontology_update", "thread_id": "existing-thread",
                "interrupt_id": "review-1",
            },
        }},
    }})
    original = deepcopy(event.payload)

    async def run():
        await card_handler(event)
        await asyncio.gather(*_workflow_tasks())

    asyncio.run(run())
    query, request = factory.server.requests
    assert query.method == "GET"
    assert request.url.path == "/threads/existing-thread/runs/wait"
    assert json.loads(request.content)["command"] == {"resume": {"review-1": decision == "approve"}}
    card_api.update_element.assert_awaited_once()
    if decision == "approve":
        assert card_api.send_card.await_args.args[0] == "ou_supervisor"
    else:
        card_api.send_card.assert_not_awaited()
    assert event.payload == original


def test_resume_returns_before_run_finishes_and_converts_event(client_setup, monkeypatch):
    factory, clients = client_setup
    builder = Mock(wraps=spec.build_command)
    monkeypatch.setitem(WORKFLOWS, "ontology_update", spec.model_copy(update={"build_command": builder}))

    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def wait_handler(request):
            started.set()
            await release.wait()
            return httpx.Response(200, json={"status": "rejected"})

        factory.server.wait_handler = wait_handler
        event = review_event()
        original_event = deepcopy(event.payload)
        assert await resume_workflow("ontology_update", "existing-thread", event) is None
        builder.assert_called_once_with(event)
        assert event.payload == original_event
        task, = _workflow_tasks()
        try:
            event.payload.update(review_event("approve").payload)
            await asyncio.wait_for(started.wait(), timeout=1)
            assert not task.done()
            request, = factory.server.requests
            assert request.url.path == "/threads/existing-thread/runs/wait"
            body = json.loads(request.content)
            assert body["command"] == {"resume": {"review-1": False}}
            assert "input" not in body
            assert body["multitask_strategy"] == "reject"
        finally:
            release.set()
            await task

    asyncio.run(run())
    assert factory.server.thread_count == 0
    assert all(client.is_closed for client in clients)


@pytest.mark.parametrize("name, thread_id, event, error", [
    ("unknown", "thread", review_event(), "工作流名称"),
    ([], "thread", review_event(), "工作流名称"),
    ("ontology_update", " ", review_event(), "thread_id"),
    ("ontology_update", None, review_event(), "thread_id"),
    ("ontology_update", "thread", None, "event"),
    ("ontology_update", "thread", {}, "event"),
    ("ontology_update", "thread", {"resume": True}, "event"),
    ("ontology_update", "thread", review_event("unknown"), "decision"),
])
def test_invalid_resume_arguments_do_not_schedule_task(client_setup, name, thread_id, event, error):
    factory, _ = client_setup

    async def run():
        with pytest.raises(ValueError, match=error):
            await resume_workflow(name, thread_id, event)
        assert not _workflow_tasks()

    asyncio.run(run())
    factory.assert_not_called()


@pytest.mark.parametrize("status", ["completed", "rejected"])
def test_finished_run_does_not_touch_supplied_card(client_setup, card_api, status):
    factory, _ = client_setup
    factory.server.result = {"status": status}
    card = Card("existing-card", sequence=10)
    asyncio.run(workflow_module._execute_workflow_run(
        "ontology_update", "thread", input=INPUT, card=card,
    ))
    assert not card_api.mock_calls
    assert card.sequence == 10


@pytest.mark.parametrize("operation", ["send_card", "patch_element", "add_elements"])
def test_card_failure_propagates_without_retry(client_setup, card_api, status_recorder, operation):
    factory, _ = client_setup
    factory.server.result = {"__interrupt__": [INTERRUPT]}
    error = RuntimeError("card failure")
    getattr(card_api, operation).side_effect = error
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    assert caught.value is error
    status_recorder.assert_awaited_once()
    assert "发送或更新中断卡片" in status_recorder.await_args.args[0]
    assert "RuntimeError: card failure" in status_recorder.await_args.args[0]
    assert getattr(card_api, operation).await_count == 1
    if operation != "add_elements":
        card_api.add_elements.assert_not_awaited()


def test_reusing_card_for_multiple_interrupts_fails_before_card_changes(client_setup, card_api):
    factory, _ = client_setup
    factory.server.result = {"__interrupt__": [INTERRUPT, {**INTERRUPT, "id": "review-2"}]}
    with pytest.raises(ValueError, match="只有一个中断"):
        asyncio.run(workflow_module._execute_workflow_run(
            "ontology_update", "thread", input=INPUT, card=Card("existing-card", sequence=0),
        ))
    assert not card_api.mock_calls


def test_run_workflow_returns_before_run_finishes_and_preserves_input(client_setup, status_recorder):
    factory, clients = client_setup

    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def wait_handler(request):
            started.set()
            await release.wait()
            return httpx.Response(200, json={"status": "completed"})

        factory.server.wait_handler = wait_handler
        inputs = {**INPUT, "extra": {"items": ["original"]}}
        thread_id = await run_workflow("ontology_update", inputs)
        assert thread_id == "thread-1"
        status_recorder.assert_awaited_once()
        startup = status_recorder.await_args
        assert startup.kwargs["thread_id"] == thread_id
        assert "ontology_update" in startup.args[0]
        assert "线程已创建，等待执行" in startup.args[0]
        snapshot = json.loads(startup.args[0].split("```json\n", 1)[1].rsplit("\n```", 1)[0])
        assert snapshot == inputs
        tasks = _workflow_tasks()
        assert len(tasks) == 1
        try:
            inputs["extra"]["items"].append("changed")
            await asyncio.wait_for(started.wait(), timeout=1)
            assert not tasks[0].done()
            assert clients[0].is_closed
            assert not clients[1].is_closed
            create_request, wait_request = factory.server.requests
            assert json.loads(create_request.content)["metadata"] == {
                "workflow_name": "ontology_update", "title": INPUT["title"],
                "description": INPUT["description"],
                "related_users": {"ou_requester": True, "ou_fde": True, "ou_supervisor": True},
            }
            assert json.loads(wait_request.content)["input"]["extra"] == {"items": ["original"]}
        finally:
            release.set()
            await asyncio.gather(*tasks)
        assert not _workflow_tasks()

    asyncio.run(run())
    assert all(client.is_closed for client in clients)


def test_each_call_creates_a_new_thread(client_setup):
    async def run():
        first = await run_workflow("ontology_update", INPUT)
        second = await run_workflow("ontology_update", INPUT)
        await asyncio.gather(*_workflow_tasks())
        assert first != second
        assert not _workflow_tasks()

    asyncio.run(run())


def test_thread_creation_failure_does_not_start_background_run(client_setup, status_recorder):
    factory, clients = client_setup
    factory.server.thread_status = 403
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run_workflow("ontology_update", INPUT))
    assert len(factory.server.requests) == 1
    status_recorder.assert_not_awaited()
    assert all(client.is_closed for client in clients)


def test_startup_record_precedes_execution_and_failure_prevents_submission(client_setup, status_recorder):
    factory, clients = client_setup
    error = RuntimeError("store unavailable")

    async def fail_record(message, thread_id):
        assert thread_id == "thread-1"
        assert [request.url.path for request in factory.server.requests] == ["/threads"]
        assert not _workflow_tasks()
        raise error

    status_recorder.side_effect = fail_record
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(run_workflow("ontology_update", INPUT))
    assert caught.value is error
    status_recorder.assert_awaited_once()
    assert [request.url.path for request in factory.server.requests] == ["/threads"]
    assert all(client.is_closed for client in clients)


@pytest.mark.parametrize("resume", [False, True])
def test_background_execution_error_propagates_in_task(client_setup, status_recorder, resume):
    factory, clients = client_setup
    factory.server.result = {"__error__": {"error": "TestError", "message": "test run failed"}}

    async def run():
        if resume:
            await resume_workflow("ontology_update", "existing-thread", review_event())
        else:
            await run_workflow("ontology_update", INPUT)
        results = await asyncio.gather(*_workflow_tasks(), return_exceptions=True)
        assert isinstance(results[0], Exception)
        assert "test run failed" in str(results[0])
        assert not _workflow_tasks()

    asyncio.run(run())
    assert status_recorder.await_count == (1 if resume else 2)
    assert "test run failed" in status_recorder.await_args.args[0]
    assert "发生异常" in status_recorder.await_args.args[0]
    assert all(client.is_closed for client in clients)


@pytest.mark.parametrize("resume", [False, True])
def test_background_cancellation_closes_client(client_setup, status_recorder, resume):
    factory, clients = client_setup

    async def run():
        started = asyncio.Event()

        async def wait_handler(request):
            started.set()
            await asyncio.Future()

        factory.server.wait_handler = wait_handler
        if resume:
            await resume_workflow("ontology_update", "existing-thread", review_event())
        else:
            await run_workflow("ontology_update", INPUT)
        task, = _workflow_tasks()
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not _workflow_tasks()

    asyncio.run(run())
    assert status_recorder.await_count == (1 if resume else 2)
    assert "本地任务被取消；不代表远端图已停止" in status_recorder.await_args.args[0]
    assert all(client.is_closed for client in clients)


def test_connection_failure_records_uncertain_remote_result(client_setup, status_recorder):
    factory, clients = client_setup
    error = httpx.ReadError("connection lost")

    async def fail(request):
        raise error

    factory.server.wait_handler = fail
    with pytest.raises(httpx.ReadError) as caught:
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    assert caught.value is error
    assert "远端执行结果可能未知" in status_recorder.await_args.args[0]
    assert all(client.is_closed for client in clients)


def test_recording_failure_keeps_original_execution_error(client_setup, status_recorder):
    factory, _ = client_setup
    factory.server.result = {"__error__": {"error": "TestError", "message": "run failed"}}
    record_error = RuntimeError("store unavailable")
    status_recorder.side_effect = record_error
    with pytest.raises(Exception, match="run failed") as caught:
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    assert caught.value.__cause__ is record_error
    status_recorder.assert_awaited_once()


def test_completed_output_recording_failure_is_not_success(client_setup, status_recorder):
    error = RuntimeError("store unavailable")
    status_recorder.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    assert caught.value is error
    status_recorder.assert_awaited_once()


@pytest.mark.parametrize("result, error_type", [([], TypeError), ({"__interrupt__": [None]}, ValueError)])
def test_invalid_output_is_recorded(client_setup, status_recorder, result, error_type):
    factory, _ = client_setup
    factory.server.result = result
    with pytest.raises(error_type):
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    status_recorder.assert_awaited_once()
    assert "发生异常" in status_recorder.await_args.args[0]


@pytest.mark.parametrize("kwargs", [{}, {"input": {}, "command": {"resume": False}}])
def test_execute_requires_exactly_one_input_kind(client_setup, kwargs):
    factory, clients = client_setup
    with pytest.raises(ValueError, match="必须且只能提供一个"):
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", **kwargs))
    factory.assert_not_called()
    assert not clients


def test_validation_failure_does_not_sign_or_create_client(monkeypatch, client_setup):
    factory, clients = client_setup
    signer = Mock()
    monkeypatch.setattr(workflow_module, "create_agent_token", signer)
    with pytest.raises(ValueError, match="title"):
        asyncio.run(run_workflow("ontology_update", {}))
    signer.assert_not_called()
    factory.assert_not_called()
    assert not clients


@pytest.mark.parametrize("secret", ["", "short"])
def test_invalid_signing_config_fails_before_client_creation(monkeypatch, client_setup, secret):
    factory, clients = client_setup
    monkeypatch.setattr(workflow_module.agent_settings, "token_secret", SecretStr(secret))
    with pytest.raises(ValueError, match="AGENT_TOKEN_SECRET"):
        asyncio.run(workflow_module._execute_workflow_run("ontology_update", "thread", input=INPUT))
    factory.assert_not_called()
    assert not clients


def test_partial_resume_does_not_resend_remaining_interrupt_cards(client_setup, card_api, sent_cards):
    factory, _ = client_setup
    pending = [INTERRUPT, {"id": "review-2", "value": {**INPUT, "stage": "supervisor", "open_id": "ou_supervisor"}}]

    async def run():
        factory.server.result = {"__interrupt__": pending}
        await workflow_module._execute_workflow_run("ontology_update", "parallel-thread", input=INPUT)
        assert card_api.send_card.await_count == 2
        assert set(sent_cards) == {("parallel-thread", "review-1"), ("parallel-thread", "review-2")}
        factory.server.result = {"__interrupt__": pending[1:]}
        await workflow_module._execute_workflow_run("ontology_update", "parallel-thread", command={"resume": {"review-1": True}})
        assert card_api.send_card.await_count == 2
        assert card_api.add_elements.await_count == 2

    asyncio.run(run())
