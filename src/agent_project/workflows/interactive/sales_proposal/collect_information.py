"""节点一：报价信息补全子图保留完整状态，父图取得其结构化报价结果。"""

import json
from typing import Any, cast

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from pydantic import JsonValue
from langgraph.types import Overwrite

from agent_project.agents.proposal_info_agent import ProposalInfoResponse, factory
from agent_project.workflows.interactive.sales_proposal.agent_context import agent_config
from agent_project.workflows.interactive.sales_proposal.spec import CUSTOMER_FIELDS, PERSON_FIELDS, validate_input
from agent_project.workflows.interactive.sales_proposal.state import SalesProposalState
from agent_project.domains.workflow_engine.service import record_workflow_status


async def collect_information(state: SalesProposalState, config: RunnableConfig) -> dict[str, Any]:
    inputs = {field: state.get(field) for field in CUSTOMER_FIELDS + PERSON_FIELDS}
    validate_input(cast(dict[str, JsonValue], inputs))
    child_config = agent_config(state, config)
    if state.get("generation_feedback"):
        message = (
            "产物生成环节发现以下缺口，请结合已有上下文检索、补全或重新组织人工问题。"
            "解决这些缺口后返回更新后的完整报价 JSON；不能把未解决的缺口直接当作最终结果交给用户。\n"
        ) + json.dumps(state.get("generation_feedback"), ensure_ascii=False)
    elif state.get("info_response"):
        message = "以下是本轮人工答复，请结合已有上下文更新完整报价 JSON，并继续检查缺口与矛盾。\n" + json.dumps(
            list(state.get("answers", {}).values()), ensure_ascii=False,
        )
        await record_workflow_status("本轮报价信息表单已收齐。\n" + message)
    else:
        message = "请根据以下客户线索补齐销售报价信息，必要时检索企业资料；仍需人工决策时按角色返回表单问题。\n" + json.dumps(
            {field: state[field] for field in CUSTOMER_FIELDS}, ensure_ascii=False,
        )
    # True 让子图按父线程持久化，包括消息、工具结果及私有中间件状态。
    # 恢复时只提交新消息，避免重复回灌历史；实际检查点存储由 Server 提供。
    agent = await factory(checkpointer=True)
    result = await agent.ainvoke({"messages": [
        HumanMessage(content=message, additional_kwargs={"type": "event"}),
    ]}, child_config)
    response = ProposalInfoResponse.model_validate(result["structured_response"])
    await record_workflow_status(
        f"报价信息补全完成，本轮待确认问题：{len(response.questions)} 个。\n{response.information}"
    )
    return {
        "info_response": response.model_dump(mode="json"),
        "answers": Overwrite({}),
        "generation_feedback": None,
        "status": "collecting" if response.questions else "ready",
    }
