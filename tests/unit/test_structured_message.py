"""统一消息格式及 Agent 装配的本地假模型验证。"""

import asyncio
import json
from copy import deepcopy
from datetime import datetime

import pytest
from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langgraph.checkpoint.memory import InMemorySaver

from agent_project.agents.base.agent_factory import AgentFactory
from agent_project.agents.main_agent import MainAgentFactory
from agent_project.agents.retrieve_agent import RetrieveAgentFactory
from agent_project.agents.middlewares import get_common_middlewares


@pytest.mark.parametrize("system", [None, "原始指令", SystemMessage(
    content=[{"type": "text", "text": "原始指令"}],
)])
def test_format_preserves_history_and_multimodal_blocks(system):
    calls = []

    class Model(FakeMessagesListChatModel):
        def _generate(self, messages, *args, **kwargs):
            calls.append(deepcopy(messages))
            return super()._generate(messages, *args, **kwargs)

    media = [
        {"type": "text", "text": "分析图片"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}},
        {"type": "text", "text": "后续文字"},
    ]
    inputs = [
        HumanMessage(id="u", content='{"type":"event"}\n用户正文'),
        HumanMessage(id="e", content="确认完成", additional_kwargs={"type": "event"}),
        HumanMessage(id="m", content=media, additional_kwargs={"type": "custom_notice"}),
    ]
    before = deepcopy(inputs)
    original_system = deepcopy(system)
    agent = create_agent(
        model=Model(responses=[AIMessage(content="收到")]),
        middleware=get_common_middlewares(), system_prompt=system,
        checkpointer=InMemorySaver(),
    )

    async def run():
        config = {"configurable": {"thread_id": "format"}}
        await agent.ainvoke({"messages": inputs}, config)
        result = await agent.ainvoke({"messages": [HumanMessage("继续")]}, config)
        assert result["messages"][:3] == before

    asyncio.run(run())
    assert inputs == before and system == original_system
    for messages in calls:
        assert messages[0].text.count("输入的用户消息使用包含 type、timestamp、content 的 JSON 格式") == 1
        if isinstance(system, str):
            assert messages[0].content.startswith(system)
        elif isinstance(system, SystemMessage):
            assert messages[0].content[:-1] == system.content
        for raw in inputs:
            actual = next(m for m in messages if m.id == raw.id)
            if isinstance(raw.content, str):
                envelope = json.loads(actual.content)
                assert envelope["content"] == raw.content
            else:
                envelope = json.loads(actual.content[0]["text"])
                assert actual.content[1:] == raw.content
            assert envelope["type"] == raw.additional_kwargs.get("type", "user")
            assert datetime.fromisoformat(envelope["timestamp"]).utcoffset().total_seconds() == 28800


def test_factories_separate_business_and_common_middleware():
    for factory in (MainAgentFactory(), RetrieveAgentFactory()):
        combined = factory.get_middlewares()
        assert [item.name for item in combined[:-1]] == [
            item.name for item in factory.get_business_middlewares()
        ]
        assert combined[-1].name == "structured_message"


def test_general_purpose_subagent_uses_common_middleware():
    calls = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            calls.append(deepcopy(messages))
            return super()._generate(messages, *args, **kwargs)

    class Factory(AgentFactory):
        @property
        def name(self):
            return "test_agent"

        def get_backend(self):
            return None

    async def run():
        model = Model(responses=[
            AIMessage(content="", tool_calls=[{
                "id": "task-1", "name": "task", "args": {
                    "subagent_type": "general-purpose", "description": "整理资料",
                },
            }]),
            AIMessage(content="资料已整理"),
            AIMessage(content="最终回答"),
        ])
        agent = await Factory().create_agent(
            model=model, system_prompt="处理任务", tools=[], subagents=[], skills=[],
        )
        result = await agent.ainvoke({"messages": [HumanMessage("帮我处理")]})
        assert result["messages"][0].content == "帮我处理"
        assert any(isinstance(m, ToolMessage) and m.content == "资料已整理" for m in result["messages"])

    asyncio.run(run())
    assert len(calls) == 3
    task, = [m for m in calls[1] if isinstance(m, HumanMessage)]
    assert json.loads(task.content)["type"] == "event"
    assert json.loads(task.content)["content"] == "整理资料"
    for messages in calls:
        assert messages[0].text.count("输入的用户消息使用包含 type、timestamp、content 的 JSON 格式") == 1
