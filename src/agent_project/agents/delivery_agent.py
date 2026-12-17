"""产物生成与部署 Agent，具体行为由 Nacos 提示词、Skill 和工具配置决定。"""

from typing import Literal

from langchain.agents.structured_output import ToolStrategy
from pydantic import BaseModel, Field

from agent_project.agents.base.agent_factory import AgentFactory
from agent_project.infra.observability.trace_wrapper import trace_wrapper


class Artifact(BaseModel):
    """本次实际生成或修改的一个交付产物。"""

    name: str = Field(description="便于用户识别的产物名称")
    sandbox_path: str = Field(
        description="沙箱内实际生成的文件或交付目录的绝对路径，不填写计划中的路径"
    )
    url: str | None = Field(
        description="部署工具返回的实际访问链接；未部署或部署未成功时为 null，不编造"
    )
    version: str | None = Field(
        description="本次产物的实际版本；没有版本管理时为 null"
    )


class DeliveryResponse(BaseModel):
    """产物生成与部署任务的结构化结果。"""

    status: Literal["completed", "partial", "blocked"] = Field(
        description=(
            "completed：本次请求全部完成，仅要求本地生成时不要求部署；"
            "partial：已有可交付结果但仍有未完成事项，例如文件已生成但要求的部署失败；"
            "blocked：缺少关键材料或必要能力，当前无法交付结果。"
            "按实际执行结果判断，不用业务状态掩盖应传播的服务异常"
        )
    )
    answer: str = Field(
        description=(
            "给用户或主 Agent 的 Markdown 答复，说明结果、版本和必要限制；"
            "需要交付链接时使用工具实际返回的 URL。信息不足时说明具体缺口对交付的影响"
        )
    )
    artifacts: list[Artifact] = Field(
        description=(
            "本次实际生成或修改的交付产物；没有则为空列表。"
            "不列计划中的文件、旧版产物、临时文件或依赖目录"
        )
    )
    gaps: list[str] = Field(
        description="缺失信息、未完成步骤、未完成检查或尚未解决的问题；没有则为空列表"
    )


class DeliveryAgentFactory(AgentFactory):
    @property
    def name(self) -> str:
        return "delivery_agent"

    def get_response_format(self) -> ToolStrategy[DeliveryResponse]:
        return ToolStrategy(DeliveryResponse)


delivery_agent_factory = DeliveryAgentFactory()

factory = delivery_agent_factory.factory

factory_with_trace = trace_wrapper(factory)
