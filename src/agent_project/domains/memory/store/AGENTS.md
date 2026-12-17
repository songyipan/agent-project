# 原始消息 Milvus 存储

## 职责与入口

- 包级导出四个异步业务函数：`add_messages`、`get_message`、`list_messages`、`search_messages`，以及输入/返回模型和 `MessageConflictError`、`MessageQueryError`。调用示例见 `README.md`。
- 集合名 `memory_messages`。本模块只实现追加和查询，不提供修改/删除、不挂载消息归档中间件、不注册 AI 工具。`user_id` 必须由可信调用方取得，不能直接采用模型输入作为身份。
- 输入 `RawMessageInput` 不含 user_id、text 或向量。id 要求全局唯一、重试稳定；created_at 为首次消息时间的 UTC 毫秒值，不在重试时重算。sequence 是所属会话/Agent 上下文内的顺序。LangChain 消息以 `model_dump(mode="json")` 传入 message。

## 数据与新增契约

- `message: TEXT` 保存完整 JSON 序列化对象，`text: TEXT` 提取检索正文；工具调用保存名称/参数，纯媒体提取已有说明/文件名及类型标签，缺少正文使用固定标记。不将响应元数据、推理块或媒体 Base64 加入检索文本，不解析附件或调用识图。
- 保留实体字段 id、user_id、thread_id、run_id（可空）、agent_name、agent_scope、sequence、role、message_type、created_at；所有标识字段上限 512 UTF-8 字节。动态字段关闭；dense 使用配置维度，BM25 Function 从中文分词的 text 生成 sparse，text 同时支持 TEXT_MATCH。
- `add_messages` 每批最多 100 条，空列表返回空列表，不连接服务。先检查同批冲突，再 Strong 查询已有 ID，完全相同则跳过，冲突抛 MessageConflictError，不覆盖；内部全局 ID 预检也拒绝其他用户已占用的 ID，但不向调用方返回其内容。返回与输入顺序对应的 ID，输入重复 ID 也在返回列表中保留。
- 新消息统一异步 Embedding 后调用 insert，不使用 upsert。Embedding 失败、数量/维度/非有限数值异常时不插入；写入服务失败可能已部分执行，可用原 ID 重试。当前不做超长文本切片或截断，模型输入超限会传播错误，不声称任意长度文本都能向量化。
- Milvus 的 insert 不提供主键唯一约束/原子 insert-if-absent。本实现用共享进程内锁保护检查与写入，仅保证同进程本模块写入的幂等；多个进程/服务必须在上游按 ID 串行调度，尚无分布式冲突互斥或事务保证。

## 查询与分页

- get_message 按 user_id 和 id 同时过滤，其他用户的记录与不存在均返回 None；公开查询不能传入不带身份的表达式。
- List/Search 参数共同为 user_id、filter_expr、limit、cursor，Search 额外接收 query；不固定会话、角色等业务过滤参数。所有查询返回前再次校验 user_id。业务表达式被放进完整括号后与固定身份条件 AND 组合。
- `query.py` 只检查引号/括号边界，拒绝字符串外部的注释、模板占位符和语句分隔符以防逃逸；Milvus 负责完整字段/函数/运算符语法验证。字符串内的 URL、括号等保留。Milvus 明确的表达式错误/输入错误转换成 MessageQueryError；连接、配置、认证等系统异常传播，不降级为空结果。
- List 按 created_at、id 升序，使用最后一条记录的键集游标，不使用不断增大的 offset。limit 为 1～100，默认 50。排序不承诺跨 Agent 的因果顺序；sequence 仍供调用方还原局部上下文。
- Search 默认 limit=10，稠密与 BM25 使用相同的用户过滤条件和固定 candidate_limit，RRF 融合；固定窗口内按分数降序、同分按 ID 排序后分页，仅回查当前页完整原文。结果项为 message、score；分数不是概率。默认最多翻阅前 1000 项，可配置至 16384，不是全量历史遍历。
- 游标使用版本化 Base64 JSON，绑定用户、过滤条件；Search 还绑定 query、Embedding/索引/搜索配置。limit 可在翻页时调整。游标不是凭据，不依赖进程缓存；身份始终单独过滤。游标也不是数据库快照：新增/索引变化可能改变搜索排名，List 会遗漏游标之前补写的历史消息。需要一致快照时由上游暂停写入，未实现 MVCC 游标。

## 初始化、配置和资源

- `store.get_store()` 首次调用读取 Nacos `rag_config` 并初始化数据库/集合/索引，随后缓存 AsyncMilvusClient 和 Embedding 对象。连接取 MilvusSettings，Embedding 复用现有工厂；导入无网络操作。
- 索引读取 `rag_config.store.memory_messages`，旧远程配置缺少此键时使用 RagStoreConfig 默认值。搜索读取 `rag_config.message_search.candidate_limit=1000`、`rrf_k=60`。已有 `feishu_doc` 初始化逻辑不变。
- TEXT 依赖 Milvus 3.0 Storage V3，需服务端 `common.storage.useLoonFFI: true`。具体启用片段及对既有数据的影响见 README；本轮未修改正在挂载的 Milvus 配置、未重启业务服务、未发布 Nacos 配置。
- 初始化复用通用 sync_schema 预检，不兼容差异抛 RuntimeError；校验已有索引类型/度量，补建缺失索引并加载集合，不自动删除重建。初始化失败/取消关闭本次客户端，已完成的资源创建不回滚。
- 已缓存配置不会自动刷新；不要跨事件循环复用客户端。停机时先停止在途调用，再调用内部 `store.close_store()` 关闭并清空缓存；尚未接入应用 lifespan。更换 Embedding 模型，即使维度不变，也需要显式重新建库/向量化，初始化不能识别同维度模型的语义差异。
- 设计决策：目标为可检索的完整原始消息；选定独立集合、TEXT 原文、独立检索文本和双向量，原因是保留原文并避免 JSON 元数据污染召回；实现状态为接口完成、归档中间件未接入。

## 验证

- 单元测试：`.venv/bin/pytest -q tests/units/test_raw_message_store.py`，覆盖归档保真、文本提取、重复/冲突/并发重复、Embedding 故障、用户过滤、表达式逃逸、游标绑定、稳定候选窗口和错误分类。
- 集成测试：`MILVUS_INTEGRATION=1 .venv/bin/pytest -q tests/intergrations/test_raw_message_store.py`。要求已运行且启用 Storage V3 的真实 Milvus；可用 MILVUS_URI 指向隔离实例。测试只使用随机 raw_message_it_* 数据库，结束后清理，Nacos/Embedding 为本地替身，不代表真实模型或 Agent 联调。
- 2026-11-28 已在独立 Milvus v3.0.2 + Storage V3 实例通过真实完整读写、重复/冲突、用户隔离、列表和搜索分页、非法过滤、超过 64 KiB 原文、已有集合重新初始化验证。业务实例实测仍未启用 Storage V3，会拒绝 TEXT Schema。
