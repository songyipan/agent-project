from collections.abc import Sequence
from typing import Any
from langchain.agents.middleware import AgentMiddleware, AgentState
from deepagents import DeepAgentState
from deal_pilot.middlewares.ontology_context import OntologyContextMiddleware
from deal_pilot.utils.trace_wrapper import trace_wrapper
from deal_pilot.agents.main_agent_state import MainAgentState
from deal_pilot.middlewares.turn_summary import turn_summary
from deal_pilot.agents.agent_factory import AgentFactory


class MainAgentFactory(AgentFactory):
    @property
    def name(self) -> str:
        return "main_agent"

    def get_state_schema(self) -> type[DeepAgentState] | None:
        return MainAgentState

    def get_business_middlewares(self) -> Sequence[AgentMiddleware[Any, None, Any]]:
        return [turn_summary, OntologyContextMiddleware()]


main_agent_factory = MainAgentFactory()

factory = main_agent_factory.factory

factory_with_trace = trace_wrapper(factory)
