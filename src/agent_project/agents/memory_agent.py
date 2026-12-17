"""按 Nacos 配置创建 Wiki 记忆维护 Agent。"""

from collections.abc import Sequence
from typing import Any

from deepagents import DeepAgentState
from deepagents.middleware.summarization import SUMMARIZATION_EVENT_KEY
from langchain.agents.middleware import AgentMiddleware, before_agent
from langchain_core.messages import AnyMessage, convert_to_messages
from langgraph.runtime import Runtime
from langgraph.types import Overwrite

from agent_project.agents.base.agent_factory import AgentFactory
from agent_project.infra.observability.trace_wrapper import trace_wrapper


class MemoryAgentState(DeepAgentState):
    input_messages: list[AnyMessage]


@before_agent(state_schema=MemoryAgentState)
async def reset_memory_messages(state: MemoryAgentState, runtime: Runtime) -> dict[str, Any]:
    """每次运行用本批输入替换旧消息，不在模型多次调用之间清空。"""
    return {
        "messages": Overwrite(convert_to_messages(state["input_messages"])),
        "input_messages": [],
        # Deep Agents 会按摘要事件重建模型上下文，替换消息时须同步清除旧摘要。
        SUMMARIZATION_EVENT_KEY: None,
    }


class MemoryAgentFactory(AgentFactory):
    @property
    def name(self) -> str:
        return "memory_agent"

    def get_business_middlewares(self) -> Sequence[AgentMiddleware[Any, None, Any]]:
        return [reset_memory_messages]


memory_agent_factory = MemoryAgentFactory()
factory = memory_agent_factory.factory
factory_with_trace = trace_wrapper(factory)
