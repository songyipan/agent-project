"""信息补全 → 表单循环 → PDF 生成 → 通知双方主 Agent。"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent_project.workflows.interactive.sales_proposal.ask_information import ask_information
from agent_project.workflows.interactive.sales_proposal.collect_information import collect_information
from agent_project.workflows.interactive.sales_proposal.generate_proposal import generate_proposal
from agent_project.workflows.interactive.sales_proposal.notify_result import notify_result
from agent_project.workflows.interactive.sales_proposal.route_questions import route_questions
from agent_project.workflows.interactive.sales_proposal.state import SalesProposalInput, SalesProposalOutput, SalesProposalState
from agent_project.infra.observability.trace_wrapper import trace_wrapper


async def factory() -> CompiledStateGraph[SalesProposalState, None, SalesProposalInput, SalesProposalOutput]:
    builder = StateGraph(SalesProposalState, input_schema=SalesProposalInput, output_schema=SalesProposalOutput)
    builder.add_node("collect_information", collect_information)
    builder.add_node("ask_information", ask_information)
    builder.add_node("generate_proposal", generate_proposal)
    builder.add_node("notify_result", notify_result)
    builder.add_edge(START, "collect_information")
    builder.add_conditional_edges("collect_information", route_questions, ["ask_information", "generate_proposal"])
    # 动态扇出的本轮表单全部完成后，才会再次执行信息补全节点。
    builder.add_edge("ask_information", "collect_information")
    # 产物节点用 Command 选择返回补全或通知成功，不添加静态出边。
    builder.add_edge("notify_result", END)
    return builder.compile(name="sales_proposal")


factory_with_trace = trace_wrapper(factory)
