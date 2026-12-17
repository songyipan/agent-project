"""原始消息存储的边界测试；Milvus 和 Embedding 使用 Mock。"""

import asyncio
import importlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pymilvus.exceptions import MilvusException

from agent_project.infra.nacos.nacos_schemas import RagConfig, RagStoreConfig
from agent_project.domains.memory.store import (
    MessageConflictError, MessageQueryError, RawMessageInput,
    add_messages, get_message, list_messages, search_messages,
)
from agent_project.domains.memory.store.query import normalize_filter, scoped_filter
from agent_project.domains.memory.store.service import extract_text
from agent_project.domains.memory.store.store import MessageStore

service = importlib.import_module("agent_project.domains.memory.store.service")


def message(id="m1", **changes):
    return RawMessageInput.model_validate({
        "id": id, "thread_id": "thread-1", "agent_name": "main_agent",
        "sequence": 1, "role": "user", "message_type": "user", "created_at": 1000,
        "message": {"type": "human", "content": "客户预算是 30 万", "additional_kwargs": {"type": "user"}},
        **changes,
    })


def row(id="m1", user_id="alice", **changes):
    item = message(id, **changes)
    return {
        **item.model_dump(), "user_id": user_id, "text": extract_text(item.message),
        "message": json.dumps(item.message, ensure_ascii=False),
    }


@pytest.fixture
def store(monkeypatch):
    config = RagConfig()
    config.embedding_model.dimensions = 2
    config.message_search.candidate_limit = 3
    client = SimpleNamespace(
        query=AsyncMock(return_value=[]), insert=AsyncMock(return_value={"insert_count": 1}),
        hybrid_search=AsyncMock(return_value=[[]]),
    )
    embedding = SimpleNamespace(
        aembed_documents=AsyncMock(return_value=[[1.0, 0.0]]),
        aembed_query=AsyncMock(return_value=[1.0, 0.0]),
    )
    result = MessageStore(client, embedding, config, RagStoreConfig())
    monkeypatch.setattr(service, "get_store", AsyncMock(return_value=result))
    return result


def test_append_retains_full_message_and_extracts_only_retrieval_content(store):
    original = message(message={
        "type": "ai", "content": [
            {"type": "text", "text": "客户预算"},
            {"type": "image", "base64": "secret-binary", "filename": "清单.png"},
            {"type": "reasoning", "text": "internal-thought"},
        ],
        "tool_calls": [{"id": "call-1", "name": "lookup", "args": {"product": "训推一体机"}}],
        "response_metadata": {"model_name": "model-secret", "usage": 12},
    }, role="assistant", message_type="event")
    assert asyncio.run(add_messages([original], user_id="alice")) == ["m1"]
    written = store.client.insert.call_args.args[1][0]
    assert json.loads(written["message"]) == original.message
    assert written["user_id"] == "alice"
    assert "客户预算" in written["text"] and "清单.png" in written["text"]
    assert "lookup" in written["text"] and "训推一体机" in written["text"]
    assert all(value not in written["text"] for value in ["secret-binary", "model-secret", "internal-thought"])
    assert written["dense"] == [1, 0] and "sparse" not in written


def test_duplicate_does_not_embed_or_insert(store):
    store.client.query.return_value = [row()]
    assert asyncio.run(add_messages([message(), message()], user_id="alice")) == ["m1", "m1"]
    store.embedding.aembed_documents.assert_not_called()
    store.client.insert.assert_not_called()


@pytest.mark.parametrize("existing", [row(message={"content": "different"}), row(user_id="bob")])
def test_conflict_preserves_existing_record(store, existing):
    store.client.query.return_value = [existing]
    with pytest.raises(MessageConflictError):
        asyncio.run(add_messages([message()], user_id="alice"))
    store.client.insert.assert_not_called()
    store.embedding.aembed_documents.assert_not_called()


def test_in_batch_conflict_and_empty_batch_do_not_connect(store):
    with pytest.raises(MessageConflictError):
        asyncio.run(add_messages([message(), message(message={"content": "other"})], user_id="alice"))
    assert asyncio.run(add_messages([], user_id="alice")) == []
    service.get_store.assert_not_called()


def test_concurrent_duplicate_is_serialized(store):
    store.client.query.side_effect = [[], [row()]]

    async def run():
        return await asyncio.gather(*(add_messages([message()], user_id="alice") for _ in range(2)))

    assert asyncio.run(run()) == [["m1"], ["m1"]]
    store.client.insert.assert_awaited_once()


@pytest.mark.parametrize("vectors", [[], [[1]], [[float("nan"), 0]]])
def test_invalid_embedding_cannot_write(store, vectors):
    store.embedding.aembed_documents.return_value = vectors
    with pytest.raises(RuntimeError, match="Embedding"):
        asyncio.run(add_messages([message()], user_id="alice"))
    store.client.insert.assert_not_called()


def test_embedding_failure_propagates_without_write(store):
    store.embedding.aembed_documents.side_effect = RuntimeError("embedding unavailable")
    with pytest.raises(RuntimeError, match="embedding unavailable"):
        asyncio.run(add_messages([message()], user_id="alice"))
    store.client.insert.assert_not_called()


def test_get_applies_user_and_id_and_preserves_payload(store):
    store.client.query.return_value = [row()]
    result = asyncio.run(get_message("m1", user_id="alice"))
    assert result.message == message().message
    assert store.client.query.call_args.kwargs["filter"] == 'user_id == "alice" and (id == "m1")'
    store.client.query.return_value = []
    assert asyncio.run(get_message("missing", user_id="alice")) is None


@pytest.mark.parametrize("expr", [
    ') or user_id == "bob" or (', 'role == "user") or true or (id == "x"',
    'id == "x" //', 'id == "x" /* comment */', 'id == {who}', 'id == "x"; true',
    'id == "unclosed', 'id in ["x")',
])
def test_filter_escape_rejected_before_connect(store, expr):
    with pytest.raises(MessageQueryError):
        asyncio.run(list_messages(user_id="alice", filter_expr=expr))
    service.get_store.assert_not_called()


def test_filter_supports_functions_or_quotes_and_json_literals():
    expr = '(role == "user" or role == "tool") and TEXT_MATCH(text, "价格")'
    assert normalize_filter(expr) == expr
    assert normalize_filter('id == "https://host/a?x={}"')
    assert normalize_filter('id == "\\\"quoted\\\""')
    assert scoped_filter('a" or true', expr).startswith('user_id == "a\\" or true" and (')


def test_list_keyset_pagination_and_binding(store):
    store.client.query.side_effect = [[row("m1"), row("m2"), row("m3")], [row("m3")]]

    async def run():
        first = await list_messages(user_id="alice", filter_expr='role == "user"', limit=2)
        assert [m.id for m in first.items] == ["m1", "m2"]
        assert first.next_cursor
        for change in ({"user_id": "bob"}, {"filter_expr": 'role == "tool"'}):
            with pytest.raises(MessageQueryError):
                await list_messages(**{"user_id": "alice", "filter_expr": 'role == "user"', **change}, cursor=first.next_cursor)
        second = await list_messages(user_id="alice", filter_expr='role == "user"', limit=2, cursor=first.next_cursor)
        assert [m.id for m in second.items] == ["m3"] and second.next_cursor is None

    asyncio.run(run())
    kwargs = store.client.query.call_args.kwargs
    assert 'created_at == 1000 and id > "m2"' in kwargs["filter"]
    assert kwargs["order_by"] == ["created_at:asc", "id:asc"]
    assert "offset" not in kwargs


def test_hybrid_paging_uses_fixed_candidates_and_same_filters(store):
    store.client.hybrid_search.return_value = [[
        {"id": "m2", "distance": 0.8, "entity": {"user_id": "alice"}},
        {"id": "m1", "distance": 0.8, "entity": {"user_id": "alice"}},
        {"id": "m3", "distance": 0.2, "entity": {"user_id": "alice"}},
    ]]
    store.client.query.side_effect = [[row("m2"), row("m1")], [row("m3")]]

    async def run():
        first = await search_messages("预算", user_id="alice", filter_expr='role == "user"', limit=2)
        assert [hit.message.id for hit in first.items] == ["m1", "m2"]
        assert first.items[0].score == 0.8 and first.next_cursor
        with pytest.raises(MessageQueryError):
            await search_messages("different", user_id="alice", filter_expr='role == "user"', cursor=first.next_cursor)
        second = await search_messages("预算", user_id="alice", filter_expr='role == "user"', limit=2, cursor=first.next_cursor)
        assert [hit.message.id for hit in second.items] == ["m3"] and second.next_cursor is None

    asyncio.run(run())
    for call in store.client.hybrid_search.call_args_list:
        dense, sparse = call.kwargs["reqs"]
        assert dense.expr == sparse.expr == 'user_id == "alice" and (role == "user")'
        assert dense.limit == sparse.limit == call.kwargs["limit"] == 3
        assert dense.anns_field == "dense" and sparse.anns_field == "sparse"
        assert call.kwargs["output_fields"] == ["id", "user_id"]


@pytest.mark.parametrize("error,expected", [
    (MilvusException(message="cannot parse expression"), MessageQueryError),
    (MilvusException(message="field does not exist", is_input_error=True), MessageQueryError),
    (MilvusException(message="service unavailable"), MilvusException),
])
def test_expression_errors_are_distinct_from_service_failures(store, error, expected):
    store.client.query.side_effect = error
    with pytest.raises(expected):
        asyncio.run(list_messages(user_id="alice", filter_expr="unknown == 1"))


@pytest.mark.parametrize("limit", [0, 101, True, 1.2])
def test_limit_validation(store, limit):
    with pytest.raises(MessageQueryError):
        asyncio.run(list_messages(user_id="alice", limit=limit))
    service.get_store.assert_not_called()


def test_foreign_result_is_never_returned(store):
    store.client.query.return_value = [row(user_id="bob")]
    with pytest.raises(RuntimeError, match="当前用户"):
        asyncio.run(get_message("m1", user_id="alice"))


def test_input_validation_and_backwards_compatible_config():
    with pytest.raises(ValidationError):
        message(sequence=-1)
    with pytest.raises(ValidationError):
        message(id="中" * 200)
    config = RagConfig.model_validate({"store": {"feishu_doc": {}}})
    assert config.message_search.candidate_limit == 1000
    assert "memory_messages" in RagConfig().store
