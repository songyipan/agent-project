import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from langgraph.graph import END, START, StateGraph
from langgraph_sdk.client import LangGraphClient
from pydantic import SecretStr

from agent_project.domains.workflow_engine import service
from agent_project.core.security.agent_token import verify_agent_token


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(service.agent_settings, "server_url", "http://workflow.test")
    monkeypatch.setattr(service.agent_settings, "token_secret", SecretStr("workflow-test-secret-" * 3))
    server = SimpleNamespace(items={}, clients=[], requests=[], fail=None)

    def handle(request):
        assert verify_agent_token(request.headers["Authorization"].removeprefix("Bearer ")) == "shared_workflow"
        server.requests.append(request)
        if request.method == "POST" and request.url.path == "/threads/thread-1/runs/wait":
            return httpx.Response(200, json={"status": "rejected", "reason": "主管拒绝"})
        assert request.url.path == "/store/items"
        if server.fail == request.method:
            return httpx.Response(403, json={"detail": "forbidden"})
        if request.method == "GET":
            assert request.url.params["namespace"] == "shared_workflow"
            item = server.items.get(request.url.params["key"])
            return httpx.Response(200, content=json.dumps(item))
        assert request.method == "PUT"
        payload = json.loads(request.content)
        assert payload["namespace"] == ["shared_workflow"]
        server.items[payload["key"]] = {"value": payload["value"]}
        return httpx.Response(204)

    def create_client(**kwargs):
        client = httpx.AsyncClient(
            base_url=kwargs["url"], headers=kwargs["headers"],
            transport=httpx.MockTransport(handle),
        )
        server.clients.append(client)
        return LangGraphClient(client)

    monkeypatch.setattr(service, "get_client", create_client)
    return server


def test_create_and_append_preserves_history_and_message(server):
    async def run():
        await service.record_workflow_status("流程已启动。", thread_id="thread-1")
        original = server.items["thread-1"]["value"]["content"]
        await service.record_workflow_status("等待 FDE 审核。\n保留换行。", thread_id="thread-1")
        content = server.items["thread-1"]["value"]["content"]
        assert content.startswith(original + "\n\n---\n\n")
        assert content.endswith("\n\n等待 FDE 审核。\n保留换行。")
        timestamp, message = original.split("\n\n", 1)
        assert datetime.fromisoformat(timestamp).utcoffset() == timedelta(hours=8)
        assert message == "流程已启动。"
        assert all(client.is_closed for client in server.clients)

    asyncio.run(run())


def test_infers_thread_from_real_graph_context(server):
    async def node(state: dict):
        await service.record_workflow_status("图内记录。")
        await service.record_workflow_status("显式指定优先。", thread_id="explicit-thread")
        assert (await service.get_workflow_status()).endswith("图内记录。")
        assert (await service.get_workflow_status("explicit-thread")).endswith("显式指定优先。")
        return state

    graph = StateGraph(dict).add_node("record", node)
    graph.add_edge(START, "record")
    graph.add_edge("record", END)
    asyncio.run(graph.compile().ainvoke({}, {"configurable": {"thread_id": "graph-thread"}}))
    assert set(server.items) == {"graph-thread", "explicit-thread"}


@pytest.mark.parametrize("content", [None, "", "第一条状态\n\n---\n\n第二条状态"])
def test_get_returns_saved_text_or_none_without_writing(server, content):
    if content is not None:
        server.items["thread-1"] = {"value": {"content": content}}
    server.items["another-thread"] = {"value": {"content": "其他线程状态"}}
    assert asyncio.run(service.get_workflow_status("thread-1")) == content
    request, = server.requests
    assert request.method == "GET"
    assert request.url.params["key"] == "thread-1"
    assert request.url.params["refresh_ttl"] == "false"
    assert all(client.is_closed for client in server.clients)


@pytest.mark.parametrize("thread_id", [None, "", " \n"])
def test_get_invalid_id_or_missing_context_does_not_connect(monkeypatch, thread_id):
    factory = Mock()
    monkeypatch.setattr(service, "get_client", factory)
    with pytest.raises(ValueError):
        asyncio.run(service.get_workflow_status(thread_id))
    factory.assert_not_called()


def test_execution_appends_result_through_real_sdk(server):
    async def run():
        await service.record_workflow_status("等待主管审核。", thread_id="thread-1")
        original = server.items["thread-1"]["value"]["content"]
        result = await service._execute_workflow_run(
            "ontology_update", "thread-1", command={"resume": False},
        )
        content = server.items["thread-1"]["value"]["content"]
        assert content.startswith(original + "\n\n---\n\n")
        assert "已执行完成" in content
        assert json.loads(content.split("执行结果：\n", 1)[1]) == result
        assert result["status"] == "rejected"
        assert all(client.is_closed for client in server.clients)

    asyncio.run(run())


@pytest.mark.parametrize("message, thread_id", [("", "t"), (" \n", "t"), ("ok", ""), ("ok", " "), ("ok", None)])
def test_invalid_input_or_missing_context_does_not_connect(monkeypatch, message, thread_id):
    factory = Mock()
    monkeypatch.setattr(service, "get_client", factory)
    with pytest.raises(ValueError):
        asyncio.run(service.record_workflow_status(message, thread_id))
    factory.assert_not_called()


@pytest.mark.parametrize("value", [{}, {"content": None}, {"content": 123}, []])
@pytest.mark.parametrize("read_only", [False, True])
def test_invalid_stored_content_is_not_overwritten(server, value, read_only):
    server.items["thread-1"] = {"value": value}
    with pytest.raises(TypeError, match="content"):
        if read_only:
            asyncio.run(service.get_workflow_status("thread-1"))
        else:
            asyncio.run(service.record_workflow_status("新记录。", "thread-1"))
    assert [request.method for request in server.requests] == ["GET"]
    assert server.items["thread-1"]["value"] == value
    assert all(client.is_closed for client in server.clients)


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_http_errors_propagate_and_close_client(server, method):
    server.fail = method
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(service.record_workflow_status("新记录。", "thread-1"))
    assert not server.items
    assert all(client.is_closed for client in server.clients)


def test_get_http_error_is_not_reported_as_missing(server):
    server.fail = "GET"
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(service.get_workflow_status("thread-1"))
    assert all(client.is_closed for client in server.clients)
