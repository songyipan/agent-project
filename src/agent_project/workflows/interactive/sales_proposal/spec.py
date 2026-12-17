"""销售报价的业务输入、人员补齐及信息表单契约。"""

from langgraph_sdk.schema import Command
from pydantic import JsonValue, ValidationError

from agent_project.infra.nacos.nacos_config import get_config
from agent_project.infra.nacos.nacos_schemas import WorkflowConfig
from agent_project.core.contracts.card import FormInteraction
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.workflows.interactive.ask_user.spec import build_command as build_form_command
from agent_project.domains.workflow_engine.spec import WorkflowCardConfig, WorkflowSpec
from agent_project.core.context import get_user_id

CUSTOMER_FIELDS = (
    "customer_name", "contact_name", "contact_info", "requirements",
    "usage_scale", "budget", "delivery_requirements",
)
PERSON_FIELDS = ("supervisor_open_id", "sales_owner_open_id")


def _validate_fields(input: dict[str, JsonValue], fields: tuple[str, ...]) -> None:
    for field in input:
        if field not in fields:
            raise ValueError(f"输入不允许包含字段：{field}")
    for field in fields:
        value = input.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
        if field in PERSON_FIELDS and any(char.isspace() for char in value):
            raise ValueError(f"{field} 不能包含空白字符")


def validate_agent_input(input: dict[str, JsonValue]) -> None:
    _validate_fields(input, CUSTOMER_FIELDS)


async def convert_agent_input(input: dict[str, JsonValue]) -> dict[str, JsonValue]:
    owner = get_user_id()
    try:
        config = await get_config("workflow_config", WorkflowConfig)
    except ValidationError as exc:
        raise RuntimeError("Nacos workflow_config 配置校验失败") from exc
    supervisor = config.sales_proposal.supervisor_open_id
    if not supervisor.strip():
        supervisor = owner
    elif any(char.isspace() for char in supervisor):
        raise RuntimeError("请配置 workflow_config.sales_proposal.supervisor_open_id 为有效 OpenID")
    return {**input, "sales_owner_open_id": owner, "supervisor_open_id": supervisor}


def validate_input(input: dict[str, JsonValue]) -> None:
    _validate_fields(input, CUSTOMER_FIELDS + PERSON_FIELDS)


def get_title_and_description(input: dict[str, JsonValue]) -> tuple[str, str]:
    validate_input(input)
    return f"{input['customer_name']}销售报价", f"需求：{input['requirements']}；预算：{input['budget']}"


def get_related_open_ids(input: dict[str, JsonValue]) -> list[str]:
    validate_input(input)
    return list(dict.fromkeys(str(input[field]) for field in ("sales_owner_open_id", "supervisor_open_id")))


def build_card(interrupt_value: dict[str, JsonValue]) -> WorkflowCardConfig:
    if interrupt_value.get("stage") != "collect_information":
        raise ValueError("销售报价只接受信息补全表单中断")
    for field in ("open_id", "title", "content"):
        value = interrupt_value.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
    return WorkflowCardConfig(
        open_id=str(interrupt_value["open_id"]),
        status="等待补充报价信息",
        content=f"### {interrupt_value['title']}\n\n{interrupt_value['content']}",
        interaction=FormInteraction.model_validate({"fields": interrupt_value.get("fields")}),
    )


def build_command(event: FeishuEvent) -> Command:
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if not isinstance(value, dict) or value.get("kind") != "form":
        raise ValueError("销售报价只接受表单回调")
    return build_form_command(event)


spec = WorkflowSpec(
    validate_agent_input=validate_agent_input,
    convert_agent_input=convert_agent_input,
    validate_input=validate_input,
    get_title_and_description=get_title_and_description,
    get_related_open_ids=get_related_open_ids,
    build_card=build_card,
    build_command=build_command,
)
