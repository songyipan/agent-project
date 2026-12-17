"""依次验证卡片交互、更新卡片，再处理业务。"""

from agent_project.interfaces.feishu.card.update import update_card, update_error
from agent_project.interfaces.feishu.card.validation import get_workflow_context, validate_callback
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.domains.workflow_engine.service import resume_workflow
from agent_project.domains.workflow_engine.execution_lock import workflow_lock


async def card_handler(event: FeishuEvent) -> None:
    context = get_workflow_context(event)
    if context is not None:
        # 包含验证到恢复的整个过程；第二份提交等待第一份推进完成后再核验。
        async with workflow_lock(context[1]):
            await _handle_card(event)
    else:
        await _handle_card(event)


async def _handle_card(event: FeishuEvent) -> None:
    body = event.payload.get("event")
    operator = body.get("operator") if isinstance(body, dict) else None
    open_id = operator.get("open_id") if isinstance(operator, dict) else None
    if not isinstance(open_id, str) or not open_id.strip():
        raise ValueError("卡片交互回调缺少操作人的 open_id")

    error = await validate_callback(event)
    if error is not None:
        await update_error(event, error)
        return
    await update_card(event)
    await handle_business(event)


async def handle_business(event: FeishuEvent) -> None:
    """将已通过验证的工作流卡片事件交给恢复入口；普通卡片无需后续业务。"""
    context = get_workflow_context(event)
    if context is None:
        return
    workflow_name, thread_id, _ = context
    await resume_workflow(workflow_name, thread_id, event, wait=True)
