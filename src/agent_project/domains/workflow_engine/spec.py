"""各工作流向通用执行入口提供的统一契约。"""

from collections.abc import Awaitable, Callable

from langgraph_sdk.schema import Command
from pydantic import BaseModel, Field, JsonValue, field_validator

from agent_project.core.contracts.card import ApprovalInteraction, FormInteraction, SingleSelectInteraction
from agent_project.infra.feishu.event import FeishuEvent


class WorkflowCardConfig(BaseModel):
    """一次工作流中断对应的交互卡片配置，不负责发送。"""

    open_id: str = Field(min_length=1)
    """接收并处理卡片的用户 OpenID；回调仍须核验实际操作人。"""
    status: str = Field(min_length=1)
    """顶部状态栏文案，样式由通用卡片生成逻辑统一处理。"""
    content: str = Field(min_length=1)
    """Markdown 正文，包含业务说明和必要的审核材料。"""
    interaction: ApprovalInteraction | SingleSelectInteraction | FormInteraction
    """审批、单选或通用表单；线程及中断关联信息由执行层补充。"""

    @field_validator("interaction", mode="before")
    @classmethod
    def validate_form_interaction(cls, value: object) -> object:
        # 防止非法表单字典因联合类型回退，被解析成仅含 payload 的审批配置。
        if isinstance(value, dict) and ("fields" in value or "submit_label" in value):
            return FormInteraction.model_validate(value)
        return value


class WorkflowSpec(BaseModel):
    """服务内部的工作流定义，包含可调用函数，不作为 JSON 数据传输。"""

    validate_agent_input: Callable[[dict[str, JsonValue]], None]
    """校验 Agent 工具的业务输入，不接受由内部补齐的字段。

    同步、无 I/O、不修改输入；通过返回 None，失败抛 ValueError。
    仅负责校验，不读取用户身份、配置或组装完整工作流输入。
    """
    convert_agent_input: Callable[[dict[str, JsonValue]], Awaitable[dict[str, JsonValue]]]
    """异步将已校验的 Agent 输入转换为可运行图的完整输入。

    由具体工作流读取认证身份、配置等内部数据，返回新字典，不修改原输入。
    调用前须通过 validate_agent_input；身份、配置及服务错误向上传播，
    不作为模型参数错误。此函数不启动工作流。
    """
    validate_input: Callable[[dict[str, JsonValue]], None]
    """校验完整工作流输入：通过返回 None，失败抛 ValueError；不修改输入或执行 I/O。"""
    get_title_and_description: Callable[[dict[str, JsonValue]], tuple[str, str]]
    """根据已校验的完整输入返回 (标题, 描述)，均为非空字符串。

    同步、无 I/O、不修改输入；具体工作流决定如何提取或生成文案，
    不要求输入包含 title 或 description 字段。
    """
    get_related_open_ids: Callable[[dict[str, JsonValue]], list[str]]
    """从已校验的完整输入返回关联用户 OpenID 列表。

    同步、无 I/O、不修改输入；返回去重的非空字符串，不负责写入记录。
    这些用户在启动时即关联工作流，不表示已经收到卡片或完成审核。
    """
    build_card: Callable[[dict[str, JsonValue]], WorkflowCardConfig]
    """将 interrupt 的业务 value 转为卡片配置；同步、无 I/O、不修改输入，非法内容抛 ValueError。"""
    build_command: Callable[[FeishuEvent], Command]
    """将卡片事件转为 SDK 恢复命令；同步、无 I/O、不修改事件，非法内容抛 ValueError。

    调用方负责核验操作人及待处理中断，本函数不执行恢复。
    通用表单从 action.form_value 读取字段值；业务输入错误抛 ValueError，
    卡片回调将其显示在表单内并允许重提。配置和服务错误不要转换成 ValueError。
    """
