"""原始消息的追加和用户隔离查询，不提供更新、删除或 Agent 自动归档。"""

import json
import math
from typing import Any, NoReturn

from pymilvus import AnnSearchRequest, RRFRanker
from pymilvus.exceptions import MilvusException, ParamError

from agent_project.core.config.milvus_settings import milvus_settings
from agent_project.domains.memory.store.models import (
    MessageConflictError, MessagePage, MessageQueryError, MessageSearchPage,
    MessageSearchResult, RawMessage, RawMessageInput, _identifier,
)
from agent_project.domains.memory.store.query import (
    Cursor, binding, check_limit, decode_cursor, literal, normalize_filter, scoped_filter,
)
from agent_project.domains.memory.store.schema import COLLECTION_NAME, OUTPUT_FIELDS
from agent_project.domains.memory.store.store import MessageStore, get_store


def extract_text(message: dict[str, Any]) -> str:
    """提取正文和工具调用；保留原文，不把响应元数据或媒体 Base64 送入检索。"""
    content = message.get("content", "")
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                # 不提取 reasoning/thinking 等非正文块。
                if block.get("type") in ("text", "input_text", "output_text"):
                    text = block.get("text")
                    if isinstance(text, str):
                        parts.append(text)
                elif block.get("type") in ("tool_use", "tool_call"):
                    parts.append(json.dumps({
                        "name": block.get("name"),
                        "args": block.get("input", block.get("args")),
                    }, ensure_ascii=False, sort_keys=True))
                elif block.get("type") not in ("reasoning", "thinking"):
                    # 纯媒体消息也必须可归档；只取已有说明、文件名和类型标签。
                    for key in ("caption", "filename", "file_name", "transcript"):
                        value = block.get(key)
                        if isinstance(value, str):
                            parts.append(value)
                    kind = block.get("type", "media")
                    if isinstance(kind, str):
                        parts.append(f"[{kind}]")
    for call in message.get("tool_calls", []) or []:
        if isinstance(call, dict):
            parts.append(json.dumps({
                "name": call.get("name"), "args": call.get("args"),
            }, ensure_ascii=False, sort_keys=True))
    return "\n".join(part for part in parts if part.strip()) or "[无文本正文的消息]"


def _row(message: RawMessageInput, user_id: str) -> dict[str, Any]:
    row = message.model_dump(mode="json")
    row["user_id"] = user_id
    row["text"] = extract_text(row["message"])
    row["message"] = json.dumps(row["message"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return row


def _message(row: dict[str, Any], user_id: str) -> RawMessage:
    if row.get("user_id") != user_id:
        raise RuntimeError("Milvus 返回了不属于当前用户的消息")
    return RawMessage.model_validate({
        **{name: row[name] for name in OUTPUT_FIELDS},
        "message": json.loads(row["message"]),
    })


def _check_vectors(vectors: list[list[float]], count: int, dim: int) -> None:
    if len(vectors) != count or any(
        len(vector) != dim or not all(math.isfinite(value) for value in vector)
        for vector in vectors
    ):
        raise RuntimeError("Embedding 返回的数量、维度或数值无效")


def _query_error(exc: MilvusException) -> NoReturn:
    # 服务端的输入分类及明确的表达式错误才转成可修正的参数错误。
    # 连接、认证、集合/索引和配置故障保留原异常。
    message = exc.message.lower()
    if isinstance(exc, ParamError) or exc.is_input_error or any(
        marker in message for marker in (
            "failed to create query plan", "cannot parse expression", "failed to parse expression",
            "failed to create search plan", "invalid expression",
        )
    ):
        raise MessageQueryError(f"Milvus 查询参数无效：{exc.message}") from exc
    raise exc


async def add_messages(messages: list[RawMessageInput], *, user_id: str) -> list[str]:
    """批量追加 0～100 条消息，返回与输入对应的 ID；重复相同记录不写入。

    不覆盖冲突记录。幂等检查使用 Strong 读取和进程内写锁；多个写入进程
    必须由调用方按消息 ID 串行调度，Milvus 不提供原子 insert-if-absent。
    Embedding/存储异常传播；超长文本不截断，模型拒绝时本批不插入。
    """
    _identifier(user_id)
    if len(messages) > 100:
        raise ValueError("每批最多新增 100 条消息")
    rows: dict[str, dict[str, Any]] = {}
    for message in messages:
        row = _row(message, user_id)
        if message.id in rows and rows[message.id] != row:
            raise MessageConflictError(f"消息 ID {message.id} 在同批次对应不同内容")
        rows[message.id] = row
    if not rows:
        return []
    store = await get_store()
    async with store.write_lock:
        # id 是全局主键。此内部预检还需拒绝其他用户占用的 ID，绝不返回其内容。
        existing = await store.client.query(
            COLLECTION_NAME, filter=f"id in {json.dumps(list(rows), ensure_ascii=False)}",
            output_fields=OUTPUT_FIELDS, limit=len(rows), consistency_level="Strong",
        )
        for row in existing:
            incoming = rows[row["id"]]
            if row["user_id"] != user_id or _message(row, user_id).model_dump() != (
                _message(incoming, user_id).model_dump()
            ):
                raise MessageConflictError(f"消息 ID {row['id']} 已被不同记录使用")
        existing_ids = {row["id"] for row in existing}
        pending = [row for key, row in rows.items() if key not in existing_ids]
        if pending:
            vectors = await store.embedding.aembed_documents([row["text"] for row in pending])
            _check_vectors(vectors, len(pending), store.config.embedding_model.dimensions)
            result = await store.client.insert(
                COLLECTION_NAME,
                [{**row, "dense": vector} for row, vector in zip(pending, vectors, strict=True)],
            )
            if result["insert_count"] != len(pending):
                raise RuntimeError("Milvus 未确认本批全部消息写入；可使用相同 ID 重试")
    return [message.id for message in messages]


async def get_message(message_id: str, *, user_id: str) -> RawMessage | None:
    """按全局消息 ID 读取当前用户的完整记录；不存在或属于其他用户均返回 None。"""
    _identifier(message_id)
    expr = scoped_filter(user_id, f"id == {literal(message_id)}")
    store = await get_store()
    rows = await store.client.query(
        COLLECTION_NAME, filter=expr, output_fields=OUTPUT_FIELDS, limit=1,
        consistency_level="Strong",
    )
    return _message(rows[0], user_id) if rows else None


async def list_messages(
    *, user_id: str, filter_expr: str | None = None,
    limit: int = 50, cursor: str | None = None,
) -> MessagePage:
    """自由标量条件查询；按 created_at、id 升序，以键集游标翻页。

    limit 为 1～100。游标绑定用户和过滤条件，但不是数据库快照：翻页期间
    新增且位于游标之后的消息可见，补写的更早消息需要重新列举。
    """
    check_limit(limit)
    expr = normalize_filter(filter_expr)
    scoped = scoped_filter(user_id, expr)
    fingerprint = binding("list", milvus_settings.uri, milvus_settings.db_name, user_id, expr)
    position = decode_cursor(cursor, kind="list", expected=fingerprint)
    if position:
        scoped += (
            f" and (created_at > {position.created_at} or "
            f"(created_at == {position.created_at} and id > {literal(position.id)}))"
        )
    store = await get_store()
    try:
        rows = await store.client.query(
            COLLECTION_NAME, filter=scoped, output_fields=OUTPUT_FIELDS,
            order_by=["created_at:asc", "id:asc"], limit=limit + 1, consistency_level="Strong",
        )
    except MilvusException as exc:
        _query_error(exc)
    items = [_message(row, user_id) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        next_cursor = Cursor(kind="list", binding=fingerprint, created_at=last.created_at, id=last.id).encode()
    return MessagePage(items=items, next_cursor=next_cursor)


def _search_binding(store: MessageStore, user_id: str, query: str, expr: str) -> str:
    return binding(
        "search", milvus_settings.uri, milvus_settings.db_name, user_id, query, expr,
        store.config.message_search.model_dump(), store.config.embedding_model.model_dump(),
        store.index_config.model_dump(),
    )


async def search_messages(
    query: str, *, user_id: str, filter_expr: str | None = None,
    limit: int = 10, cursor: str | None = None,
) -> MessageSearchPage:
    """稠密 + BM25，以 RRF 融合；自由过滤条件在两路搜索中都强制限定用户。

    固定候选窗口由 rag_config.message_search 控制，默认最多翻阅前 1000 项。
    同分按 ID 排序，分页不扩张召回窗口。游标不是快照；并发写入或索引变化
    可能改变排名，要求静态数据时调用方需暂停写入。分数不是概率。
    """
    check_limit(limit)
    if not isinstance(query, str) or not query.strip():
        raise MessageQueryError("query 必须是非空字符串")
    expr = normalize_filter(filter_expr)
    scoped = scoped_filter(user_id, expr)
    store = await get_store()
    fingerprint = _search_binding(store, user_id, query, expr)
    position = decode_cursor(cursor, kind="search", expected=fingerprint)
    offset = position.offset if position else 0
    config = store.config.message_search
    if offset >= config.candidate_limit:
        raise MessageQueryError("cursor 超出本次搜索候选窗口")
    vector = await store.embedding.aembed_query(query)
    _check_vectors([vector], 1, store.config.embedding_model.dimensions)
    requests = [
        AnnSearchRequest(
            data=[vector], anns_field="dense", expr=scoped,
            param={"metric_type": store.index_config.metric_type}, limit=config.candidate_limit,
        ),
        AnnSearchRequest(
            data=[query], anns_field="sparse", expr=scoped,
            param={"metric_type": "BM25"}, limit=config.candidate_limit,
        ),
    ]
    try:
        results = await store.client.hybrid_search(
            COLLECTION_NAME, reqs=requests, ranker=RRFRanker(config.rrf_k),
            limit=config.candidate_limit, output_fields=["id", "user_id"],
            consistency_level="Strong",
        )
        hits = sorted(results[0], key=lambda hit: (-hit["distance"], hit["id"]))
        if any(hit["entity"]["user_id"] != user_id for hit in hits):
            raise RuntimeError("Milvus 搜索返回了不属于当前用户的消息")
        page = hits[offset:offset + limit]
        if not page:
            return MessageSearchPage(items=[])
        ids = [hit["id"] for hit in page]
        rows = await store.client.query(
            COLLECTION_NAME,
            filter=f"({scoped}) and id in {json.dumps(ids, ensure_ascii=False)}",
            output_fields=OUTPUT_FIELDS, limit=len(ids), consistency_level="Strong",
        )
    except MilvusException as exc:
        _query_error(exc)
    messages = {row["id"]: _message(row, user_id) for row in rows}
    if set(messages) != set(ids):
        raise RuntimeError("搜索命中消息在读取原文时缺失，请重新查询")
    items = [MessageSearchResult(message=messages[hit["id"]], score=hit["distance"]) for hit in page]
    next_cursor = None
    if offset + len(page) < len(hits):
        next_cursor = Cursor(kind="search", binding=fingerprint, offset=offset + len(page)).encode()
    return MessageSearchPage(items=items, next_cursor=next_cursor)
