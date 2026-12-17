"""在表单内显示验证错误，或将交互表单替换为提交结果。"""

from agent_project.interfaces.feishu.card.validation import read_form_submission
from agent_project.core.contracts.card import (
    FORM_SUBMIT_ID, INTERACTION_ERROR_ID, INTERACTION_ID, SELECT_SUBMIT_ID, escape_card_text,
)
from agent_project.infra.feishu.api import CardAPI
from agent_project.infra.feishu.event import FeishuEvent


async def update_card(event: FeishuEvent) -> None:
    """根据回传类型更新原卡片，使用本次回调携带的更新序号。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    if not isinstance(action, dict):
        raise ValueError("卡片交互回调缺少 action")
    value = action.get("value") or {}
    if not isinstance(value, dict):
        raise ValueError("卡片交互回调的 value 必须是对象")
    kind = value.get("kind")
    if kind == "approval":
        decision = value.get("decision")
        if decision not in ("approve", "reject"):
            raise ValueError("审批回调的 decision 必须是 approve 或 reject")
        content = (
            "<font color='green'>✓ 已同意</font>"
            if decision == "approve" else "<font color='red'>✗ 已拒绝</font>"
        )
    elif kind == "single_select":
        form = action.get("form_value") or {}
        if not isinstance(form, dict):
            raise ValueError("卡片交互回调的 form_value 必须是对象")
        custom_text = form.get("custom_text")
        choice = form.get("choice")
        allow_custom = value.get("allow_custom", "custom_text" in form)
        if allow_custom and isinstance(custom_text, str) and custom_text.strip():
            selected = custom_text.strip()
        elif isinstance(choice, str) and choice.strip():
            selected = choice
        else:
            raise ValueError("单选回调缺少有效的选择结果")
        text = f"已选择：{selected}"
        # 用户输入按文字展示，不解释成 Markdown 链接、图片或飞书标签。
        content = escape_card_text(text)
    elif kind == "form":
        interaction, form = read_form_submission(event)
        error = interaction.validate_values(form)
        if error is not None:
            raise ValueError(error)
        lines = ["<font color='green'>✓ 已提交</font>"]
        for field in interaction.fields:
            submitted = form.get(field.name)
            text = submitted if isinstance(submitted, str) and submitted.strip() else "未填写"
            if field.type == "single_select":
                text = next((option.label for option in field.options if option.value == submitted), text)
            lines.append(f"{escape_card_text(field.label)}：{escape_card_text(text)}")
        content = "\n".join(lines)
    else:
        raise ValueError("不支持的卡片交互类型")

    sequence = value.get("update_sequence")
    if type(sequence) is not int or not 1 <= sequence <= 2147483647:
        raise ValueError("回调缺少有效的 update_sequence，请重新生成交互卡片")
    context = body.get("context") if isinstance(body, dict) else None
    message_id = context.get("open_message_id") if isinstance(context, dict) else None
    if not isinstance(message_id, str) or not message_id.strip():
        raise ValueError("卡片交互回调缺少 open_message_id")

    api = CardAPI()
    card_id = await api.id_from_message(message_id)
    await api.update_element(
        card_id, INTERACTION_ID,
        {"tag": "markdown", "element_id": INTERACTION_ID, "content": content},
        sequence=sequence,
    )


async def update_error(event: FeishuEvent, error: str) -> None:
    """在单选或通用表单内显示错误并刷新提交序号，保留已有输入和选项。"""
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if not isinstance(value, dict) or value.get("kind") not in ("single_select", "form"):
        raise ValueError("当前错误提示区域仅支持单选或通用表单")
    sequence = value.get("update_sequence")
    if type(sequence) is not int or not 1 <= sequence < 2147483647:
        raise ValueError("回调缺少可继续更新的 update_sequence，请重新生成交互卡片")
    context = body.get("context") if isinstance(body, dict) else None
    message_id = context.get("open_message_id") if isinstance(context, dict) else None
    if not isinstance(message_id, str) or not message_id.strip():
        raise ValueError("卡片交互回调缺少 open_message_id")

    content = escape_card_text(error)
    api = CardAPI()
    card_id = await api.id_from_message(message_id)
    # 一次请求同时更新错误文字和按钮回传参数；不替换表单或输入组件。
    await api.batch_update(card_id, [
        {
            "action": "partial_update_element",
            "params": {
                "element_id": INTERACTION_ERROR_ID,
                "partial_element": {"content": f"<font color='red'>{content}</font>"},
            },
        },
        {
            "action": "partial_update_element",
            "params": {
                "element_id": FORM_SUBMIT_ID if value["kind"] == "form" else SELECT_SUBMIT_ID,
                "partial_element": {"behaviors": [{
                    "type": "callback",
                    "value": {**value, "update_sequence": sequence + 1},
                }]},
            },
        },
    ], sequence=sequence)
