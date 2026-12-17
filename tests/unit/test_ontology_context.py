import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langgraph.checkpoint.memory import InMemorySaver

from agent_project.agents.middlewares import ontology_context
from agent_project.agents.tools import get_tools, ontology


def test_schema_is_refreshed_per_turn_and_only_injected_into_model_input(monkeypatch):
    calls = []

    class RecordingModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            assert [tool.name for tool in tools] == ["ontology_query"]
            return self

        def _generate(self, messages, *args, **kwargs):
            calls.append(messages.copy())
            return super()._generate(messages, *args, **kwargs)

    def schema(term):
        return {"results": {"bindings": [{"id": {"type": "uri", "value": term}}]}}

    load = AsyncMock(side_effect=[schema("urn:First"), schema("urn:Second")])
    query = AsyncMock(return_value={"boolean": True})
    monkeypatch.setattr(ontology_context, "execute_sparql", load)
    monkeypatch.setattr(ontology, "execute_sparql", query)

    model = RecordingModel(responses=[
        AIMessage(content="", tool_calls=[{
            "id": "q1", "name": "ontology_query", "args": {"sparql": "ASK {}"},
        }]),
        AIMessage(content="第一轮完成"),
        AIMessage(content="第二轮完成"),
    ])
    agent = create_agent(
        model=model,
        system_prompt=SystemMessage(content=[{"type": "text", "text": "原始指令"}]),
        middleware=[ontology_context.OntologyContextMiddleware()],
        checkpointer=InMemorySaver(),
    )

    async def run():
        config = {"configurable": {"thread_id": "ontology-test"}}
        for question in ("第一问", "第二问"):
            inputs = {"messages": [HumanMessage(question)]}
            result = await agent.ainvoke(inputs, config)
            assert all(msg.name != "ontology_schema" for msg in result["messages"])

    asyncio.run(run())
    assert load.await_count == 2
    query.assert_awaited_once_with("ASK {}")
    assert len(calls) == 3
    for messages, question, term in zip(
        calls, ["第一问", "第一问", "第二问"], ["urn:First", "urn:First", "urn:Second"],
        strict=True,
    ):
        assert messages[0].content[0]["text"] == "原始指令"
        assert "ontology_query" in messages[0].text
        injected, = [m for m in messages if m.name == "ontology_schema"]
        assert messages[messages.index(injected) - 1].content == question
        assert json.loads(injected.content) == {"kind": "ontology_schema", "terms": [{"id": term}]}
    assert isinstance(calls[1][-1], ToolMessage)
    assert calls[1][-1].tool_call_id == "q1"


def test_query_errors_distinguish_invalid_sparql_from_service_failures(monkeypatch):
    tool, = get_tools(["ontology_query"])
    assert list(tool.args) == ["sparql"]
    for status in (400, 503):
        response = httpx.Response(status, text="GraphDB error", request=httpx.Request("POST", "http://test"))
        error = httpx.HTTPStatusError("query failed", request=response.request, response=response)
        monkeypatch.setattr(ontology, "execute_sparql", AsyncMock(side_effect=error))
        if status == 400:
            assert "GraphDB error" in asyncio.run(tool.ainvoke({"sparql": "invalid"}))
        else:
            with pytest.raises(httpx.HTTPStatusError):
                asyncio.run(tool.ainvoke({"sparql": "ASK {}"}))
