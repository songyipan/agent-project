"""节点三：把完整报价交给产物生成 Agent，要求生成并部署 PDF。"""

from pathlib import PurePosixPath
from urllib.parse import urlsplit
from typing import Literal

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from agent_project.agents.delivery_agent import DeliveryResponse, factory
from agent_project.agents.proposal_info_agent import ProposalInfoResponse
from agent_project.workflows.interactive.sales_proposal.agent_context import agent_config
from agent_project.workflows.interactive.sales_proposal.state import SalesProposalState
from agent_project.domains.workflow_engine.service import record_workflow_status
from agent_project.core.context import get_thread_id


async def generate_proposal(state: SalesProposalState, config: RunnableConfig) -> Command[Literal["collect_information", "notify_result"]]:
    info = ProposalInfoResponse.model_validate(state.get("info_response"))
    if info.questions:
        raise ValueError("仍有待确认问题，不能生成报价 PDF")
    child_config = agent_config(state, config)
    message = (
        "请使用 sales-proposal Skill，基于下面已经补齐的报价 JSON 和依据生成正式 PDF，"
        "完成 Skill 要求的检查并通过 deploy 工具部署，返回 PDF 文件及实际访问链接。"
        "不得自行改变已确认的商务数据；不足或失败通过 DeliveryResponse.gaps 如实返回。"
        "不询问用户，不启动工作流，不发送消息。为本工作流使用独立报价项目/部署目录，避免覆盖其他报价。\n"
        f"工作流 ID：{get_thread_id()}\n\n报价 JSON：\n{info.proposal.model_dump_json(indent=2)}"
        f"\n\n依据：\n{info.information}"
    )
    agent = await factory()
    result = await agent.ainvoke({"messages": [
        HumanMessage(content=message, additional_kwargs={"type": "event"}),
    ]}, child_config)
    response = DeliveryResponse.model_validate(result["structured_response"])
    gaps = list(response.gaps)
    pdfs = [artifact for artifact in response.artifacts
            if PurePosixPath(artifact.sandbox_path).is_absolute()
            and PurePosixPath(artifact.sandbox_path).suffix.lower() == ".pdf"
            and artifact.url and urlsplit(artifact.url).scheme in ("http", "https")
            and urlsplit(artifact.url).netloc]
    if not pdfs:
        gaps.append("未取得具有实际访问链接的 PDF 产物")
    if response.status != "completed":
        gaps.append(f"产物生成未完成：{response.status}")
    await record_workflow_status(
        "产物生成发现缺口，交回报价信息补全：" + "；".join(gaps) if gaps else "报价 PDF 已生成并部署，准备通知双方主 Agent。"
    )
    if gaps:
        return Command(update={
            "generation_feedback": {"delivery_response": response.model_dump(mode="json"), "gaps": gaps},
            "status": "collecting",
        }, goto="collect_information")
    return Command(update={
        "delivery_response": response.model_dump(mode="json"), "status": "generated",
    }, goto="notify_result")
