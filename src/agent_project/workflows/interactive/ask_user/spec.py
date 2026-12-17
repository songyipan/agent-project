"""用户询问的输入、卡片和恢复契约。"""

from langgraph_sdk.schema import Command
from pydantic import JsonValue

from agent_project.core.contracts.card import ApprovalInteraction, FormInteraction, SingleSelectInteraction
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.ask_user.state import QuestionInput, WorkflowInput
from agent_project.domains.workflow_engine.spec import WorkflowCardConfig, WorkflowSpec
from agent_project.core.context import get_user_id


def validate_agent_input(input: dict[str, JsonValue]) -> None:
    QuestionInput.model_validate(input)


async def convert_agent_input(input: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return {**input, "requester_open_id": get_user_id()}


def validate_input(input: dict[str, JsonValue]) -> None:
    WorkflowInput.model_validate(input)


def get_title_and_description(input: dict[str, JsonValue]) -> tuple[str, str]:
    question = WorkflowInput.model_validate(input)
    return question.title, question.description


def get_related_open_ids(input: dict[str, JsonValue]) -> list[str]:
    return [WorkflowInput.model_validate(input).requester_open_id]


def build_card(interrupt_value: dict[str, JsonValue]) -> WorkflowCardConfig:
    question = WorkflowInput.model_validate(interrupt_value)
    interaction: ApprovalInteraction | SingleSelectInteraction | FormInteraction
    if question.kind == "form":
        interaction = FormInteraction(fields=question.fields, submit_label=question.submit_label)
    elif question.kind == "single_select":
        interaction = SingleSelectInteraction(options=question.options, allow_custom=True)
    else:
        interaction = ApprovalInteraction()
    return WorkflowCardConfig(
        open_id=question.requester_open_id,
        status="等待你填写表单" if question.kind == "form" else "等待你的决断",
        content=f"### {question.title}\n\n{question.description}",
        interaction=interaction,
    )


def parse_answer(value: object) -> dict[str, JsonValue]:
    """统一恢复值，非空自定义内容优先于单选。"""
    if not isinstance(value, dict):
        raise ValueError("回答必须是对象")
    kind = value.get("kind")
    if kind == "approval":
        decision = value.get("decision")
        if not isinstance(decision, bool):
            raise ValueError("decision 必须是布尔值")
        return {"kind": kind, "decision": decision}
    if kind == "single_select":
        custom = value.get("custom_text")
        choice = value.get("choice")
        if isinstance(custom, str) and custom.strip():
            return {"kind": kind, "custom_text": custom.strip()}
        if isinstance(choice, str) and choice.strip():
            return {"kind": kind, "choice": choice}
        raise ValueError("请选择一个选项或填写自定义内容")
    if kind == "form":
        values = value.get("values")
        if not isinstance(values, dict) or any(
            not isinstance(key, str) or (item is not None and not isinstance(item, str))
            for key, item in values.items()
        ):
            raise ValueError("表单 values 必须是字段名到字符串或 null 的对象")
        return {"kind": kind, "values": dict(values)}
    raise ValueError("回答 kind 必须是 single_select、approval 或 form")


def build_command(event: FeishuEvent) -> Command:
    if event.event_type != "card.action.trigger":
        raise ValueError("必须是卡片交互事件")
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if not isinstance(value, dict):
        raise ValueError("卡片回调缺少 value")
    payload = value.get("payload")
    interrupt_id = payload.get("interrupt_id") if isinstance(payload, dict) else None
    if not isinstance(interrupt_id, str) or not interrupt_id.strip():
        raise ValueError("回调缺少有效的 interrupt_id")
    if value.get("kind") == "approval":
        decision = value.get("decision")
        if decision not in ("approve", "reject"):
            raise ValueError("decision 必须是 approve 或 reject")
        answer = parse_answer({"kind": "approval", "decision": decision == "approve"})
    elif value.get("kind") == "single_select":
        form = action.get("form_value") if isinstance(action, dict) else None
        if not isinstance(form, dict):
            raise ValueError("单选回调缺少 form_value")
        answer = parse_answer({
            "kind": "single_select",
            "choice": form.get("choice"),
            "custom_text": form.get("custom_text"),
        })
    elif value.get("kind") == "form":
        form = action.get("form_value") if isinstance(action, dict) else None
        answer = parse_answer({"kind": "form", "values": form})
    else:
        raise ValueError("必须是单选、审批或表单卡片回调")
    return {"resume": {interrupt_id: answer}}


spec = WorkflowSpec(
    validate_agent_input=validate_agent_input,
    convert_agent_input=convert_agent_input,
    validate_input=validate_input,
    get_title_and_description=get_title_and_description,
    get_related_open_ids=get_related_open_ids,
    build_card=build_card,
    build_command=build_command,
)
