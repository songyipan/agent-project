"""根据本轮问题与人员映射动态扇出，不为具体角色创建固定图分支。"""

from typing import Literal

from langgraph.types import Send

from agent_project.agents.proposal_info_agent import ProposalInfoResponse, ProposalQuestion
from agent_project.workflows.interactive.sales_proposal.state import InformationTask, SalesProposalState


def get_role_open_ids(state: SalesProposalState) -> dict[str, list[str]]:
    """当前业务的角色映射；扩展角色或一角色多人时集中调整这里。"""
    return {
        "sales_owner": [state["sales_owner_open_id"]],
        "sales_supervisor": [state["supervisor_open_id"]],
    }


def route_questions(state: SalesProposalState) -> list[Send] | Literal["generate_proposal"]:
    response = ProposalInfoResponse.model_validate(state.get("info_response"))
    if not response.questions:
        return "generate_proposal"
    people = get_role_open_ids(state)
    grouped: dict[str, list[ProposalQuestion]] = {}
    for question in response.questions:
        recipients = people.get(question.role, [])
        if not recipients:
            raise ValueError(f"未配置问题角色的接收人：{question.role}")
        for open_id in dict.fromkeys(recipients):
            if not open_id or any(char.isspace() for char in open_id):
                raise ValueError("问题接收人必须是有效 OpenID")
            grouped.setdefault(open_id, []).append(question)
    sends: list[Send] = []
    for open_id, questions in grouped.items():
        task: InformationTask = {
            "open_id": open_id,
            "title": f"{state['customer_name']}销售报价信息补全",
            "questions": [question.model_dump(mode="json") for question in questions],
        }
        sends.append(Send("ask_information", task))
    return sends
