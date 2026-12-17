"""可复用的原始消息查询工具，身份由认证上下文取得。"""

from typing import Annotated

from langchain.tools import tool
from langchain_core.tools import ToolException
from pydantic import Field

from agent_project.domains.memory import store as raw_message
from agent_project.domains.memory.store.models import Identifier
from agent_project.core.context import get_user_id


@tool
async def get_raw_message(message_id: Identifier) -> str:
    """按已知真实 ID 读取当前用户的完整原始消息；不存在或无权访问返回 null。

    适合核实 Wiki 的来源引用。返回含 id、thread_id、agent_name、agent_scope、
    sequence、created_at、role、message_type、message 和检索 text 的 JSON。
    """
    result = await raw_message.get_message(message_id, user_id=get_user_id())
    return result.model_dump_json() if result is not None else "null"


@tool
async def list_raw_messages(
    filter_expr: str | None = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> str:
    """按自由 Milvus 条件列举当前用户的原始消息，按 created_at、id 升序分页。

    filter_expr 不是 SQL，可组合 thread_id、run_id、agent_name、agent_scope、
    sequence、role、message_type、created_at 等字段；例如
    'thread_id == "已知会话ID" and sequence >= 10'。
    用户条件由程序强制附加，不要自行指定 user_id。返回 items 和 next_cursor；
    翻页沿用同一条件。空页不证明其他条件下没有历史，游标不是快照。
    """
    try:
        result = await raw_message.list_messages(
            user_id=get_user_id(), filter_expr=filter_expr, limit=limit, cursor=cursor,
        )
    except raw_message.MessageQueryError as exc:
        raise ToolException(str(exc)) from exc
    return result.model_dump_json()


@tool
async def search_raw_messages(
    query: str,
    filter_expr: str | None = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 10,
    cursor: str | None = None,
) -> str:
    """以自然语言混合检索当前用户的原始消息，可附加自由 Milvus 条件。

    除 query 外参数与 list_raw_messages 相同。返回 items（message 与 score）
    和 next_cursor，按相关性排序；score 不是事实可信度。
    搜索只在配置候选窗口内分页，默认最多 1000 项；完整遍历用 list_raw_messages。
    翻页沿用 query 和条件，检索无结果不等于事实不存在。
    """
    try:
        result = await raw_message.search_messages(
            query, user_id=get_user_id(), filter_expr=filter_expr, limit=limit, cursor=cursor,
        )
    except raw_message.MessageQueryError as exc:
        raise ToolException(str(exc)) from exc
    return result.model_dump_json()


for _tool in (get_raw_message, list_raw_messages, search_raw_messages):
    _tool.handle_tool_error = True
    _tool.handle_validation_error = lambda exc: str(exc)
