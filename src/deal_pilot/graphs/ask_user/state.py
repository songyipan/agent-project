from typing import Literal, NotRequired, Self, TypedDict

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from deal_pilot.event.message.card_schema import FormField, FormInteraction, SelectOption, SingleSelectInteraction


class QuestionInput(BaseModel):
    """Agent 可填写的问题；用户身份由转换契约补齐。"""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    kind: Literal["single_select", "approval", "form"] = "single_select"
    options: list[SelectOption] = Field(default_factory=list)
    fields: list[FormField] = Field(default_factory=list)
    submit_label: str = Field(default="提交", min_length=1)

    @model_validator(mode="after")
    def validate_interaction(self) -> Self:
        if self.kind == "single_select":
            SingleSelectInteraction(options=self.options, allow_custom=True)
            if any(not option.label.strip() or not option.value.strip() for option in self.options):
                raise ValueError("选项 label 和 value 不能是空白字符串")
        elif self.options:
            raise ValueError("仅 single_select 接受顶层 options；表单选项应放在对应字段中")
        if self.kind == "form":
            FormInteraction(fields=self.fields, submit_label=self.submit_label)
            if any(not option.label.strip() for field in self.fields for option in field.options):
                raise ValueError("表单选项 label 不能是空白字符串")
        elif self.fields or self.submit_label != "提交":
            raise ValueError("仅 form 接受 fields 和自定义 submit_label")
        return self


class WorkflowInput(QuestionInput):
    requester_open_id: str = Field(min_length=1)


class AskUserInput(TypedDict):
    title: str
    description: str
    requester_open_id: str
    kind: NotRequired[Literal["single_select", "approval", "form"]]
    options: NotRequired[list[dict[str, str]]]
    fields: NotRequired[list[dict[str, JsonValue]]]
    submit_label: NotRequired[str]


class AskUserState(AskUserInput):
    answer: NotRequired[dict[str, JsonValue]]
    status: NotRequired[Literal["completed"]]
