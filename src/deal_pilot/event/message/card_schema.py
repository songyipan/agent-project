from copy import deepcopy

from pydantic import BaseModel, Field, JsonValue, field_validator

from deal_pilot.event.message.status import CardStatus
from deal_pilot.feishu.api import Card
from deal_pilot.utils.run_agent import AgentStatus

STATUS_ID = "status"
CONTENT_ID = "answer"
INTERACTION_ID = "interaction_form"
INTERACTION_ERROR_ID = "interaction_error"
SELECT_SUBMIT_ID = "submit_choice"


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
    card: Card,
    interaction: ApprovalInteraction | SingleSelectInteraction,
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
    interaction: ApprovalInteraction | SingleSelectInteraction,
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
