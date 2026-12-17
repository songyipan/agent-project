"""真实 SDK 配合 Mock HTTP 验证中断卡片记录持久化与线程隔离。"""

import asyncio
import json

import httpx
import pytest
from langgraph_sdk.client import LangGraphClient

from agent_project.domains.workflow_engine import service
from agent_project.domains.workflow_engine.interrupt_cards import get_sent_card, record_sent_card


@pytest.fixture
def store(monkeypatch):
    items, clients = {}, []

    def handle(request):
        assert request.url.path == "/store/items"
        if request.method == "PUT":
            body = json.loads(request.content)
            items[tuple(body["namespace"]), body["key"]] = {"value": body["value"]}
            return httpx.Response(204)
        namespace = tuple(request.url.params["namespace"].split("."))
        value = items.get((namespace, request.url.params["key"]))
        return httpx.Response(200, content=json.dumps(value))

    def client():
        http = httpx.AsyncClient(base_url="http://workflow.test", transport=httpx.MockTransport(handle))
        clients.append(http)
        return LangGraphClient(http)

    monkeypatch.setattr(service, "_get_client", client)
    return items, clients


def test_sent_cards_are_read_from_store_with_thread_and_interrupt_isolation(store):
    items, clients = store

    async def run():
        assert await get_sent_card("thread-one", "interrupt-one") is None
        await record_sent_card("thread-one", "interrupt-one", "card-one")
        await record_sent_card("thread-one", "interrupt-two", "card-two")
        await record_sent_card("thread-two", "interrupt-one", "card-three")
        # 每次调用使用新客户端，不依赖进程内发卡集合。
        assert await get_sent_card("thread-one", "interrupt-one") == "card-one"
        assert await get_sent_card("thread-one", "interrupt-two") == "card-two"
        assert await get_sent_card("thread-two", "interrupt-one") == "card-three"
        assert await get_sent_card("thread-two", "interrupt-two") is None

    asyncio.run(run())
    assert len(items) == 3
    assert all(namespace[0] == "shared_workflow" for namespace, _ in items)
    assert all(client.is_closed for client in clients)


def test_invalid_card_record_does_not_trigger_new_card_creation(store):
    items, _ = store
    items[("shared_workflow", "interrupt_cards", "thread-one"), "interrupt-one"] = {"value": {"card_id": None}}
    with pytest.raises(TypeError, match="card_id"):
        asyncio.run(get_sent_card("thread-one", "interrupt-one"))
