"""本体更新工作流的输入校验、审核卡片及恢复命令转换。"""

from langgraph_sdk.schema import Command
from pydantic import JsonValue, ValidationError

from agent_project.infra.nacos.nacos_config import get_config
from agent_project.infra.nacos.nacos_schemas import WorkflowConfig
from agent_project.core.contracts.card import ApprovalInteraction
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.domains.workflow_engine.spec import WorkflowCardConfig, WorkflowSpec
from agent_project.core.context import get_user_id


def validate_agent_input(input: dict[str, JsonValue]) -> None:
    """Agent 只能提供 title、description、sparql 三个非空字符串。"""
    fields = ("title", "description", "sparql")
    for field in input:
        if field not in fields:
            raise ValueError(f"Agent 输入不允许包含字段：{field}")
    for field in fields:
        value = input.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")


async def convert_agent_input(input: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """为已校验的业务输入补齐发起人、审核人及免审配置，不启动工作流。"""
    requester_id = get_user_id()
    try:
        config = await get_config("workflow_config", WorkflowConfig)
    except ValidationError as exc:
        # 避免 LangChain 将远程配置错误归为模型可修复的参数错误。
        raise RuntimeError("Nacos workflow_config 配置校验失败") from exc
    return {
        **input,
        "requester_open_id": requester_id,
        "fde_open_id": config.ontology_update.fde_open_id or requester_id,
        "supervisor_open_id": config.ontology_update.supervisor_open_id or requester_id,
        "skip_self_review": config.ontology_update.skip_self_review,
    }


def validate_input(input: dict[str, JsonValue]) -> None:
    """校验申请字段，通过返回 None，失败抛 ValueError，不修改输入。"""
    for field in (
        "title",
        "sparql",
        "description",
        "supervisor_open_id",
        "fde_open_id",
        "requester_open_id",
    ):
        value = input.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
    if not isinstance(input.get("skip_self_review", False), bool):
        raise ValueError("skip_self_review 必须是布尔值")


def get_title_and_description(input: dict[str, JsonValue]) -> tuple[str, str]:
    """使用本体更新申请的标题和描述，不修改输入。"""
    title = input.get("title")
    description = input.get("description")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title 必须是非空字符串")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("description 必须是非空字符串")
    return title, description


def build_card(interrupt_value: dict[str, JsonValue]) -> WorkflowCardConfig:
    """将审核中断内容转为卡片配置，不修改输入或查询、发送消息。"""
    fields: dict[str, str] = {}
    for field in ("open_id", "stage", "title", "description", "sparql"):
        value = interrupt_value.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
        fields[field] = value
    if fields["stage"] not in ("fde", "supervisor"):
        raise ValueError("stage 必须是 fde 或 supervisor")
    content = f"### {fields['title']}\n\n{fields['description']}"
    if fields["stage"] == "fde":
        content += f"\n\n待执行的SparQL语句：\n\n```sparql\n{fields['sparql']}\n```"
    return WorkflowCardConfig(
        open_id=fields["open_id"],
        status="等待 FDE 审核" if fields["stage"] == "fde" else "等待主管审核",
        content=content,
        interaction=ApprovalInteraction(),
    )


def get_related_open_ids(input: dict[str, JsonValue]) -> list[str]:
    """返回发起人、FDE、主管，按角色顺序去重，包括免审角色。"""
    open_ids: list[str] = []
    for field in ("requester_open_id", "fde_open_id", "supervisor_open_id"):
        value = input.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")
        if value not in open_ids:
            open_ids.append(value)
    return open_ids


def build_command(event: FeishuEvent) -> Command:
    """将同意/拒绝事件转为指定中断的布尔恢复值，不核验审核权限或执行恢复。"""
    if event.event_type != "card.action.trigger":
        raise ValueError("必须是卡片交互事件")
    body = event.payload.get("event")
    action = body.get("action") if isinstance(body, dict) else None
    value = action.get("value") if isinstance(action, dict) else None
    if not isinstance(value, dict) or value.get("kind") != "approval":
        raise ValueError("必须是审批卡片回调")
    decision = value.get("decision")
    if decision not in ("approve", "reject"):
        raise ValueError("decision 必须是 approve 或 reject")
    payload = value.get("payload")
    interrupt_id = payload.get("interrupt_id") if isinstance(payload, dict) else None
    if not isinstance(interrupt_id, str) or not interrupt_id.strip():
        raise ValueError("回调缺少有效的 interrupt_id")
    return {"resume": {interrupt_id: decision == "approve"}}


spec = WorkflowSpec(
    validate_agent_input=validate_agent_input,
    convert_agent_input=convert_agent_input,
    validate_input=validate_input,
    get_title_and_description=get_title_and_description,
    get_related_open_ids=get_related_open_ids,
    build_card=build_card,
    build_command=build_command,
)
