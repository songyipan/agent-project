"""真实本地 Agent 图配合假模型，验证产物结构化输出和主 Agent 委派。"""

import asyncio
import importlib
import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_project.agents.delivery_agent import DeliveryAgentFactory, DeliveryResponse
from agent_project.agents.main_agent import MainAgentFactory
from agent_project.infra.nacos.nacos_schemas import AgentSpec

factories = importlib.import_module("agent_project.agents.base.agent_factory")
delivery = importlib.import_module("agent_project.agents.delivery_agent")


def response(status="completed", *, deployed=False):
    return {
        "status": status,
        "answer": "**产物处理结果**",
        "artifacts": [] if status == "blocked" else [{
            "name": "销售报价方案",
            "sandbox_path": "/root/workspace/sales-proposal/proposals/demo/revisions/v001/proposal.pdf",
            "url": "https://example.test/proposal.pdf" if deployed else None,
            "version": None,
        }],
        "gaps": [] if status == "completed" else [
            "缺少价格信息" if status == "blocked" else "产物已生成，部署未完成",
        ],
    }


def structured_message(payload, call_id="result-1"):
    return AIMessage(content="", tool_calls=[{
        "id": call_id, "name": "DeliveryResponse", "args": payload,
    }])


class ToolModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.parametrize("status,deployed", [
    ("completed", False), ("completed", True), ("partial", False), ("blocked", False),
])
def test_delivery_structured_response(monkeypatch, status, deployed):
    payload = response(status, deployed=deployed)
    bound_tools = set()

    class Model(ToolModel):
        def bind_tools(self, tools, **kwargs):
            bound_tools.update(convert_to_openai_tool(item)["function"]["name"] for item in tools)
            return self

    get_spec = AsyncMock(return_value=AgentSpec(name="delivery_agent"))
    monkeypatch.setattr(factories, "get_agent_spec", get_spec)
    factory = DeliveryAgentFactory()
    monkeypatch.setattr(factory, "_get_model", lambda: Model(responses=[structured_message(payload)]))

    async def run():
        graph = await factory.factory()
        return await graph.ainvoke({"messages": [{"role": "user", "content": "处理产物"}]})

    result = asyncio.run(run())
    assert isinstance(result["structured_response"], DeliveryResponse)
    assert result["structured_response"].model_dump() == payload
    assert "DeliveryResponse" in bound_tools
    get_spec.assert_awaited_once_with("delivery_agent")


def test_incomplete_artifact_is_retried(monkeypatch):
    valid = response()
    invalid = response()
    del invalid["artifacts"][0]["url"]
    monkeypatch.setattr(factories, "get_agent_spec", AsyncMock(return_value=AgentSpec(name="delivery_agent")))
    factory = DeliveryAgentFactory()
    model = ToolModel(responses=[
        structured_message(invalid, "invalid-1"), structured_message(valid, "valid-1"),
    ])
    monkeypatch.setattr(factory, "_get_model", lambda: model)

    async def run():
        graph = await factory.factory()
        return await graph.ainvoke({"messages": [{"role": "user", "content": "生成文件"}]})

    result = asyncio.run(run())
    assert result["structured_response"].model_dump() == valid
    error = next(message for message in result["messages"] if isinstance(message, ToolMessage) and message.tool_call_id == "invalid-1")
    assert "url" in error.text


def test_parent_receives_delivery_structured_result(monkeypatch):
    payload = response(deployed=True)
    get_spec = AsyncMock(return_value=AgentSpec(name="delivery_agent", description="生成并交付产物"))
    monkeypatch.setattr(factories, "get_agent_spec", get_spec)
    child_factory = DeliveryAgentFactory()
    monkeypatch.setattr(child_factory, "_get_model", lambda: ToolModel(responses=[structured_message(payload)]))
    monkeypatch.setattr(delivery, "factory", child_factory.factory)

    async def run():
        parent_factory = MainAgentFactory()
        parent_factory.agent_config = AgentSpec(name="main_agent", subagents=["delivery_agent"])
        # 仅验证委派与结果传递，不运行主 Agent 的本体查询等业务中间件。
        monkeypatch.setattr(parent_factory, "get_business_middlewares", lambda: [])
        children = await parent_factory._get_subagents()
        model = ToolModel(responses=[
            AIMessage(content="", tool_calls=[{
                "id": "task-1", "name": "task",
                "args": {"subagent_type": "delivery_agent", "description": "生成并部署报价方案"},
            }]),
            AIMessage(content="产物已交付"),
        ])
        parent = await parent_factory.create_agent(
            model=model, system_prompt="委派产物任务", tools=[], subagents=children, skills=[],
        )
        return await parent.ainvoke({"messages": [{"role": "user", "content": "生成报价方案"}]})

    result = asyncio.run(run())
    report = next(message for message in result["messages"] if isinstance(message, ToolMessage) and message.tool_call_id == "task-1")
    assert json.loads(report.text) == payload
    assert result["messages"][-1].content == "产物已交付"
