"""Agent 运行状态与输出快照契约，不依赖具体消息渠道或运行时实现。"""

from dataclasses import dataclass, field
from enum import StrEnum, unique

from pydantic import JsonValue


@unique
class AgentStatus(StrEnum):
    """Agent 当前执行状态。"""

    # 初始状态，覆盖连接、创建线程及排队等待；工具结束或报错且无其他在途工具时也回到此状态。
    PROCESSING = "处理中"
    # 收到父、子 Agent 的 model 节点开始事件时进入，等待正文或后续状态事件。
    THINKING = "思考中"
    # 收到模型流片段或结束消息中的非空正文，或 model 更新中的 structured_response.answer 时进入。
    REPLYING = "回复中"
    # tools 节点开始调用工具，或某工具结束/报错后仍有其他在途工具；payload.tool_name 为工具名。
    CALLING_TOOL = "调用工具"
    # 流结束后查询本次 Run，确认其状态为 success；单次模型或子 Agent 结束不代表整体完成。
    COMPLETED = "已完成"
    # 收到流错误、HTTP 请求/连接异常，或流结束后缺少 run_id、查询到的 Run 状态不是 success。
    # payload.reason 提供原因；配置/参数错误和取消直接传播，不转换为此状态。
    FAILED = "失败"


@dataclass
class AgentOutput:
    """当前执行状态与单次模型生成的展示快照，不依赖具体消息渠道。

    content 仅累计当前事件所属模型调用的 Markdown，不跨调用拼接。
    子 Agent 正文超过 200 字符时仅展示前 200 字符加省略号，主 Agent 不截断。
    工具执行和思考期间保留上一段正文，新生成开始输出正文时替换。
    payload 是当前状态的附加信息：调用工具使用 tool_name，失败使用 reason。
    """

    status: AgentStatus
    content: str = ""
    payload: dict[str, JsonValue] = field(default_factory=dict)
