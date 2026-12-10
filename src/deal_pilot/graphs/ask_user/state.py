from typing import Literal, NotRequired, Self, TypedDict

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from deal_pilot.event.message.card_schema import SelectOption, SingleSelectInteraction


class QuestionInput(BaseModel):
    """Agent 可填写的问题；用户身份由转换契约补齐。"""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    kind: Literal["single_select", "approval"] = "single_select"
    options: list[SelectOption] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_options(self) -> Self:
        if self.kind == "single_select":
            SingleSelectInteraction(options=self.options, allow_custom=True)
            if any(not option.label.strip() or not option.value.strip() for option in self.options):
                raise ValueError("选项 label 和 value 不能是空白字符串")
        elif self.options:
            raise ValueError("approval 不接受 options，只提供同意和拒绝")
        return self


class WorkflowInput(QuestionInput):
    requester_open_id: str = Field(min_length=1)


class AskUserInput(TypedDict):
    title: str
    description: str
    requester_open_id: str
    kind: NotRequired[Literal["single_select", "approval"]]
    options: NotRequired[list[dict[str, str]]]


class AskUserState(AskUserInput):
    answer: NotRequired[dict[str, JsonValue]]
    status: NotRequired[Literal["completed"]]
