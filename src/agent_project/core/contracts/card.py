from __future__ import annotations

from copy import deepcopy
import html
import re
from typing import Any, Literal, Protocol, Self

from pydantic import BaseModel, Field, JsonValue, field_validator, model_validator

from agent_project.core.contracts.agent import AgentStatus
from agent_project.core.contracts.card_status import CardStatus


class InteractiveCard(Protocol):
    """支持流式收尾与追加交互组件的卡片抽象，避免契约层反向依赖飞书 SDK。"""

    @property
    def sequence(self) -> int: ...

    async def finish(self) -> Any: ...

    async def add_elements(
        self,
        elements: list[dict[str, JsonValue]],
        *,
        placement: Literal["append", "insert_before", "insert_after"] = ...,
        target_element_id: str | None = ...,
    ) -> Any: ...

STATUS_ID = "status"
CONTENT_ID = "answer"
INTERACTION_ID = "interaction_form"
INTERACTION_ERROR_ID = "interaction_error"
SELECT_SUBMIT_ID = "submit_choice"
FORM_SUBMIT_ID = "submit_form"


def escape_card_text(text: str) -> str:
    """将业务文字按纯文本展示，避免解释为 Markdown 或飞书标签。"""
    return re.sub(r"([\\`*_{}\[\]()#+.!|~-])", r"\\\1", html.escape(text, quote=False))


class ApprovalInteraction(BaseModel):
    """审批表单配置：通过同意、拒绝按钮提交审批结果和业务数据。"""

    payload: dict[str, JsonValue] = Field(default_factory=dict)


class SelectOption(BaseModel):
    """单选项：label 用于展示，value 用于标识用户的选择。"""

    label: str = Field(min_length=1)
    value: str = Field(min_length=1)


class SingleSelectInteraction(BaseModel):
    """单选表单配置：点击提交后回传，默认不预选。

    allow_custom 开启时展示自定义输入框，不追加额外选项。
    回调方应优先采用非空的 custom_text，否则使用 choice，并校验至少填写一项。
    """

    options: list[SelectOption] = Field(min_length=1)
    placeholder: str = "请选择"
    allow_custom: bool = False
    payload: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("options")
    @classmethod
    def validate_unique_values(cls, options: list[SelectOption]) -> list[SelectOption]:
        """选项标识必须唯一，以便后端区分用户的选择。"""
        values = [option.value for option in options]
        if len(values) != len(set(values)):
            raise ValueError("单选项的 value 不能重复")
        return options


class FormField(BaseModel):
    """表单字段定义；name 是提交结果的键，单选 default 使用选项 value。"""

    name: str = Field(min_length=1)
    label: str = Field(min_length=1)
    type: Literal["text", "textarea", "single_select"]
    required: bool = False
    placeholder: str = ""
    default: str | None = None
    options: list[SelectOption] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_options(self) -> Self:
        if not self.name.strip() or not self.label.strip():
            raise ValueError("字段 name 和 label 不能是空白字符串")
        if self.name in (INTERACTION_ID, FORM_SUBMIT_ID):
            raise ValueError("字段 name 不能与表单或提交按钮名称重复")
        if self.type == "single_select":
            if not self.options:
                raise ValueError("单选字段必须提供至少一个选项")
            values = [option.value for option in self.options]
            if any(not value.strip() for value in values):
                raise ValueError("单选字段的选项 value 不能是空白字符串")
            if len(values) != len(set(values)):
                raise ValueError("单选字段的选项 value 不能重复")
            if self.default is not None and self.default not in values:
                raise ValueError("单选字段的 default 必须是已有选项的 value")
        elif self.options:
            raise ValueError("文本字段不能配置 options")
        return self


class FormInteraction(BaseModel):
    """多个字段统一提交的表单契约。

    约定按钮 action.value 携带 kind="form" 和 payload，填写结果由
    action.form_value 按字段 name 返回；线程和中断标识由执行层补齐。
    工作流回调依据服务端当前中断的字段定义校验提交内容：错误时保留输入并
    展示提示，通过后展示提交结果，再由具体工作流转换为恢复命令。
    """

    fields: list[FormField] = Field(min_length=1)
    submit_label: str = Field(default="提交", min_length=1)
    payload: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("fields")
    @classmethod
    def validate_unique_names(cls, fields: list[FormField]) -> list[FormField]:
        names = [field.name for field in fields]
        if len(names) != len(set(names)):
            raise ValueError("同一表单的字段 name 不能重复")
        return fields

    def validate_values(self, form: dict[str, JsonValue]) -> str | None:
        """验证必填、字符串类型和选项范围，不改写用户输入或补回默认值。"""
        if set(form) - {field.name for field in self.fields}:
            return "提交内容包含未定义的字段，请重新填写。"
        for field in self.fields:
            value = form.get(field.name)
            if value is not None and not isinstance(value, str):
                return f"「{field.label}」必须填写文本。"
            if value is None or not value.strip():
                if field.required:
                    return f"请填写「{field.label}」。"
                continue
            if field.type == "single_select" and value not in {option.value for option in field.options}:
                return f"请为「{field.label}」选择有效选项。"
        return None


def create_card_json(*, content: str = "") -> dict[str, JsonValue]:
    """创建处理中卡片；默认空正文，不包含交互区域。"""
    return {
        "schema": "2.0",
        "config": {"width_mode": "fill"},
        "body": {
            "direction": "vertical",
            "padding": "16px 16px 16px 16px",
            "elements": [
                {
                    "tag": "markdown",
                    "element_id": STATUS_ID,
                    "content": (
                        f"<font color='grey'>{CardStatus(AgentStatus.PROCESSING).get_text()}</font>"
                    ),
                    "text_size": "notation",
                    "text_align": "left",
                    "margin": "0px 0px 8px 0px",
                },
                {
                    "tag": "hr",
                    "margin": "0px 0px 8px 0px",
                },
                {
                    "tag": "markdown",
                    "element_id": CONTENT_ID,
                    "content": content or " ",
                    "text_size": "normal",
                    "text_align": "left",
                    "margin": "0px 0px 0px 0px",
                },
            ],
        },
    }


async def append_interaction(
    card: InteractiveCard,
    interaction: ApprovalInteraction | SingleSelectInteraction | FormInteraction,
) -> None:
    """结束流式后，在正文后追加交互表单并交接下一次更新序号。

    卡片需包含 CONTENT_ID 对应的正文组件；同一卡片只追加一次。
    调用前须完成其他更新，调用后生成端不再操作此卡片（包括 finish）。
    回调使用预留序号显示错误并刷新下一次序号，或替换表单为结果文字。
    """
    if card.sequence > 2147483644:
        raise ValueError("卡片剩余 sequence 不足以完成收尾、追加和交互更新")
    await card.finish()
    # add_elements 消耗一个序号，紧接着的序号留给回调更新。
    update_sequence = card.sequence + 2
    await card.add_elements(
        [{"tag": "hr"}, _create_interaction_form(interaction, update_sequence=update_sequence)],
        placement="insert_after",
        target_element_id=CONTENT_ID,
    )


def _create_interaction_form(
    interaction: ApprovalInteraction | SingleSelectInteraction | FormInteraction,
    *, update_sequence: int,
) -> dict[str, JsonValue]:
    """组装表单；业务参数随提交按钮回传，表单字段通过 name 标识。"""
    elements: list[JsonValue] = []
    if isinstance(interaction, ApprovalInteraction):
        for decision, label, style in (
            ("approve", "同意", "primary"),
            ("reject", "拒绝", "danger"),
        ):
            elements.append({
                "tag": "button",
                "name": decision,
                "text": {"tag": "plain_text", "content": label},
                "type": style,
                "form_action_type": "submit",
                "behaviors": [{
                    "type": "callback",
                    "value": {
                        "kind": "approval",
                        "decision": decision,
                        "update_sequence": update_sequence,
                        "payload": deepcopy(interaction.payload),
                    },
                }],
            })
    elif isinstance(interaction, FormInteraction):
        for field in interaction.fields:
            elements.append({
                "tag": "markdown",
                "content": escape_card_text(field.label) + ("（必填）" if field.required else ""),
            })
            component: dict[str, JsonValue] = {
                "tag": "select_static" if field.type == "single_select" else "input",
                "name": field.name,
                "required": field.required,
                "placeholder": {"tag": "plain_text", "content": field.placeholder},
                "width": "fill",
            }
            if field.type == "single_select":
                component["options"] = [
                    {"text": {"tag": "plain_text", "content": option.label}, "value": option.value}
                    for option in field.options
                ]
                if field.default is not None:
                    component["initial_option"] = field.default
            else:
                component["input_type"] = "multiline_text" if field.type == "textarea" else "text"
                if field.default is not None:
                    component["default_value"] = field.default
            elements.append(component)
        elements.extend([
            {"tag": "markdown", "element_id": INTERACTION_ERROR_ID, "content": " ", "text_size": "notation"},
            {
                "tag": "button",
                "name": FORM_SUBMIT_ID,
                "element_id": FORM_SUBMIT_ID,
                "text": {"tag": "plain_text", "content": interaction.submit_label},
                "type": "primary",
                "form_action_type": "submit",
                "behaviors": [{
                    "type": "callback",
                    "value": {
                        "kind": "form",
                        "fields": [field.model_dump(mode="json") for field in interaction.fields],
                        "update_sequence": update_sequence,
                        "payload": deepcopy(interaction.payload),
                    },
                }],
            },
        ])
    else:
        options: list[JsonValue] = [
            {
                "text": {"tag": "plain_text", "content": option.label},
                "value": option.value,
            }
            for option in interaction.options
        ]
        elements.append({
            "tag": "select_static",
            "name": "choice",
            "required": not interaction.allow_custom,
            "placeholder": {"tag": "plain_text", "content": interaction.placeholder},
            "options": options,
        })
        if interaction.allow_custom:
            elements.append({
                "tag": "markdown",
                "content": "填写自定义内容后，将忽略上面的选项；请选择一个选项或填写自定义内容。",
                "text_size": "notation",
            })
            elements.append({
                "tag": "input",
                "name": "custom_text",
                "label": {"tag": "plain_text", "content": "自定义内容"},
                "placeholder": {"tag": "plain_text", "content": "请输入自定义内容"},
                # 与下拉选项至少填写一项的校验留给业务回调。
                "required": False,
            })
        elements.append({
            "tag": "markdown",
            "element_id": INTERACTION_ERROR_ID,
            "content": " ",
            "text_size": "notation",
        })
        elements.append({
            "tag": "button",
            "name": "submit_choice",
            "element_id": SELECT_SUBMIT_ID,
            "text": {"tag": "plain_text", "content": "提交"},
            "type": "primary",
            "form_action_type": "submit",
            "behaviors": [{
                "type": "callback",
                "value": {
                    "kind": "single_select",
                    "allow_custom": interaction.allow_custom,
                    "update_sequence": update_sequence,
                    "payload": deepcopy(interaction.payload),
                },
            }],
        })
    form: dict[str, JsonValue] = {
        "tag": "form", "name": "interaction_form", "element_id": INTERACTION_ID,
        "elements": elements,
    }
    if isinstance(interaction, ApprovalInteraction):
        form.update({
            "direction": "horizontal",
            "horizontal_align": "right",
            "horizontal_spacing": "8px",
        })
    return form
