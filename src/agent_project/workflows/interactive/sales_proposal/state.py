import operator
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import JsonValue


class SalesProposalInput(TypedDict):
    """销售报价方案的输入；客户线索与人员字段均必填，无默认值。"""

    supervisor_open_id: str
    """销售主管的飞书 OpenID。"""
    sales_owner_open_id: str
    """销售负责人的飞书 OpenID。"""

    customer_name: str
    """客户的企业或组织名称。"""
    contact_name: str
    """客户方的业务对接人。"""
    contact_info: str
    """至少一种联系方式，如电话、邮箱或飞书账号。"""
    requirements: str
    """业务使用场景、要解决的问题和预期效果。"""
    usage_scale: str
    """用户数、并发量或数据量等规模信息，允许提供估计值。"""
    budget: str
    """预算金额或范围，也可明确填写“预算未明确”。"""
    delivery_requirements: str
    """交付时间、部署环境及服务要求，尚未确定的事项需明确标注。"""


class SalesProposalOutput(TypedDict, total=False):
    info_response: dict[str, JsonValue]
    """报价信息补全 Agent 本轮的 proposal、information 和 questions。"""
    delivery_response: dict[str, JsonValue]
    """产物生成 Agent 的生成与部署结果。"""
    status: Literal["collecting", "ready", "generated", "completed"]
    notifications_scheduled: list[str]
    """已安排 main_agent 通知的 OpenID；不表示通知已送达。"""


class SalesProposalState(SalesProposalInput, SalesProposalOutput):
    answers: Annotated[dict[str, dict[str, JsonValue]], operator.or_]
    """按 OpenID 合并并行回答；本轮收齐交回报价信息补全 Agent 后重置。"""
    generation_feedback: NotRequired[dict[str, JsonValue] | None]
    """产物生成发现的内部缺口，交回信息补全，不作为最终输出。"""


class InformationTask(TypedDict):
    open_id: str
    title: str
    questions: list[dict[str, JsonValue]]
