from collections.abc import Sequence
from typing import Any
from langchain.agents.middleware import AgentMiddleware, AgentState
from deepagents import DeepAgentState
from agent_project.agents.middlewares.ontology_context import OntologyContextMiddleware
from agent_project.domains.memory import MemoryConfig, MemoryMiddleware
from agent_project.infra.observability.trace_wrapper import trace_wrapper
from agent_project.agents.base.main_agent_state import MainAgentState
from agent_project.agents.middlewares.turn_summary import turn_summary
from agent_project.agents.base.agent_factory import AgentFactory


class MainAgentFactory(AgentFactory):
    @property
    def name(self) -> str:
        return "main_agent"

    def get_state_schema(self) -> type[DeepAgentState] | None:
        return MainAgentState

    def get_business_middlewares(self) -> Sequence[AgentMiddleware[Any, None, Any]]:
        return [
            turn_summary,
            OntologyContextMiddleware(),
            MemoryMiddleware(config=MemoryConfig(agent_name=self.name)),
        ]


main_agent_factory = MainAgentFactory()

factory = main_agent_factory.factory

factory_with_trace = trace_wrapper(factory)
