"""图内 Agent 使用销售负责人的私有沙箱与工具身份。"""

from langchain_core.runnables import RunnableConfig

from agent_project.workflows.interactive.sales_proposal.state import SalesProposalState
from agent_project.domains.workflow_engine.service import _WORKFLOW_USER_ID
from agent_project.core.context import get_user_id


def agent_config(state: SalesProposalState, config: RunnableConfig) -> RunnableConfig:
    """只允许可信工作流入口或本人使用负责人身份，拒绝跨用户沙箱访问。"""
    owner = state["sales_owner_open_id"]
    if get_user_id() not in (_WORKFLOW_USER_ID, owner):
        raise PermissionError("当前身份不能访问此销售负责人的 Agent 执行环境")
    return {
        **config,
        "configurable": {**config.get("configurable", {}), "langgraph_auth_user_id": owner},
    }
