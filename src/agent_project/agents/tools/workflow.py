"""Agent 启动工作流及按 ID 查询工作流。"""

from langchain.tools import tool
from langchain_core.tools import ToolException
from pydantic import BaseModel, Field, JsonValue

from agent_project.domains.workflow_engine import service
from agent_project.domains.workflow_engine.registry import WORKFLOWS, WorkflowName
from agent_project.core.context import get_user_id


class ListWorkflowsInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=100, description="每页工作流数")
    offset: int = Field(
        default=0, ge=0, description="从 0 开始，后续使用返回的 next_offset"
    )


@tool
async def run_workflow(
    workflow_name: WorkflowName,
    input: dict[str, JsonValue],
) -> dict[str, str]:
    """启动一个新的工作流，返回 thread_id，供 get_workflow_status 查询。

    当前可调用的工作流：
    - ask_user（非阻塞式人在回路）：需要询问用户时直接启动，无需二次确认。
      收集多个字段使用表单；选择方案默认使用允许自定义的单选，
      只有明确没有第三种可能时才使用同意/拒绝。
      用户决断后异步通知 main_agent 继续处理，调用方无需等待或轮询。
    - ontology_update（本体更新）：提交本体数据更新申请，依次经过 FDE、主管审核，
      审核通过后执行 SPARQL Update；
      当用户要求发起本体数据新增、修改或删除申请，且已准备好更新标题、
      业务说明和完整 SPARQL Update 时调用。
    - sales_proposal（销售报价）：用户要求生成报价且七项客户线索已准备好时启动。
      Agent 补全报价信息，必要时按角色发出表单，生成 PDF 后通知双方主 Agent 交付；
      不进行最终审批。销售负责人来自当前身份，主管来自 Nacos 配置。

    调用前阅读 workflow Skill：按工作流目录选择 workflow_name，
    按对应 reference 准备 input 对象。返回仅表示已安排，不代表业务完成；
    每次调用创建新实例，不要为查询进度重复启动。
    """
    spec = WORKFLOWS[workflow_name]
    try:
        spec.validate_agent_input(input)
    except ValueError as exc:
        raise ToolException(str(exc)) from exc
    inputs = await spec.convert_agent_input(input)
    thread_id = await service.run_workflow(workflow_name, inputs)
    return {
        "thread_id": thread_id,
        "workflow_name": workflow_name,
        "message": "线程已创建，后台任务已安排；请按 thread_id 查询后续进展，不要重复启动。",
    }


@tool
async def get_workflow_status(thread_id: str) -> str:
    """按启动工具返回的 thread_id，读取工作流的完整过程记录。

    参数用法和结果解读见 workflow Skill 及对应 reference。
    返回已保存的文本，不是实时运行状态；无记录不能视为已完成。
    """
    if not thread_id.strip():
        raise ToolException("thread_id 不能为空，请使用启动工具返回的 ID")
    content = await service.get_workflow_status(thread_id)
    return (
        content
        if content is not None
        else "暂无已保存的状态记录，不能据此判断工作流是否完成。"
    )


@tool(args_schema=ListWorkflowsInput)
async def list_workflows(limit: int = 20, offset: int = 0) -> service.WorkflowPage:
    """分页列出与当前用户关联的工作流，最近发起的在前。

    用法见 workflow Skill；取得 thread_id 后使用 get_workflow_status 查询详情。
    关联不表示已收到卡片或已经审核，next_offset 为 null 表示没有下一页。
    """
    return await service.list_workflows(get_user_id(), limit=limit, offset=offset)


run_workflow.handle_tool_error = True
run_workflow.handle_validation_error = lambda exc: str(exc)
get_workflow_status.handle_tool_error = True
get_workflow_status.handle_validation_error = lambda exc: str(exc)
list_workflows.handle_validation_error = lambda exc: str(exc)
