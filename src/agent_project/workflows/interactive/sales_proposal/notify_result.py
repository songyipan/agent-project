"""节点四：不中断，后台通知参与人的 main_agent，由主 Agent 展示产物。"""

import asyncio
import json
import logging

from agent_project.workflows.interactive.sales_proposal.state import SalesProposalOutput, SalesProposalState
from agent_project.domains.workflow_engine.service import record_workflow_status
from agent_project.agents.runner import send_agent_message
from agent_project.core.context import get_thread_id

logger = logging.getLogger(__name__)
_notification_tasks: set[asyncio.Task[None]] = set()


async def _notify(message: str, open_id: str) -> None:
    try:
        await send_agent_message("main_agent", message, user_id=open_id, message_type="event")
    except Exception:
        logger.exception("销售报价结果通知失败，收件人 OpenID：%s", open_id)

async def notify_result(state: SalesProposalState) -> SalesProposalOutput:
    if state.get("status") != "generated" or not state.get("delivery_response"):
        raise ValueError("产物节点尚未返回结果，不能发送完成通知")
    recipients = list(dict.fromkeys([state["sales_owner_open_id"], state["supervisor_open_id"]]))
    message = (
        "销售报价工作流已完成 PDF 生成与部署，无需审批。请直接向当前用户交付以下 PDF 的实际链接，"
        "简要说明文件和版本，不要再次生成、发起工作流或询问确认。另一参与人由系统另行通知。\n"
    ) + json.dumps({
        "workflow_name": "sales_proposal", "thread_id": get_thread_id(),
        "customer_name": state["customer_name"],
        "delivery_response": state.get("delivery_response"),
    }, ensure_ascii=False)
    await record_workflow_status("报价结果已转交主 Agent 通知任务，接收人：" + "、".join(recipients))
    # 不能等待同一 Server 上排队的 main_agent；与 ask_user 的通知机制保持一致。
    for open_id in recipients:
        task = asyncio.create_task(_notify(message, open_id))
        _notification_tasks.add(task)
        task.add_done_callback(_notification_tasks.discard)
    return {"notifications_scheduled": recipients, "status": "completed"}
