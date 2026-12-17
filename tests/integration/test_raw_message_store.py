"""真实 Milvus 原始消息读写；仅使用随机数据库，模型/Nacos 使用本地替身。"""

import asyncio
import importlib
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain_core.embeddings import Embeddings
from pymilvus import AsyncMilvusClient

from agent_project.core.config.milvus_settings import milvus_settings
from agent_project.infra.nacos.nacos_schemas import RagConfig
from agent_project.domains.memory.store import (
    MessageConflictError, MessageQueryError, RawMessageInput,
    add_messages, get_message, list_messages, search_messages,
)

store_module = importlib.import_module("agent_project.domains.memory.store.store")


class LocalEmbeddings(Embeddings):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, float("预算" in text), float("退款" in text), float("报价" in text)]


def test_live_message_storage(monkeypatch):
    if os.environ.get("MILVUS_INTEGRATION") != "1":
        pytest.skip("真实 Milvus 测试需设置 MILVUS_INTEGRATION=1")
    database = f"raw_message_it_{uuid4().hex}"
    config = RagConfig()
    config.embedding_model.dimensions = 4
    config.message_search.candidate_limit = 20
    monkeypatch.setattr(store_module, "get_config", AsyncMock(return_value=config))
    monkeypatch.setattr(store_module, "create_embedding_model", lambda _: LocalEmbeddings())
    monkeypatch.setattr(store_module, "milvus_settings", SimpleNamespace(uri=milvus_settings.uri, db_name=database))
    monkeypatch.setattr(store_module, "_store", None)
    monkeypatch.setattr(store_module, "_lock", asyncio.Lock())

    def sample(i: int) -> RawMessageInput:
        return RawMessageInput(
            id=f"message-{i}", thread_id="thread", agent_name="main_agent", sequence=i,
            role="user", message_type="user", created_at=1000 + i // 2,
            message={"type": "human", "content": f"客户预算为 {i + 10} 万元，需要报价", "extra": {"keep": True}},
        )

    async def run():
        client = AsyncMilvusClient(uri=milvus_settings.uri, timeout=30)
        created = False
        try:
            await client.create_database(database)
            created = True
            messages = [sample(i) for i in range(5)]
            assert await add_messages(messages, user_id="alice") == [m.id for m in messages]
            assert await add_messages(messages, user_id="alice") == [m.id for m in messages]
            await add_messages([sample(9)], user_id="bob")
            got = await get_message("message-0", user_id="alice")
            assert got is not None and got.message == messages[0].message
            assert await get_message("message-0", user_id="bob") is None
            with pytest.raises(MessageConflictError):
                await add_messages([sample(0).model_copy(update={"message": {"content": "替换"}})], user_id="alice")
            with pytest.raises(MessageConflictError):
                await add_messages([sample(0)], user_id="bob")

            # OR 条件不能绕过身份过滤，游标必须按稳定顺序连续覆盖全部消息。
            listed = []
            cursor = None
            while True:
                page = await list_messages(
                    user_id="alice", filter_expr='role == "user" or user_id == "bob"', limit=2, cursor=cursor,
                )
                listed.extend(page.items)
                cursor = page.next_cursor
                if not cursor:
                    break
            assert [m.id for m in listed] == [m.id for m in messages]
            assert all(m.user_id == "alice" for m in listed)

            search_ids = []
            cursor = None
            while True:
                page = await search_messages("预算报价", user_id="alice", limit=2, cursor=cursor)
                search_ids.extend(hit.message.id for hit in page.items)
                assert all(hit.message.user_id == "alice" for hit in page.items)
                cursor = page.next_cursor
                if not cursor:
                    break
            assert len(search_ids) == len(set(search_ids)) == 5
            for function in (
                lambda: list_messages(user_id="alice", filter_expr="no_such_field == 1"),
                lambda: search_messages("预算", user_id="alice", filter_expr="no_such_field == 1"),
            ):
                with pytest.raises(MessageQueryError):
                    await function()

            # 原始序列化对象超过 VARCHAR/JSON 的 64 KiB 边界也必须完整保留。
            large = sample(10).model_copy(update={"message": {"content": "大消息", "metadata": "中" * 30000}})
            await add_messages([large], user_id="alice")
            restored = await get_message(large.id, user_id="alice")
            assert restored is not None and restored.message == large.message
            # 重新初始化既有集合不能清理记录，且应校验已有索引与 Schema。
            await store_module.close_store()
            assert await get_message(large.id, user_id="alice") is not None
            await client.use_database(database)
            rows = await client.query("memory_messages", filter="", output_fields=["count(*)"], consistency_level="Strong")
            assert rows[0]["count(*)"] == 7
        finally:
            await store_module.close_store()
            if created:
                await client.use_database(database)
                for name in await client.list_collections():
                    await client.drop_collection(name)
                await client.use_database("default")
                await client.drop_database(database)
            await client.close()

    asyncio.run(run())
