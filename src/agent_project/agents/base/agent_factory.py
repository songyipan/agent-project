from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any, final

from deepagents import (
    AsyncSubAgent,
    CompiledSubAgent,
    DeepAgentState,
    SubAgent,
    create_deep_agent,
)
from deepagents.backends import BackendProtocol
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT
from langchain.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from agent_project.infra.sandbox.backend import SandboxBackend
from agent_project.infra.nacos.nacos_agent_spec import get_agent_spec
from agent_project.infra.nacos.nacos_schemas import AgentSpec
from langchain_core.runnables import Runnable, RunnableLambda
from langchain.messages import AnyMessage, HumanMessage
from agent_project.agents.middlewares import get_common_middlewares
from agent_project.infra.llm.create_model import create_model
from agent_project.agents.tools import get_tools
import asyncio
from agent_project.core.utils.func_tools import func_cache
from importlib import import_module
from langchain.agents.middleware import AgentMiddleware, AgentState, Runtime, before_agent
from langchain.agents.structured_output import ResponseFormat
from langgraph.types import Checkpointer

_AGENT_FACTORIES = {
    "retrieve_agent": "agent_project.agents.retrieve_agent",
    "delivery_agent": "agent_project.agents.delivery_agent",
    "proposal_info_agent": "agent_project.agents.proposal_info_agent",
}


def _subagent_input(state: AgentState) -> AgentState:
    """在委派边界标记本次任务，保留正文供检索等业务中间件使用。"""
    messages = list(state["messages"])
    if messages and isinstance(messages[-1], HumanMessage):
        task = messages[-1]
        messages[-1] = task.model_copy(update={
            "additional_kwargs": {**task.additional_kwargs, "type": "event"},
        })
    return {**state, "messages": messages}


@before_agent
async def _general_purpose_input(
    state: AgentState, runtime: Runtime,
) -> dict[str, list[AnyMessage]]:
    """通用子 Agent 仅用于接收主 Agent 委派的任务。"""
    return {"messages": _subagent_input(state)["messages"][-1:]}


class AgentFactory(ABC):

    @property
    @abstractmethod
    def name(self) -> str: ...

    agent_config: AgentSpec | None = None

    def _get_model(self) -> Any:
        if not self.agent_config:
            return create_model()
        return create_model(self.agent_config.model)

    @func_cache(ttl=86400)
    async def _get_mcp_tools(self, mcp_name: str) -> Sequence[BaseTool]:
        if not self.agent_config:
            return []
        if mcp_name not in self.agent_config.mcps:
            return []
        mcp_config = self.agent_config.mcps[mcp_name]
        client = MultiServerMCPClient(
            connections={
                mcp_name: {
                    "transport": "streamable_http",
                    "url": mcp_config.url,
                }
            },
            tool_name_prefix=True,
        )
        mcp_tools = await client.get_tools()

        disabled_tool_names = [
            f"{mcp_name}_{name}" for name in mcp_config.disabled_tools
        ]
        tools = [tool for tool in mcp_tools if tool.name not in disabled_tool_names]
        return tools

    async def _get_tools(self) -> Sequence[BaseTool]:
        if not self.agent_config:
            return []
        # 获取内置工具
        tools = get_tools(self.agent_config.tools)
        mcp_tool_groups = await asyncio.gather(
            *[
                self._get_mcp_tools(mcp_name)
                for mcp_name in self.agent_config.mcps.keys()
            ]
        )
        for mcp_tools in mcp_tool_groups:
            tools.extend(mcp_tools)
        return tools

    async def _get_subagents(self) -> list[dict]:
        if not self.agent_config:
            return []
        specs = await asyncio.gather(
            *[
                get_agent_spec(agent_name, sync_skills=False)
                for agent_name in self.agent_config.subagents
            ]
        )

        subagents = []
        for spec in specs:
            name = spec.name
            description = spec.description
            if name not in _AGENT_FACTORIES:
                continue
            module_path = _AGENT_FACTORIES[name]  # 模块路径
            module = import_module(module_path)
            factory = getattr(module, "factory")
            runnable = await factory()
            subagents.append(
                {"name": name, "description": description, "runnable": runnable}
            )

        return subagents

    async def factory(self, *, checkpointer: Checkpointer = None) -> Runnable:
        agent_config = await get_agent_spec(self.name)
        self.agent_config = agent_config
        model = self._get_model()
        tools = await self._get_tools()
        subagents = await self._get_subagents()
        agent = await self.create_agent(
            model=model,
            system_prompt=agent_config.system_prompt,
            tools=tools,
            subagents=subagents,
            skills=agent_config.skills,
            checkpointer=checkpointer,
        )
        return agent

    async def create_agent(
        self,
        *,
        model: Any,
        system_prompt: str,
        tools: Sequence[BaseTool],
        subagents: list[dict],
        skills: list[str],
        checkpointer: Checkpointer = None,
    ) -> Runnable:
        child_agents = list(self.get_subagents(subagents) or [])
        # 显式配置默认通用子 Agent，框架不会自动继承主 Agent 的自定义中间件。
        if not any(child["name"] == "general-purpose" for child in child_agents):
            general_purpose: SubAgent = {
                **GENERAL_PURPOSE_SUBAGENT,
                "middleware": [_general_purpose_input, *get_common_middlewares()],
                "skills": [f"/shared/skills/{self.name}"] if skills else [],
            }
            child_agents.insert(0, general_purpose)
        config = {
            "model": model,
            "system_prompt": system_prompt,
            "tools": tools,
            "state_schema": self.get_state_schema(),
            "subagents": child_agents,
            "middleware": self.get_middlewares(),
            "backend": self.get_backend(),
            "response_format": self.get_response_format(),
            "checkpointer": checkpointer,
        }
        if len(skills):
            config["skills"] = [f"/shared/skills/{self.name}"]

        agent = create_deep_agent(**config)
        return agent

    def get_backend(self) -> BackendProtocol | None:
        return SandboxBackend()

    @final
    def get_middlewares(self) -> Sequence[AgentMiddleware]:
        """统一组合业务与通用中间件；子类只覆盖 get_business_middlewares。"""
        return [*self.get_business_middlewares(), *get_common_middlewares()]

    def get_business_middlewares(self) -> Sequence[AgentMiddleware]:
        return []

    def get_subagents(
        self, subagent_configs: list[dict]
    ) -> Sequence[SubAgent | CompiledSubAgent | AsyncSubAgent] | None:
        return [
            CompiledSubAgent(**{
                **config,
                "runnable": RunnableLambda(_subagent_input) | config["runnable"],
            })
            for config in subagent_configs
        ]

    def get_state_schema(self) -> type[DeepAgentState] | None:
        return DeepAgentState

    def get_response_format(self) -> ResponseFormat[Any] | None:
        return None
