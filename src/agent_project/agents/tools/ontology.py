from typing import Any

import httpx
from langchain.tools import tool
from langchain_core.tools import ToolException

from agent_project.infra.graphdb.ontology import execute_sparql


@tool
async def ontology_query(sparql: str) -> dict[str, Any] | list[dict[str, Any]]:
    """使用一条 SPARQL 查询读取领域本体中的结构或业务事实。

    支持 SELECT、ASK、CONSTRUCT 和 DESCRIBE。使用结构信息里的完整 IRI，
    或在查询中声明所用前缀。返回 SPARQL Results JSON 或 JSON-LD。
    """
    if not sparql.strip():
        raise ToolException("sparql 不能为空")
    try:
        return await execute_sparql(sparql)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 400:
            raise ToolException(f"GraphDB 拒绝了查询：{exc.response.text}") from exc
        raise


ontology_query.handle_tool_error = True
