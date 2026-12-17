"""真实 SDK + Mock HTTP 验证排队请求与等待方式，不访问外部服务。"""

import asyncio
import importlib
import json

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph_sdk.client import LangGraphClient
from pydantic import SecretStr

from agent_project.core.config.agent_settings import AgentSettings
from agent_project.domains.memory.service import extract_memory
from agent_project.core.security import agent_token

client_module = importlib.import_module("agent_project.domains.memory.service")


@pytest.fixture
def server(monkeypatch):
    settings = AgentSettings(
        _env_file=None, server_url="http://agent.test",
        token_secret=SecretStr("serial-agent-test-secret-" * 3),
    )
    monkeypatch.setattr(client_module, "agent_settings", settings)
    monkeypatch.setattr(agent_token, "agent_settings", settings)
    requests, clients = [], []

    def install(on_run=None):
        async def handle(request):
            payload = json.loads(request.content)
            token = request.headers["authorization"].removeprefix("Bearer ")
            user_id = agent_token.verify_agent_token(token)
            requests.append((request.url.path, payload, user_id))
            if request.url.path == "/threads":
                return httpx.Response(200, json={"thread_id": payload["thread_id"]})
            assert request.url.path.endswith("/runs/wait")
            if on_run is not None:
                return await on_run(request, payload)
            return httpx.Response(200, json={"messages": []})

        def get_client(**kwargs):
            assert "timeout" not in kwargs
            client = httpx.AsyncClient(
                base_url=kwargs["url"], headers=kwargs["headers"],
                transport=httpx.MockTransport(handle),
            )
            clients.append(client)
            return LangGraphClient(client)

        monkeypatch.setattr(client_module, "get_client", get_client)
        return requests, clients

    return install


def test_thread_depends_only_on_user_and_sdk_preserves_messages(server):
    requests, clients = server()
    messages = [
        HumanMessage(content=[{"type": "text", "text": "预算30万元"}], id="human-1"),
        AIMessage(content="", tool_calls=[{"id": "call-1", "name": "search", "args": {}}]),
        ToolMessage(content="产品参数", tool_call_id="call-1"),
    ]

    async def run():
        await extract_memory(messages, "alice")
        await extract_memory(messages, "alice")
        await extract_memory(messages, "bob")

    asyncio.run(run())
    creates = [(body, user) for path, body, user in requests if path == "/threads"]
    runs = [(path, body, user) for path, body, user in requests if path != "/threads"]
    assert creates[0][0]["thread_id"] == creates[1][0]["thread_id"]
    assert creates[0][0]["thread_id"] != creates[2][0]["thread_id"]
    assert runs[0][0] == runs[1][0]
    for body, _ in creates:
        assert body["if_exists"] == "do_nothing"
    for _, body, _ in runs:
        assert body["assistant_id"] == "memory_agent"
        assert body["multitask_strategy"] == "enqueue"
        assert body["on_disconnect"] == "continue"
        assert body["input"]["input_messages"] == [m.model_dump(mode="json") for m in messages]
        assert set(body["input"]) == {"input_messages"}
    assert [user for _, _, user in runs] == ["alice", "alice", "bob"]
    assert all(client.is_closed for client in clients)


def test_create_task_waits_for_server_completion(server):
    async def run():
        submitted = asyncio.Event()
        finished = asyncio.Event()

        async def on_run(request, payload):
            submitted.set()
            await finished.wait()
            return httpx.Response(200, json={"messages": []})

        _, clients = server(on_run)
        task = asyncio.create_task(extract_memory([HumanMessage(content="预算30万元")], "alice"))
        await asyncio.wait_for(submitted.wait(), 1)
        assert not task.done()
        finished.set()
        assert await asyncio.wait_for(task, 1) is None
        assert all(client.is_closed for client in clients)

    asyncio.run(run())


def test_cancellation_closes_client_without_cancel_request(server):
    async def run():
        submitted = asyncio.Event()

        async def on_run(request, payload):
            submitted.set()
            await asyncio.Event().wait()

        requests, clients = server(on_run)
        task = asyncio.create_task(extract_memory([HumanMessage(content="预算30万元")], "alice"))
        await asyncio.wait_for(submitted.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(requests) == 2
        assert requests[-1][1]["on_disconnect"] == "continue"
        assert all(client.is_closed for client in clients)

    asyncio.run(run())


@pytest.mark.parametrize("response", [
    {"__error__": {"error": "ValueError", "message": "extract failed"}},
    {"__interrupt__": [{"value": "wait"}], "result": {"old": True}},
])
def test_unsuccessful_run_is_not_reported_as_success(server, response):
    async def on_run(request, payload):
        return httpx.Response(200, json=response)

    _, clients = server(on_run)
    with pytest.raises(Exception):
        asyncio.run(extract_memory([HumanMessage(content="预算30万元")], "alice"))
    assert all(client.is_closed for client in clients)


def test_empty_messages_and_invalid_user_do_not_submit(server):
    requests, _ = server()

    async def run():
        await extract_memory([], "alice")
        with pytest.raises(ValueError):
            await extract_memory([HumanMessage(content="hello")], " ")
        assert requests == []

    asyncio.run(run())
