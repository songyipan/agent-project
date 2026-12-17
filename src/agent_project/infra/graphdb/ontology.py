from typing import Any
from urllib.parse import quote

import httpx

from agent_project.core.config.graphdb_settings import graphdb_settings


async def execute_sparql(sparql: str) -> dict[str, Any] | list[dict[str, Any]]:
    """执行 SPARQL 查询，直接返回 JSON 结果。
    不支持增删改等更新语句。
    HTTP、网络和解析错误直接抛出。
    """
    username = graphdb_settings.username
    password = graphdb_settings.password

    auth = httpx.BasicAuth(username, password) if username and password else None
    repository = quote(graphdb_settings.repository, safe="")
    async with httpx.AsyncClient(
        base_url=graphdb_settings.url.rstrip("/") + "/",
        auth=auth,
        timeout=graphdb_settings.timeout,
    ) as client:
        response = await client.post(
            f"repositories/{repository}",
            data={"query": sparql},
            headers={"Accept": "application/sparql-results+json, application/ld+json"},
        )
        response.raise_for_status()
        return response.json()


async def execute_sparql_update(sparql: str) -> None:
    """执行 SPARQL 更新，成功无返回值，失败直接抛出异常。

    一致性检查依赖仓库启用 check-for-inconsistencies 并使用相应规则集。
    检查失败时由 GraphDB 回滚事务，本函数不修改仓库配置。
    """
    username = graphdb_settings.username
    password = graphdb_settings.password

    auth = httpx.BasicAuth(username, password) if username and password else None
    repository = quote(graphdb_settings.repository, safe="")
    async with httpx.AsyncClient(
        base_url=graphdb_settings.url.rstrip("/") + "/",
        auth=auth,
        timeout=graphdb_settings.timeout,
    ) as client:
        response = await client.post(
            f"repositories/{repository}/statements",
            data={"update": sparql},
        )
        response.raise_for_status()
