import asyncio
import logging
from typing import Literal

from langgraph.errors import GraphInterrupt
from langgraph.types import Command, interrupt
from pydantic import JsonValue

from agent_project.infra.feishu.api import UserAPI
from agent_project.workflows.interactive.ontology_update.state import OntologyUpdateState
from agent_project.domains.workflow_engine.service import record_workflow_status
from agent_project.infra.graphdb.ontology import execute_sparql_update
from agent_project.agents.runner import send_agent_message


logger = logging.getLogger(__name__)
_notification_tasks: set[asyncio.Task[None]] = set()


async def _send_review_notification(message: str, open_id: str) -> None:
    """后台通知失败只记录日志，不影响审核或其他收件人。"""
    try:
        await send_agent_message("main_agent", message, user_id=open_id)
    except Exception:
        logger.exception("本体更新审核结果通知失败，收件人 OpenID：%s", open_id)


async def initialize(state: OntologyUpdateState) -> dict[str, JsonValue]:
    """校验申请并读取发起人、FDE 和主管信息，全部保存后再进入审核。"""
    for field in ("title", "sparql", "description", "supervisor_open_id", "fde_open_id", "requester_open_id"):
        value = state.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
    skip_self_review = state.get("skip_self_review", False)
    if not isinstance(skip_self_review, bool):
        raise ValueError("skip_self_review 必须是布尔值")
    api = UserAPI()
    requester_info = await api.get_user(state["requester_open_id"])
    fde_info = await api.get_user(state["fde_open_id"])
    supervisor_info = await api.get_user(state["supervisor_open_id"])
    return {
        "requester_info": requester_info,
        "fde_info": fde_info,
        "supervisor_info": supervisor_info,
        "skip_self_review": skip_self_review,
        "status": "initialized",
    }


async def _review(state: OntologyUpdateState, role: Literal["supervisor", "fde"]) -> bool:
    """记录审核中断及恢复后的结果，按 OpenID 去重后安排后台通知。"""
    requester_info = state.get("requester_info")
    fde_info = state.get("fde_info")
    supervisor_info = state.get("supervisor_info")
    if requester_info is None or fde_info is None or supervisor_info is None:
        raise RuntimeError("发起人、FDE 或主管信息尚未初始化")
    reviewer_info = supervisor_info if role == "supervisor" else fde_info
    reviewer_open_id = state["supervisor_open_id"] if role == "supervisor" else state["fde_open_id"]
    stage = "主管审核" if role == "supervisor" else "FDE 审核"
    try:
        decision = interrupt({
            "title": state["title"],
            "stage": role,
            "open_id": state["supervisor_open_id"] if role == "supervisor" else state["fde_open_id"],
            "sparql": state["sparql"],
            "description": state["description"],
            "requester_open_id": state["requester_open_id"],
            "requester_info": requester_info,
            "fde_info": fde_info,
            "supervisor_info": supervisor_info,
        })
    except GraphInterrupt:
        await record_workflow_status(
            f"本体更新流程已中断，等待{stage}。\n"
            f"标题：{state['title']}\n说明：{state['description']}\n"
            f"审核人：{reviewer_info.get('name') or '未提供姓名'}\n"
            f"OpenID：{reviewer_open_id}"
        )
        raise
    if not isinstance(decision, bool):
        raise ValueError("审核结果必须是布尔值 true 或 false")
    await record_workflow_status(
        f"{stage}已{'通过' if decision else '拒绝'}。\n\n"
        f"- 标题：{state['title']}\n"
        f"- 审核人：{reviewer_info.get('name') or '未提供姓名'}\n"
        f"- OpenID：{reviewer_open_id}"
    )
    message = (
        f"本体更新流程：{stage}已{'通过' if decision else '拒绝'}。\n"
        f"标题：{state['title']}\n说明：{state['description']}\n"
        f"审核人：{reviewer_info.get('name') or '未提供姓名'}\n"
        f"审核人 OpenID：{reviewer_open_id}"
    )
    recipients = [state["requester_open_id"]]
    if role == "supervisor":
        recipients.insert(0, state["fde_open_id"])
    for open_id in dict.fromkeys(recipients):
        task = asyncio.create_task(_send_review_notification(message, open_id))
        _notification_tasks.add(task)
        task.add_done_callback(_notification_tasks.discard)
    return decision


async def fde_review(state: OntologyUpdateState) -> Command[Literal["supervisor_review", "__end__"]]:
    if state.get("skip_self_review", False) and state["fde_open_id"] == state["requester_open_id"]:
        return Command(update={"status": "fde_skipped"}, goto="supervisor_review")
    if await _review(state, "fde"):
        return Command(update={"status": "fde_approved"}, goto="supervisor_review")
    return Command(update={"status": "rejected"}, goto="__end__")


async def supervisor_review(state: OntologyUpdateState) -> Command[Literal["execute_update", "__end__"]]:
    if state.get("skip_self_review", False) and state["supervisor_open_id"] == state["requester_open_id"]:
        return Command(update={"status": "supervisor_skipped"}, goto="execute_update")
    if await _review(state, "supervisor"):
        return Command(update={"status": "supervisor_approved"}, goto="execute_update")
    return Command(update={"status": "rejected"}, goto="__end__")


async def execute_update(state: OntologyUpdateState) -> dict[str, str]:
    """审核通过或按配置跳过后执行；数据库异常直接向调用方传播。"""
    await execute_sparql_update(state["sparql"])
    return {"status": "completed"}
