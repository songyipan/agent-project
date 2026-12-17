"""只构造 Schema/索引，不连接服务。TEXT 要求 Milvus 3.0 Storage V3。"""

from pymilvus import AsyncMilvusClient, CollectionSchema, DataType, Function, FunctionType
from pymilvus.milvus_client.index import IndexParams

from agent_project.infra.nacos.nacos_schemas import RagStoreConfig

COLLECTION_NAME = "memory_messages"
OUTPUT_FIELDS = [
    "id", "user_id", "thread_id", "run_id", "agent_name", "agent_scope",
    "sequence", "role", "message_type", "created_at", "message", "text",
]


def create_schema(dim: int) -> CollectionSchema:
    schema = AsyncMilvusClient.create_schema(auto_id=False, enable_dynamic_field=False)
    for name in ("id", "user_id", "thread_id", "run_id", "agent_name", "agent_scope", "role", "message_type"):
        schema.add_field(
            name, DataType.VARCHAR, max_length=512,
            **({"is_primary": True} if name == "id" else {}),
            **({"nullable": True} if name == "run_id" else {}),
        )
    schema.add_field("sequence", DataType.INT64)
    schema.add_field("created_at", DataType.INT64)
    schema.add_field("message", DataType.TEXT)
    schema.add_field(
        "text", DataType.TEXT, enable_analyzer=True, enable_match=True,
        analyzer_params={"type": "chinese"},
    )
    schema.add_field("dense", DataType.FLOAT_VECTOR, dim=dim)
    schema.add_field("sparse", DataType.SPARSE_FLOAT_VECTOR)
    schema.add_function(Function(
        name="message_text_to_bm25", function_type=FunctionType.BM25,
        input_field_names=["text"], output_field_names=["sparse"],
    ))
    return schema


def create_indexes(config: RagStoreConfig) -> IndexParams:
    indexes = AsyncMilvusClient.prepare_index_params()
    indexes.add_index("dense", index_name="dense_index", index_type=config.index_type, metric_type=config.metric_type)
    indexes.add_index("sparse", index_name="sparse_index", index_type="SPARSE_INVERTED_INDEX", metric_type="BM25")
    indexes.add_index("user_id", index_name="user_index", index_type="INVERTED")
    return indexes
