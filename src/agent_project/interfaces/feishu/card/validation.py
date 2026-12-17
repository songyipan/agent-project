"""卡片回调的业务输入验证。"""

from typing import cast

from pydantic import JsonValue

from agent_project.core.contracts.card import FormInteraction
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.domains.workflow_engine.registry import WORKFLOWS, WorkflowName
from agent_project.domains.workflow_engine.service import _get_client


async def validate_callback(event: FeishuEvent) -> str | None:
    """工作流先核验中断和处理人；填写错误返回提示，非法关联或无权限则抛错。"""
    if get_workflow_context(event) is not None:
        return await _validate_workflow_callback(event)
    validators = [_validate_custom_single_select, _validate_form_callback]
    for validator in validators:
        error = validator(event)
        if error is not None:
            return error

    return None


def _validate_form_callback(event: FeishuEvent) -> str | None:
    """普通表单仅用于展示，按回传的字段定义检查填写内容。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if isinstance(value, dict) and value.get("kind") == "form":
        interaction, form = read_form_submission(event)
        return interaction.validate_values(form)
    return None


def get_workflow_context(event: FeishuEvent) -> tuple[WorkflowName, str, str] | None:
    """读取工作流路由；无关联字段表示普通卡片，部分缺失或非法则报错。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    payload = value.get("payload") if isinstance(value, dict) else None
    if not isinstance(payload, dict):
        return None
    if not any(key in payload for key in ("workflow_name", "thread_id", "interrupt_id")):
        return None
    workflow_name = payload.get("workflow_name")
    if not isinstance(workflow_name, str) or workflow_name not in WORKFLOWS:
        raise ValueError("卡片回调缺少有效的 workflow_name")
    thread_id = payload.get("thread_id")
    interrupt_id = payload.get("interrupt_id")
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("卡片回调缺少有效的 thread_id")
    if not isinstance(interrupt_id, str) or not interrupt_id.strip():
        raise ValueError("卡片回调缺少有效的 interrupt_id")
    return cast(WorkflowName, workflow_name), thread_id, interrupt_id


async def _validate_workflow_callback(event: FeishuEvent) -> str | None:
    """更新卡片前核对 Server 上的工作流、中断和处理人，非法提交直接抛错。"""
    context = get_workflow_context(event)
    if context is None:
        return
    workflow_name, thread_id, interrupt_id = context
    body = event.payload.get("event")
    operator = body.get("operator") if isinstance(body, dict) else None
    open_id = operator.get("open_id") if isinstance(operator, dict) else None
    if not isinstance(open_id, str) or not open_id.strip():
        raise ValueError("卡片交互回调缺少操作人的 open_id")
    async with _get_client() as client:
        thread = await client.threads.get(thread_id)
    metadata = thread.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("workflow_name") != workflow_name:
        raise ValueError("卡片与线程所属工作流不匹配")
    if thread.get("status") != "interrupted":
        raise ValueError("工作流当前没有待处理的中断")
    for pending_list in thread.get("interrupts", {}).values():
        for pending in pending_list:
            if pending["id"] != interrupt_id:
                continue
            config = WORKFLOWS[workflow_name].build_card(pending["value"])
            if open_id != config.open_id:
                raise PermissionError("当前操作人不是此中断的处理人")
            body_action = body.get("action") if isinstance(body, dict) else None
            value = body_action.get("value") if isinstance(body_action, dict) else None
            kind = value.get("kind") if isinstance(value, dict) else None
            if isinstance(config.interaction, FormInteraction):
                if kind != "form":
                    raise ValueError("卡片交互类型与当前表单中断不匹配")
                submitted, form = read_form_submission(event)
                # 回传定义用于结果展示；必须与当前中断一致，校验仍使用服务端定义。
                if submitted.fields != config.interaction.fields:
                    raise ValueError("回传表单字段与当前中断不匹配")
                error = config.interaction.validate_values(form)
                if error is not None:
                    return error
                try:
                    WORKFLOWS[workflow_name].build_command(event)
                except ValueError as exc:
                    return str(exc) or "填写内容不符合业务要求，请检查后重新提交。"
                return None
            if kind == "form":
                raise ValueError("当前中断不接受通用表单提交")
            error = _validate_custom_single_select(event)
            if error is not None:
                return error
            WORKFLOWS[workflow_name].build_command(event)
            return
    raise ValueError("卡片对应的中断已失效或不存在")


def read_form_submission(event: FeishuEvent) -> tuple[FormInteraction, dict[str, JsonValue]]:
    """读取回传表单规格和原始字段值；工作流必须另与服务端中断核对。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if not isinstance(action, dict) or not isinstance(value, dict) or value.get("kind") != "form":
        raise ValueError("卡片回调缺少通用表单配置")
    interaction = FormInteraction.model_validate({"fields": value.get("fields")})
    form = action.get("form_value", {})
    if not isinstance(form, dict):
        raise ValueError("卡片交互回调的 form_value 必须是对象")
    return interaction, cast(dict[str, JsonValue], form)



def _validate_custom_single_select(event: FeishuEvent) -> str | None:
    """验证允许自定义内容的单选表单至少填写一项。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    if not isinstance(action, dict):
        raise ValueError("卡片交互回调缺少 action")
    value = action.get("value") or {}
    form = action.get("form_value") or {}
    if not isinstance(value, dict) or not isinstance(form, dict):
        raise ValueError("卡片交互回调的 value 和 form_value 必须是对象")
    if value.get("kind") != "single_select":
        return None
    if not value.get("allow_custom", "custom_text" in form):
        return None

    choice = form.get("choice")
    custom_text = form.get("custom_text")
    has_choice = isinstance(choice, str) and bool(choice.strip())
    has_custom_text = isinstance(custom_text, str) and bool(custom_text.strip())
    if not has_choice and not has_custom_text:
        return "请至少选择一个选项，或填写自定义内容。"

    return None
