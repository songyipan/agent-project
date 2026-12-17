import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langgraph_sdk.client import LangGraphClient
from pydantic import SecretStr, ValidationError

from agent_project.workflows.interactive.ontology_update.spec import spec
from agent_project.domains.workflow_engine import service
from agent_project.domains.workflow_engine.spec import WorkflowSpec
from agent_project.core.security.agent_token import verify_agent_token
from agent_project.agents.tools import get_tools, workflow


INPUT = {
    "title": "本体更新", "description": "补充业务关系", "sparql": "INSERT DATA {}",
    "requester_open_id": "ou_a", "fde_open_id": "ou_b", "supervisor_open_id": "ou_c",
}


@pytest.fixture
def server(monkeypatch):
    server = SimpleNamespace(threads=[], requests=[], clients=[], fail=False)
    monkeypatch.setattr(service.agent_settings, "server_url", "http://workflow.test")
    monkeypatch.setattr(service.agent_settings, "token_secret", SecretStr("workflow-list-test-" * 3))
    monkeypatch.setattr(service, "record_workflow_status", AsyncMock())
    server.execute = AsyncMock(return_value={})
    monkeypatch.setattr(service, "_execute_workflow_run", server.execute)

    def handle(request):
        assert verify_agent_token(request.headers["Authorization"].removeprefix("Bearer ")) == "shared_workflow"
        server.requests.append(request)
        if server.fail:
            return httpx.Response(403, json={"detail": "failed"})
        body = json.loads(request.content)
        assert request.method == "POST"
        if request.url.path == "/threads":
            index = len(server.threads) + 1
            thread = {
                "thread_id": f"thread-{index}", "metadata": body["metadata"],
                "created_at": f"2026-11-24T00:00:{index:02d}+00:00",
                "updated_at": f"2026-11-24T00:00:{index:02d}+00:00",
            }
            server.threads.append(thread)
            return httpx.Response(200, json=thread)
        assert request.url.path == "/threads/search"
        assert body["sort_by"] == "created_at" and body["sort_order"] == "desc"
        assert body["select"] == ["thread_id", "created_at", "metadata"]
        related = body["metadata"]["related_users"]
        threads = [t for t in server.threads if all(
            t["metadata"].get("related_users", {}).get(user) is value
            for user, value in related.items()
        )]
        threads.sort(key=lambda t: t["created_at"], reverse=True)
        return httpx.Response(200, json=threads[body["offset"]:body["offset"] + body["limit"]])

    def client(**kwargs):
        http = httpx.AsyncClient(
            base_url=kwargs["url"], headers=kwargs["headers"], transport=httpx.MockTransport(handle),
        )
        server.clients.append(http)
        return LangGraphClient(http)

    monkeypatch.setattr(service, "get_client", client)
    return server


@pytest.mark.parametrize("kwargs", [{}, {"get_related_open_ids": None}])
def test_spec_requires_related_users_contract(kwargs):
    fields = {name: getattr(spec, name) for name in WorkflowSpec.model_fields if name != "get_related_open_ids"}
    with pytest.raises(ValidationError, match="get_related_open_ids"):
        WorkflowSpec(**fields, **kwargs)


@pytest.mark.parametrize("kwargs", [{}, {"get_title_and_description": None}])
def test_spec_requires_title_and_description_contract(kwargs):
    fields = {
        name: getattr(spec, name) for name in WorkflowSpec.model_fields
        if name != "get_title_and_description"
    }
    with pytest.raises(ValidationError, match="get_title_and_description"):
        WorkflowSpec(**fields, **kwargs)


def test_ontology_title_and_description_preserve_input():
    inputs = deepcopy(INPUT)
    assert spec.get_title_and_description(inputs) == (INPUT["title"], INPUT["description"])
    assert inputs == INPUT


def test_workflow_generates_metadata_without_title_or_description_input(server, monkeypatch):
    inputs = {"customer": "客户甲", "requester_open_id": "ou_a"}
    original = deepcopy(inputs)

    def validate(inputs):
        assert inputs == original

    def describe(inputs):
        return f"为{inputs['customer']}生成方案", "根据客户需求编制方案"

    custom_spec = spec.model_copy(update={
        "validate_input": validate,
        "get_title_and_description": describe,
        "get_related_open_ids": lambda inputs: [inputs["requester_open_id"]],
    })
    monkeypatch.setitem(service.WORKFLOWS, "ontology_update", custom_spec)

    async def run():
        thread_id = await service.run_workflow("ontology_update", inputs)
        page = await service.list_workflows("ou_a")
        assert page["items"][0]["title"] == "为客户甲生成方案"
        assert page["items"][0]["description"] == "根据客户需求编制方案"
        await asyncio.sleep(0)
        server.execute.assert_awaited_once_with(
            "ontology_update", thread_id, input=original, card=None,
        )

    asyncio.run(run())
    assert inputs == original


@pytest.mark.parametrize("result", [("", "说明"), ("标题", " "), (None, "说明"), ("标题", 1)])
def test_invalid_generated_title_or_description_fails_before_creation(server, monkeypatch, result):
    monkeypatch.setattr(spec, "get_title_and_description", lambda inputs: result)
    with pytest.raises(ValueError, match="get_title_and_description"):
        asyncio.run(service.run_workflow("ontology_update", INPUT))
    assert not server.requests
    server.execute.assert_not_called()


def test_title_and_description_error_propagates_before_creation(server, monkeypatch):
    error = RuntimeError("生成标题失败")

    def describe(inputs):
        raise error

    monkeypatch.setattr(spec, "get_title_and_description", describe)
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(service.run_workflow("ontology_update", INPUT))
    assert caught.value is error
    assert not server.requests
    server.execute.assert_not_called()


@pytest.mark.parametrize("skip", [False, True])
def test_related_users_deduplicate_roles_even_when_skipped(skip):
    inputs = {**INPUT, "fde_open_id": "ou_a", "skip_self_review": skip}
    original = deepcopy(inputs)
    assert spec.get_related_open_ids(inputs) == ["ou_a", "ou_c"]
    assert inputs == original


@pytest.mark.parametrize("value", ["", " ", None, 1])
def test_related_user_must_be_nonempty_string(value):
    with pytest.raises(ValueError, match="fde_open_id"):
        spec.get_related_open_ids({**INPUT, "fde_open_id": value})


def test_start_associates_all_users_before_execution_and_keeps_input(server):
    async def run():
        inputs = deepcopy(INPUT)
        thread_id = await service.run_workflow("ontology_update", inputs)
        inputs["title"] = "调用后修改"
        for user in ("ou_a", "ou_b", "ou_c"):
            page = await service.list_workflows(user)
            assert page == {"items": [{
                "thread_id": thread_id, "workflow_name": "ontology_update",
                "title": INPUT["title"], "description": INPUT["description"],
                "started_at": "2026-11-24T00:00:01+00:00",
            }], "next_offset": None}
        assert await service.list_workflows("ou_other") == {"items": [], "next_offset": None}
        await asyncio.sleep(0)
        server.execute.assert_awaited_once()

    asyncio.run(run())
    assert len(server.threads) == 1
    assert server.threads[0]["metadata"]["related_users"] == {"ou_a": True, "ou_b": True, "ou_c": True}
    assert all(client.is_closed for client in server.clients)


def test_duplicate_roles_are_one_item_and_resume_does_not_add_records(server):
    async def run():
        thread_id = await service.run_workflow("ontology_update", {
            **INPUT, "fde_open_id": "ou_a", "supervisor_open_id": "ou_a", "skip_self_review": True,
        })
        page = await service.list_workflows("ou_a")
        assert len(page["items"]) == 1
        from agent_project.infra.feishu.event import FeishuEvent
        event = FeishuEvent("card.action.trigger", "event-1", {"event": {"action": {"value": {
            "kind": "approval", "decision": "approve", "payload": {"interrupt_id": "i-1"},
        }}}})
        await service.resume_workflow("ontology_update", thread_id, event)
        await asyncio.sleep(0)
        assert await service.list_workflows("ou_a") == page

    asyncio.run(run())
    assert len(server.threads) == 1
    assert server.threads[0]["metadata"]["related_users"] == {"ou_a": True}


def test_pagination_is_newest_first_and_ignores_state_updates_and_legacy_threads(server):
    async def run():
        for i in range(5):
            await service.run_workflow("ontology_update", {**INPUT, "title": str(i)})
        server.threads[0]["updated_at"] = "2099-01-01T00:00:00Z"
        server.threads.append({"metadata": {"workflow_name": "ontology_update"}})
        ids = []
        offset = 0
        while offset is not None:
            page = await service.list_workflows("ou_b", limit=2, offset=offset)
            ids.extend(item["thread_id"] for item in page["items"])
            offset = page["next_offset"]
        assert ids == [f"thread-{i}" for i in range(5, 0, -1)]
        assert await service.list_workflows("ou_b", offset=100) == {"items": [], "next_offset": None}
        await asyncio.sleep(0)

    asyncio.run(run())


def test_list_tool_reads_authenticated_user_and_is_registered(server, monkeypatch):
    monkeypatch.setattr(workflow, "get_user_id", lambda: "ou_b")
    tool, = get_tools(["list_workflows"])
    assert set(tool.args) == {"limit", "offset"}

    async def run():
        await service.run_workflow("ontology_update", INPUT)
        result = await tool.ainvoke({"limit": 1})
        assert result["items"][0]["title"] == INPUT["title"]
        await asyncio.sleep(0)

    asyncio.run(run())
    assert json.loads(server.requests[-1].content)["metadata"] == {"related_users": {"ou_b": True}}


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_invalid_paging_is_repairable_without_network(server, args):
    result = asyncio.run(workflow.list_workflows.ainvoke({
        "type": "tool_call", "id": "invalid", "name": "list_workflows", "args": args,
    }))
    assert result.status == "error"
    assert not server.requests


def test_list_requires_current_user(server):
    with pytest.raises(RuntimeError):
        asyncio.run(workflow.list_workflows.ainvoke({}))
    assert not server.requests


def test_query_failure_does_not_return_empty_page(server):
    server.fail = True
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(service.list_workflows("ou_b"))
    assert all(client.is_closed for client in server.clients)


def test_bad_related_users_fail_before_thread_creation(server, monkeypatch):
    monkeypatch.setattr(spec, "get_related_open_ids", lambda inputs: [""])
    with pytest.raises(ValueError, match="get_related_open_ids"):
        asyncio.run(service.run_workflow("ontology_update", INPUT))
    assert not server.requests


def test_startup_record_failure_preserves_created_thread_association(server, monkeypatch):
    monkeypatch.setattr(service, "record_workflow_status", AsyncMock(side_effect=RuntimeError("store failed")))

    async def run():
        with pytest.raises(RuntimeError, match="store failed"):
            await service.run_workflow("ontology_update", INPUT)
        assert len((await service.list_workflows("ou_b"))["items"]) == 1
        server.execute.assert_not_awaited()

    asyncio.run(run())
