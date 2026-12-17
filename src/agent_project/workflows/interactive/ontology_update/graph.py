from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent_project.workflows.interactive.ontology_update.nodes import (
    execute_update,
    fde_review,
    initialize,
    supervisor_review,
)
from agent_project.workflows.interactive.ontology_update.state import OntologyUpdateInput, OntologyUpdateState
from agent_project.infra.observability.trace_wrapper import trace_wrapper


async def factory() -> CompiledStateGraph[
    OntologyUpdateState, None, OntologyUpdateInput, OntologyUpdateState
]:
    """构建本体更新图，持久化由 Agent Server 管理。"""
    builder = StateGraph(OntologyUpdateState, input_schema=OntologyUpdateInput)
    builder.add_node("initialize", initialize)
    builder.add_node("fde_review", fde_review)
    builder.add_node("supervisor_review", supervisor_review)
    builder.add_node("execute_update", execute_update)
    builder.add_edge(START, "initialize")
    builder.add_edge("initialize", "fde_review")
    # 审核节点通过 Command 决定进入下一步还是结束，不能再添加静态出边。
    builder.add_edge("execute_update", END)
    return builder.compile(name="ontology_update")


factory_with_trace = trace_wrapper(factory)
