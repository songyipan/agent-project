import asyncio
import json
import logging

from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt
from pydantic import JsonValue

from agent_project.core.contracts.card import FormInteraction
from agent_project.workflows.interactive.ask_user.spec import parse_answer
from agent_project.workflows.interactive.ask_user.state import AskUserState, WorkflowInput
from agent_project.domains.workflow_engine.service import record_workflow_status
from agent_project.agents.runner import send_agent_message
from agent_project.core.context import get_thread_id

logger = logging.getLogger(__name__)
_notification_tasks: set[asyncio.Task[None]] = set()


async def _notify_agent(message: str, open_id: str) -> None:
    try:
        await send_agent_message("main_agent", message, user_id=open_id, message_type="event")
    except Exception:
        logger.exception("用户决断通知失败，收件人 OpenID：%s", open_id)


async def ask_user(state: AskUserState) -> dict[str, JsonValue]:
    """唯一节点：中断等待决断，恢复后记录结果并安排 Agent 通知。"""
    question = WorkflowInput.model_validate({
        key: value for key, value in state.items() if key not in ("answer", "status")
    })
    is_form = question.kind == "form"
    try:
        response = interrupt(question.model_dump(mode="json"))
    except GraphInterrupt:
        await record_workflow_status(
            f"{'等待用户填写表单。' if is_form else '等待用户决断。'}\n标题：{question.title}\n问题：{question.description}\n"
            f"用户 OpenID：{question.requester_open_id}"
        )
        raise
    answer = parse_answer(response)
    if answer["kind"] != question.kind:
        raise ValueError("回答类型与问题不匹配")
    if "choice" in answer and answer["choice"] not in {option.value for option in question.options}:
        raise ValueError("选择不在本次问题的选项中")
    if is_form:
        values = answer["values"]
        assert isinstance(values, dict)  # parse_answer 已验证回答结构。
        error = FormInteraction(fields=question.fields).validate_values(values)
        if error is not None:
            raise ValueError(error)
    await record_workflow_status(
        f"{'用户已提交表单。' if is_form else '用户已作出决断。'}\n标题：{question.title}\n"
        f"回答：{json.dumps(answer, ensure_ascii=False)}"
    )
    details: dict[str, JsonValue] = {
        "workflow_name": "ask_user",
        "thread_id": get_thread_id(),
        "title": question.title,
        "description": question.description,
        "options": [option.model_dump() for option in question.options],
        "answer": answer,
    }
    if is_form:
        details["fields"] = [field.model_dump(mode="json") for field in question.fields]
    message = (
        "用户已通过人在回路工作流提交表单，请结合原任务继续处理。\n"
        if is_form else "用户已通过人在回路工作流作出决断，请结合原任务继续处理。\n"
    ) + json.dumps(details, ensure_ascii=False)
    # 不能在工作流的 Server 执行名额内等待同一 Server 的 Agent 排队完成。
    task = asyncio.create_task(_notify_agent(message, question.requester_open_id))
    _notification_tasks.add(task)
    task.add_done_callback(_notification_tasks.discard)
    return {"answer": answer, "status": "completed"}
