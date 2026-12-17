import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langgraph_sdk.client import LangGraphClient
from pydantic import SecretStr, ValidationError

from agent_project.infra.nacos.nacos_schemas import OntologyUpdateConfig, WorkflowConfig
from agent_project.workflows.interactive.ontology_update import spec as ontology_spec
from agent_project.domains.workflow_engine import service
from agent_project.core.security.agent_token import verify_agent_token
from agent_project.agents.tools import get_tools, workflow


INPUT = {
    "title": "补充关系",
    "description": "补充客户关系",
    "sparql": "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
}


@pytest.fixture(autouse=True)
def workflow_config(monkeypatch):
    fetch = AsyncMock(return_value=WorkflowConfig(ontology_update=OntologyUpdateConfig(
        fde_open_id="ou_fde", supervisor_open_id="ou_supervisor",
    )))
    monkeypatch.setattr(ontology_spec, "get_config", fetch)
    return fetch


@pytest.fixture
def server(monkeypatch):
    server = SimpleNamespace(threads={}, items={}, requests=[], clients=[], fail=None)
    monkeypatch.setattr(service.agent_settings, "server_url", "http://workflow.test")
    monkeypatch.setattr(service.agent_settings, "token_secret", SecretStr("workflow-tools-test-" * 3))
    server.execute = AsyncMock(return_value={})
    monkeypatch.setattr(service, "_execute_workflow_run", server.execute)

    def handle(request):
        assert verify_agent_token(request.headers["Authorization"].removeprefix("Bearer ")) == "shared_workflow"
        server.requests.append(request)
        if server.fail:
            return httpx.Response(server.fail, json={"detail": "failed"})
        if request.url.path == "/threads":
            thread_id = f"thread-{len(server.threads) + 1}"
            metadata = json.loads(request.content)["metadata"]
            server.threads[thread_id] = {"thread_id": thread_id, "metadata": metadata}
            return httpx.Response(200, json=server.threads[thread_id])
        assert request.url.path == "/store/items"
        if request.method == "PUT":
            body = json.loads(request.content)
            server.items[body["key"]] = {"value": body["value"]}
            return httpx.Response(204)
        return httpx.Response(200, content=json.dumps(server.items.get(request.url.params["key"])))

    def client(**kwargs):
        http = httpx.AsyncClient(
            base_url=kwargs["url"], headers=kwargs["headers"],
            transport=httpx.MockTransport(handle),
        )
        server.clients.append(http)
        return LangGraphClient(http)

    monkeypatch.setattr(service, "get_client", client)
    return server


def test_real_agent_starts_and_queries_with_authenticated_identity(server, workflow_config):
    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    inputs = INPUT.copy()
    model = Model(responses=[
        AIMessage(content="", tool_calls=[{
            "id": "start", "name": "run_workflow",
            "args": {"workflow_name": "ontology_update", "input": inputs},
        }]),
        AIMessage(content="", tool_calls=[{
            "id": "query", "name": "get_workflow_status", "args": {"thread_id": "thread-1"},
        }]),
        AIMessage(content="申请已提交，等待执行。"),
    ])
    agent = create_agent(model, tools=get_tools(["run_workflow", "get_workflow_status"]))
    result = asyncio.run(agent.ainvoke(
        {"messages": [HumanMessage("发起申请并查询进展")]},
        {"configurable": {"langgraph_auth_user_id": "ou_requester"}},
    ))
    messages = [message for message in result["messages"] if isinstance(message, ToolMessage)]
    assert all(message.status == "success" for message in messages)
    assert json.loads(messages[0].content)["thread_id"] == "thread-1"
    assert "等待执行" in messages[1].content
    assert inputs == INPUT
    assert server.threads["thread-1"]["metadata"] == {
        "workflow_name": "ontology_update", "title": INPUT["title"],
        "description": INPUT["description"],
        "related_users": {"ou_requester": True, "ou_fde": True, "ou_supervisor": True},
    }
    server.execute.assert_awaited_once()
    assert server.execute.call_args.kwargs["input"] == {
        **INPUT, "requester_open_id": "ou_requester", "fde_open_id": "ou_fde",
        "supervisor_open_id": "ou_supervisor", "skip_self_review": False,
    }
    workflow_config.assert_awaited_once_with("workflow_config", WorkflowConfig)
    assert all(client.is_closed for client in server.clients)


@pytest.fixture
def identity(monkeypatch):
    monkeypatch.setattr(ontology_spec, "get_user_id", lambda: "ou_requester")


@pytest.mark.parametrize("kind", ["single_select", "form"])
def test_question_tool_starts_without_confirmation_and_uses_authenticated_user(server, workflow_config, kind):
    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    inputs = {
        "title": "选择方案", "description": "选择后继续准备方案",
        "options": [{"label": "方案 A", "value": "a"}],
    }
    if kind == "form":
        inputs = {
            "title": "确认需求", "description": "填写后继续准备方案", "kind": "form",
            "fields": [{"name": "customer", "label": "客户名称", "type": "text", "required": True}],
            "submit_label": "确认需求",
        }
    model = Model(responses=[
        AIMessage(content="", tool_calls=[{
            "id": "ask", "name": "run_workflow",
            "args": {"workflow_name": "ask_user", "input": inputs},
        }]),
        AIMessage(content="问题已发送。"),
    ])
    agent = create_agent(model, tools=get_tools(["run_workflow"]))
    result = asyncio.run(agent.ainvoke(
        {"messages": [HumanMessage("需要我决定时请发卡片")]},
        {"configurable": {"langgraph_auth_user_id": "ou_requester"}},
    ))
    message, = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert message.status == "success"
    assert json.loads(message.content)["workflow_name"] == "ask_user"
    assert server.threads["thread-1"]["metadata"]["related_users"] == {"ou_requester": True}
    assert server.execute.await_args.kwargs["input"] == {**inputs, "requester_open_id": "ou_requester"}
    workflow_config.assert_not_awaited()


@pytest.mark.parametrize("user_id", [None, "ou_requester", "ou_other"])
def test_any_user_can_query_without_thread_metadata(server, user_id):
    server.items["thread-1"] = {"value": {"content": "发起人 ou_requester：等待审核"}}
    config = {"configurable": {"langgraph_auth_user_id": user_id}} if user_id else {}
    result = asyncio.run(workflow.get_workflow_status.ainvoke({"thread_id": "thread-1"}, config))
    assert result == "发起人 ou_requester：等待审核"
    assert [r.url.path for r in server.requests] == ["/store/items"]
    assert all(client.is_closed for client in server.clients)


@pytest.mark.parametrize("content", [None, "", "等待 FDE 审核"])
def test_query_preserves_text_and_distinguishes_missing_records(server, content):
    if content is not None:
        server.items["thread-1"] = {"value": {"content": content}}
    result = asyncio.run(workflow.get_workflow_status.ainvoke({"thread_id": "thread-1"}))
    assert result == content if content is not None else "暂无已保存" in result
    assert all(r.method == "GET" for r in server.requests)
    assert server.requests[-1].url.params["refresh_ttl"] == "false"


@pytest.mark.parametrize("name, args", [
    ("run_workflow", {"workflow_name": "unknown", "input": INPUT}),
    ("run_workflow", {"workflow_name": "ontology_update", "input": {}}),
    ("run_workflow", {"workflow_name": "ontology_update", "input": {**INPUT, "skip_self_review": "true"}}),
    ("get_workflow_status", {"thread_id": " "}),
])
def test_invalid_arguments_are_repairable_tool_errors_without_io(server, identity, workflow_config, name, args):
    tool, = get_tools([name])
    result = asyncio.run(tool.ainvoke({"type": "tool_call", "id": "bad", "name": name, "args": args}))
    assert result.status == "error"
    assert not server.requests
    workflow_config.assert_not_awaited()


def test_start_without_authentication_does_not_connect(server):
    with pytest.raises(RuntimeError):
        asyncio.run(workflow.run_workflow.ainvoke({"workflow_name": "ontology_update", "input": INPUT}))
    assert not server.requests


@pytest.mark.parametrize("name, args", [
    ("run_workflow", {"workflow_name": "ontology_update", "input": INPUT}),
    ("get_workflow_status", {"thread_id": "thread-1"}),
])
@pytest.mark.parametrize("failure", [403, 503])
def test_service_errors_propagate(server, identity, name, args, failure):
    server.fail = failure
    tool, = get_tools([name])
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(tool.ainvoke(args))
    assert all(client.is_closed for client in server.clients)


def test_configuration_errors_are_not_parameter_errors(server, identity):
    service.agent_settings.server_url = "invalid"
    with pytest.raises(ValueError, match="AGENT_SERVER_URL"):
        asyncio.run(workflow.run_workflow.ainvoke({"workflow_name": "ontology_update", "input": INPUT}))
    assert not server.requests


@pytest.mark.parametrize("fde_open_id", ["", "ou_fde"])
@pytest.mark.parametrize("supervisor_open_id", ["", "ou_supervisor"])
@pytest.mark.parametrize("skip_self_review", [False, True])
def test_tool_fills_internal_fields_without_full_input_validation(
    monkeypatch, identity, workflow_config, fde_open_id, supervisor_open_id, skip_self_review,
):
    config = WorkflowConfig(ontology_update=OntologyUpdateConfig(
        fde_open_id=fde_open_id, supervisor_open_id=supervisor_open_id,
        skip_self_review=skip_self_review,
    ))
    original_config = config.model_dump()
    workflow_config.return_value = config
    start = AsyncMock(return_value="thread-1")
    monkeypatch.setattr(service, "run_workflow", start)
    full_validator = Mock(side_effect=AssertionError("工具不应调用完整输入校验"))
    monkeypatch.setattr(workflow.WORKFLOWS["ontology_update"], "validate_input", full_validator)
    inputs = INPUT.copy()
    result = asyncio.run(workflow.run_workflow.ainvoke({"workflow_name": "ontology_update", "input": inputs}))
    assert result["thread_id"] == "thread-1"
    start.assert_awaited_once_with("ontology_update", {
        **INPUT, "requester_open_id": "ou_requester",
        "fde_open_id": fde_open_id or "ou_requester",
        "supervisor_open_id": supervisor_open_id or "ou_requester",
        "skip_self_review": skip_self_review,
    })
    assert inputs == INPUT
    assert config.model_dump() == original_config
    full_validator.assert_not_called()


@pytest.mark.parametrize("field", [
    "requester_open_id", "fde_open_id", "supervisor_open_id", "skip_self_review",
])
def test_agent_cannot_supply_internal_fields(server, workflow_config, field):
    result = asyncio.run(workflow.run_workflow.ainvoke({
        "type": "tool_call", "id": "invalid", "name": "run_workflow",
        "args": {"workflow_name": "ontology_update", "input": {**INPUT, field: "forged"}},
    }))
    assert result.status == "error"
    assert field in result.content
    workflow_config.assert_not_awaited()
    assert not server.requests


def test_tool_delegates_conversion_to_registered_spec(monkeypatch, workflow_config):
    converted = {"custom_internal_field": "由工作流转换契约决定"}
    converter = AsyncMock(return_value=converted)
    spec = workflow.WORKFLOWS["ontology_update"]
    validator = Mock(wraps=spec.validate_agent_input)
    monkeypatch.setattr(spec, "validate_agent_input", validator)
    monkeypatch.setattr(spec, "convert_agent_input", converter)
    start = AsyncMock(return_value="thread-1")
    monkeypatch.setattr(service, "run_workflow", start)
    asyncio.run(workflow.run_workflow.ainvoke({"workflow_name": "ontology_update", "input": INPUT}))
    validator.assert_called_once_with(INPUT)
    converter.assert_awaited_once_with(INPUT)
    start.assert_awaited_once_with("ontology_update", converted)
    workflow_config.assert_not_awaited()


@pytest.mark.parametrize("error_type", [ValueError, ValidationError, httpx.ConnectError])
def test_nacos_failures_propagate_without_starting(server, identity, workflow_config, error_type):
    if error_type is ValidationError:
        with pytest.raises(ValidationError) as caught:
            WorkflowConfig.model_validate({"ontology_update": {"skip_self_review": "invalid"}})
        error = caught.value
    else:
        error = error_type("Nacos configuration failed")
    workflow_config.side_effect = error
    with pytest.raises(RuntimeError if error_type is ValidationError else error_type) as caught:
        asyncio.run(workflow.run_workflow.ainvoke({"workflow_name": "ontology_update", "input": INPUT}))
    if error_type is ValidationError:
        assert caught.value.__cause__ is error
    else:
        assert caught.value is error
    assert not server.requests
