# 原始消息存储接口

四个接口均为异步函数，从 `agent_project.domains.memory.store` 导入。
这里只负责存储和查询；调用方负责从认证上下文提供 user_id，收集完整消息并分配稳定的 ID、时间及序号。

```python
from langchain.messages import HumanMessage
from agent_project.domains.memory.store import (
    RawMessageInput,
    add_messages,
    get_message,
    list_messages,
    search_messages,
)

# 在业务异步函数内调用；示例 ID/时间在重试时应保持不变。
message = HumanMessage(content="客户预算 30 万，计划采购训推一体机")
record = RawMessageInput(
    id="message-001",
    thread_id="thread-001",
    run_id="run-001",
    agent_name="main_agent",
    agent_scope="main",
    sequence=1,
    role="user",
    message_type="user",
    created_at=1795824000000,
    message=message.model_dump(mode="json"),
)

ids = await add_messages([record], user_id=authenticated_user_id)
stored = await get_message(ids[0], user_id=authenticated_user_id)

condition = 'thread_id == "thread-001" and role == "user"'
page = await list_messages(
    user_id=authenticated_user_id, filter_expr=condition, limit=20,
)
if page.next_cursor:
    next_page = await list_messages(
        user_id=authenticated_user_id, filter_expr=condition,
        limit=20, cursor=page.next_cursor,
    )

matches = await search_messages(
    "客户的预算和采购计划", user_id=authenticated_user_id,
    filter_expr='created_at >= 1795737600000', limit=10,
)
# matches.items[i].message 是完整记录，.score 是 RRF 融合分数。
# 搜索翻页时保留 query 和 filter_expr，并传入 matches.next_cursor。
```

`message` 保留完整 JSON 消息对象，`text` 是自动提取的检索文本；向量不向调用方返回。
List 按 `created_at, id` 升序，Search 按相关性降序。两个接口都返回 `items` 和 `next_cursor`。
`filter_expr` 使用 Milvus 标量表达式，可组合元数据条件及 `TEXT_MATCH(text, "关键词")`；
`message` 为 TEXT 序列化原文，不能像 JSON 字段一样用 `message["content"]` 过滤。
不传过滤条件表示当前用户范围内查询。limit 范围 1～100。

相同 ID、相同记录重复新增会跳过；不同内容或其他用户已使用该 ID 时抛 `MessageConflictError`。
幂等锁仅覆盖同进程，多个写入进程需要上游按 ID 串行化。
`MessageQueryError` 表示可以修正的过滤/分页参数错误；服务、配置和模型异常不吞掉。
超长检索文本不截断，若超过 Embedding 服务输入限制会失败；原始消息目前不自动拆分。

游标不是数据库快照，持续写入期间的搜索排名可能变化。Search 在固定候选窗口内分页，
默认最多返回排名前 1000 项；读取全部历史请用 List。

## 部署前提

使用已有 PyMilvus、OpenAIEmbeddings，不需要新增依赖。
服务连接取现有 `MILVUS_URI`、`MILVUS_DB_NAME`，集合由首次调用按需创建。
`message` 和 `text` 使用 Milvus 3.0 的 TEXT，服务端必须启用 Storage V3：

```yaml
# Milvus 服务端配置；不是 Nacos rag_config。
common:
  storage:
    useLoonFFI: true
```

本项目当前运行的 Milvus 未启用该选项。本轮代码没有改动正在挂载的 `docker/milvus/user.yaml`，
也没有重启业务服务。部署时需将片段合并到该文件，再按部署方式让配置生效。
该开关会影响整个 Milvus 实例的新写入及后台压缩输出；既有数据可以逐渐转换，
关闭开关不会立即还原旧格式，不能据此直接降级到不支持 Storage V3 的版本。
详见 [TEXT 字段](https://milvus.io/docs/text.md) 和 [Storage V3](https://milvus.io/docs/storage-v3.md)。

可选的 Nacos `rag_config` 配置，旧配置省略这些新增项时仍使用默认值：

```yaml
store:
  # 保留已有 feishu_doc 等配置；这里只展示新条目。
  memory_messages:
    index_type: HNSW
    metric_type: COSINE
message_search:
  candidate_limit: 1000  # 固定召回/分页窗口，1～16384
  rrf_k: 60
```

Embedding 复用 `rag_config.embedding_model`。配置在存储首次初始化时读取并缓存，
更换模型/维度需要显式迁移，不能将不同模型的向量混写到同一集合。
关闭应用前停止在途请求后，可调用 `agent_project.domains.memory.store.store.close_store()` 释放连接。

## 验证

```sh
.venv/bin/pytest -q tests/units/test_raw_message_store.py
MILVUS_INTEGRATION=1 .venv/bin/pytest -q tests/intergrations/test_raw_message_store.py
```

集成测试要求运行中的 Milvus 已启用 Storage V3，可用 `MILVUS_URI` 指向独立实例。
只创建随机临时数据库并在结束时清理，Nacos/Embedding 使用替身；不验证真实模型效果。
