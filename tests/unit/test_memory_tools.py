"""通用原始消息工具的身份、分页、注册与错误边界测试。"""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.runnables import RunnableLambda

from agent_project.agents.tools import get_tools
from agent_project.domains.memory import tools
from agent_project.domains.memory.store import MessagePage, MessageQueryError, MessageSearchPage

CONFIG = {"configurable": {"langgraph_auth_user_id": "alice"}}


@pytest.mark.parametrize("tool,method,args,result", [
    (tools.get_raw_message, "get_message", {"message_id": "missing"}, None),
    (tools.list_raw_messages, "list_messages", {
        "filter_expr": 'thread_id == "thread-1"', "limit": 2, "cursor": "next-page",
    }, MessagePage(items=[], next_cursor="more")),
    (tools.search_raw_messages, "search_messages", {
        "query": "预算", "filter_expr": 'role == "user"', "limit": 1, "cursor": "next-page",
    }, MessageSearchPage(items=[])),
])
def test_raw_tools_use_authenticated_identity_and_forward_pagination(monkeypatch, tool, method, args, result):
    query = AsyncMock(return_value=result)
    monkeypatch.setattr(tools.raw_message, method, query)

    async def invoke(data):
        return await tool.ainvoke(data)

    output = asyncio.run(RunnableLambda(invoke).ainvoke(args, config=CONFIG))
    expected = {**args, "user_id": "alice"}
    if method == "get_message":
        query.assert_awaited_once_with(expected.pop("message_id"), **expected)
    elif method == "search_messages":
        query.assert_awaited_once_with(expected.pop("query"), **expected)
    else:
        query.assert_awaited_once_with(**expected)
    assert json.loads(output) == (result.model_dump(mode="json") if result else None)
    assert "user_id" not in tool.args


@pytest.mark.parametrize("tool,method,args", [
    (tools.list_raw_messages, "list_messages", {"filter_expr": "invalid"}),
    (tools.search_raw_messages, "search_messages", {"query": "预算"}),
])
def test_query_errors_are_repairable_but_service_failures_propagate(monkeypatch, tool, method, args):
    async def invoke(data):
        return await tool.ainvoke(data)

    run = RunnableLambda(invoke)
    monkeypatch.setattr(tools.raw_message, method, AsyncMock(side_effect=MessageQueryError("invalid filter")))
    assert "invalid filter" in asyncio.run(run.ainvoke(args, config=CONFIG))
    monkeypatch.setattr(tools.raw_message, method, AsyncMock(side_effect=RuntimeError("service unavailable")))
    with pytest.raises(RuntimeError, match="service unavailable"):
        asyncio.run(run.ainvoke(args, config=CONFIG))


def test_tools_are_available_in_common_registry():
    names = ["get_raw_message", "list_raw_messages", "search_raw_messages"]
    assert get_tools(names) == [tools.get_raw_message, tools.list_raw_messages, tools.search_raw_messages]
