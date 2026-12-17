from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent_project.workflows.interactive.ask_user.nodes import ask_user
from agent_project.workflows.interactive.ask_user.state import AskUserInput, AskUserState
from agent_project.infra.observability.trace_wrapper import trace_wrapper


async def factory() -> CompiledStateGraph[
    AskUserState, None, AskUserInput, AskUserState
]:
    builder = StateGraph(AskUserState, input_schema=AskUserInput)
    builder.add_node("ask_user", ask_user)
    builder.add_edge(START, "ask_user")
    builder.add_edge("ask_user", END)
    return builder.compile(name="ask_user")


factory_with_trace = trace_wrapper(factory)
