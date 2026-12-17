"""以完整报价 JSON 为目标，检索补全数据、解决矛盾并按角色组织问题。"""

from datetime import date
from typing import Annotated, Literal, Self

from langchain.agents.structured_output import ToolStrategy
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_project.agents.base.agent_factory import AgentFactory
from agent_project.core.contracts.card import FormField, FormInteraction
from agent_project.infra.observability.trace_wrapper import trace_wrapper


type ProposalRole = Literal["sales_owner", "sales_supervisor"]


type ProposalText = Annotated[str, Field(min_length=1, pattern=r"\S")]


class ProposalDataModel(BaseModel):
    """报价数据拒绝额外字段；所有键必填，未知值显式使用 null。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ProposalConfiguration(ProposalDataModel):
    """与 sales-proposal/assets/schema.json 对齐，允许尚未确定的值为 null。"""

    name: ProposalText | None = Field(description="配置项名称")
    value: ProposalText | None = Field(description="具体配置内容")


class ProposalCustomer(ProposalDataModel):
    """与 sales-proposal/assets/schema.json 对齐，允许尚未确定的值为 null。"""

    customer_name: ProposalText | None = Field(description="客户企业或组织名称")
    contact_name: ProposalText | None = Field(description="客户方业务对接人")
    contact_info: ProposalText | None = Field(description="至少一种联系方式")
    requirements: ProposalText | None = Field(description="业务场景、要解决的问题和预期效果")
    usage_scale: ProposalText | None = Field(description="用户、并发或数据规模，允许明确的估计值")
    budget: ProposalText | None = Field(description="预算金额、范围，或明确填写预算未明确")
    delivery_requirements: ProposalText | None = Field(description="交付时间、部署环境和服务要求")


class ProposalDeliveryStage(ProposalDataModel):
    """与 sales-proposal/assets/schema.json 对齐，允许尚未确定的值为 null。"""

    stage: ProposalText | None = Field(description="交付阶段")
    period: ProposalText | None = Field(description="计划时间窗口")
    description: ProposalText | None = Field(description="阶段交付内容")


class ProposalQuoteItem(ProposalDataModel):
    """与 sales-proposal/assets/schema.json 对齐，允许尚未确定的值为 null。"""

    name: ProposalText | None = Field(description="产品或服务名称")
    code: ProposalText | None = Field(description="产品配置或服务编号")
    specification: ProposalText | None = Field(description="规格或服务范围")
    quantity: float | None = Field(gt=0, description="采购数量")
    unit: ProposalText | None = Field(description="数量单位，如台、项")
    unit_price: float | None = Field(ge=0, multiple_of=0.01, description="已确认的最终含税单价，人民币元")
    amount: float | None = Field(ge=0, multiple_of=0.01, description="已计算的含税行金额，人民币元")


class ProposalData(ProposalDataModel):
    """与 sales-proposal/assets/schema.json 对齐，允许尚未确定的值为 null。"""

    supplier: ProposalText | None = Field(description="供应商名称")
    project_name: ProposalText | None = Field(description="项目名称")
    quote_number: ProposalText | None = Field(description="报价编号")
    version: ProposalText | None = Field(description="报价版本")
    issue_date: date | None = Field(description="出具日期，JSON 使用 YYYY-MM-DD")
    valid_until: date | None = Field(description="报价有效期截止日期，JSON 使用 YYYY-MM-DD")
    customer: ProposalCustomer = Field(description="客户线索，保留所有字段；未知值为 null")
    summary: ProposalText | None = Field(description="项目目标概述")
    configuration: list[ProposalConfiguration] | None = Field(min_length=1, description="推荐配置")
    selection_basis: ProposalText | None = Field(description="选型依据及资料来源")
    solution_conditions: ProposalText | None = Field(description="方案适用条件和验证边界")
    items: list[ProposalQuoteItem] | None = Field(min_length=1, description="报价明细")
    total_amount: float | None = Field(ge=0, multiple_of=0.01, description="已计算的含税报价总额，人民币元")
    price_notes: ProposalText | None = Field(description="价格、折扣和含税口径说明")
    payment_terms: ProposalText | None = Field(description="付款安排")
    delivery_plan: list[ProposalDeliveryStage] | None = Field(min_length=1, description="交付计划")
    acceptance: ProposalText | None = Field(description="验收内容和客户配合事项")
    support: ProposalText | None = Field(description="售后服务范围与期限")
    exclusions: ProposalText | None = Field(description="本次报价不包含的内容")
    commercial_terms: ProposalText | None = Field(description="其他商务约定")


class ProposalQuestion(BaseModel):
    """交给一个业务角色处理的问题，可通过多个表单项收集答案。"""

    role: ProposalRole = Field(
        description="应回答的角色：sales_owner 为销售负责人，sales_supervisor 为销售主管；不填写姓名或 OpenID"
    )
    question: str = Field(
        min_length=1, pattern=r"\S",
        description="可直接展示的业务问题，围绕缺口、冲突或决策组织；一个问题可以补齐多项信息或推翻先前假设",
    )
    reason: str = Field(
        min_length=1, pattern=r"\S",
        description="为何需要该角色回答及答案影响什么；存在矛盾时说明冲突内容与实际来源，保留适用条件",
    )
    fields: list[FormField] = Field(
        min_length=1,
        description="为回答本问题设计的表单项，可用一个开放回答或多个关联字段；字段键用于关联答案，不要求对应报价数据字段",
    )


class ProposalInfoResponse(BaseModel):
    """逐轮补全的报价 JSON、依据说明与按角色组织的问题。"""

    proposal: ProposalData = Field(
        description=(
            "本轮完整报价 JSON 快照，字段与最终报价 Schema 对齐；每个键都必须返回。"
            "未知或冲突未决的值用 null，不用空字符串、零或待确认占位；"
            "客户对象保留全部字段，尚不能确定的配置、明细或交付计划用 null。"
            "收到答复后直接更新此对象及受影响的金额、日期等字段，不只返回修改片段。"
            "所有问题解决后必须填全，可直接交给 Delivery Agent 制作报价文件"
        ),
    )

    information: str = Field(
        min_length=1, pattern=r"\S",
        description=(
            "Markdown 格式的报价依据说明，保留原始材料、实际来源、适用条件和计算口径；"
            "区分已确认事实、候选方案、推导建议及未决事项，明确尚未解决的矛盾。"
            "具体报价字段写入 proposal；本字段解释其依据及未决问题，不代替报价 JSON，不把未批准条款写成已确认结果"
        ),
    )
    questions: list[ProposalQuestion] = Field(
        description=(
            "检索与矛盾分析后仍需人工补充或决策的业务问题，逐项指定角色和表单；"
            "按业务关联组织，不按缺失字段机械逐一提问，不输出具体人员身份。"
            "只列本轮有必要且可回答的问题；仅当 proposal 已完整且影响报价的矛盾与必要决策均已解决时为空列表"
        ),
    )

    @field_validator("questions")
    @classmethod
    def validate_questions(cls, questions: list[ProposalQuestion]) -> list[ProposalQuestion]:
        if questions:
            FormInteraction(fields=[field for question in questions for field in question.fields])
        return questions

    @model_validator(mode="after")
    def validate_complete_proposal(self) -> Self:
        if not self.questions:
            missing = _missing_proposal_fields(self.proposal.model_dump())
            if missing:
                raise ValueError(f"无待询问问题时 proposal 必须完整，仍缺少：{', '.join(missing)}")
        return self


def _missing_proposal_fields(value: object, path: str = "proposal") -> list[str]:
    if value is None:
        return [path]
    if isinstance(value, dict):
        return [missing for key, item in value.items()
                for missing in _missing_proposal_fields(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [missing for index, item in enumerate(value)
                for missing in _missing_proposal_fields(item, f"{path}[{index}]")]
    return []


class ProposalInfoAgentFactory(AgentFactory):
    @property
    def name(self) -> str:
        return "proposal_info_agent"

    def get_response_format(self) -> ToolStrategy[ProposalInfoResponse]:
        return ToolStrategy(ProposalInfoResponse)


proposal_info_agent_factory = ProposalInfoAgentFactory()

factory = proposal_info_agent_factory.factory

factory_with_trace = trace_wrapper(factory)
