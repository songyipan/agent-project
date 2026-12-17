"""按需初始化并缓存原始消息存储；不在导入时连接服务。"""

import asyncio
from dataclasses import dataclass, field

from langchain_core.embeddings import Embeddings
from pydantic import ValidationError
from pymilvus import AsyncMilvusClient

from agent_project.core.config.milvus_settings import milvus_settings
from agent_project.infra.nacos.nacos_config import get_config
from agent_project.infra.nacos.nacos_schemas import RagConfig, RagStoreConfig
from agent_project.infra.llm.embedding_model import create_embedding_model
from agent_project.domains.knowledge.feishu_doc.store.sync_schema import sync_schema
from agent_project.domains.memory.store.schema import COLLECTION_NAME, create_indexes, create_schema


@dataclass
class MessageStore:
    client: AsyncMilvusClient
    embedding: Embeddings
    config: RagConfig
    index_config: RagStoreConfig
    # Milvus 没有 insert-if-absent；此锁仅保证同进程通过本模块的写入串行。
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_store: MessageStore | None = None
_lock = asyncio.Lock()


async def initialize(client: AsyncMilvusClient, config: RagConfig) -> None:
    """只创建缺失资源；已有 Schema/索引不兼容时明确报错，不重建数据。"""
    if milvus_settings.db_name not in await client.list_databases():
        await client.create_database(db_name=milvus_settings.db_name)
    await client.use_database(milvus_settings.db_name)
    schema = create_schema(config.embedding_model.dimensions)
    index_config = config.store.get(COLLECTION_NAME, RagStoreConfig())
    if not await client.has_collection(COLLECTION_NAME):
        await client.create_collection(COLLECTION_NAME, schema=schema, consistency_level="Strong")
    else:
        try:
            await sync_schema(COLLECTION_NAME, schema, client=client)
        except ValueError as exc:
            raise RuntimeError("原始消息集合 Schema 不兼容，需要显式迁移") from exc

    expected = {
        "dense_index": (index_config.index_type, index_config.metric_type),
        "sparse_index": ("SPARSE_INVERTED_INDEX", "BM25"),
        "user_index": ("INVERTED", None),
    }
    names = await client.list_indexes(COLLECTION_NAME)
    for name in names:
        if name not in expected:
            continue
        actual = await client.describe_index(COLLECTION_NAME, name)
        index_type, metric = expected[name]
        if actual is None or actual.get("index_type") != index_type or (
            metric is not None and actual.get("metric_type") != metric
        ):
            raise RuntimeError(f"原始消息索引 {name} 与配置不一致，需要显式迁移")
    indexes = create_indexes(index_config)
    # create_index 对完全相同的已有索引幂等，也可恢复上次初始化中途失败。
    if any(name not in names for name in expected):
        await client.create_index(COLLECTION_NAME, indexes)
    await client.load_collection(COLLECTION_NAME)


async def get_store() -> MessageStore:
    global _store
    async with _lock:
        if _store is None:
            try:
                config = await get_config("rag_config", RagConfig)
            except ValidationError as exc:
                raise RuntimeError("rag_config 配置无效") from exc
            client = AsyncMilvusClient(uri=milvus_settings.uri, timeout=30)
            try:
                await initialize(client, config)
                embedding = create_embedding_model(config.embedding_model)
                _store = MessageStore(
                    client, embedding, config,
                    config.store.get(COLLECTION_NAME, RagStoreConfig()),
                )
            except BaseException:
                # 初始化失败或取消时关闭本次创建的客户端，异常原样传播。
                await client.close()
                raise
        return _store


async def close_store() -> None:
    """服务停机或隔离测试时调用；必须先停止在途请求。"""
    global _store
    async with _lock:
        if _store is not None:
            await _store.client.close()
            _store = None
