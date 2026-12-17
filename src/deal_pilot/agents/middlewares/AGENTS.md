# Agent 中间件

## 职责与入口

- `memory/` 提供 `MemoryMiddleware`、记忆读取工具及使用提示词；已实现模型请求中的系统提示词追加，以及用户输入、AI 回复和工具结果的 `created_at` 补充，`aafter_agent` 已接入增量归档和后台记忆提取，已实现 `before_agent` 每轮读取沙箱记忆索引、模型请求末尾追加 `memory` JSON 消息，已实现达到 Token 阈值后等待本次提取再裁剪此前轮次，已作为业务中间件挂载到 `main_agent`，位于 `structured_message` 之前；其他 Agent 未挂载。`save_memory.py` 提供 `archive_messages` 分批归档 `RawMessageInput`，以及 `extract_memory` 直接通过 Server 按用户排队调用 Memory Agent，由 Agent 内部中间件重置每轮消息；`save_memory` 等待归档后启动后台提取并返回 Task，轮末钩子仅在裁剪时等待返回任务，不设置后台任务集合或完成回调及日志。具体边界见该目录指令。
- `turn_summary.py` 提供 `@after_agent` 业务中间件，由 `MainAgentFactory.get_business_middlewares()` 提供，生成状态字段 `turn_summary`。
- `retrieve_context.py` 提供 `@before_agent` 业务中间件，由 `RetrieveAgentFactory.get_business_middlewares()` 提供，在模型执行前检索并追加参考材料。
- `ontology_context.py` 提供 `OntologyContextMiddleware`。检索工厂在 `retrieve_context` 之后挂载，主 Agent 工厂与 `turn_summary` 一起作为业务中间件挂载。
- 检索中间件使用 LangChain `AgentState`，不依赖 Deep Agents 的文件、待办或其他扩展状态；主 Agent 的轮次中间件仍使用其独立状态契约。本体中间件在此基础上增加私有状态字段 `ontology_schema`。

## 通用消息格式

- `get_common_middlewares()` 是通用列表的唯一来源，当前返回异步 `@wrap_model_call` 中间件 `structured_message`。Agent 工厂把它放在业务中间件之后。新增业务对话 Agent 必须复用，不能只挂在主 Agent 上。
- 每次模型请求遍历所有 HumanMessage，从 `additional_kwargs["type"]` 读取类型。键不存在时默认为 `user`，不做额外校验，也不从正文解析来源。程序注入的材料和委派任务标记为 `event`。
- 字符串正文转换为只含 `type`、`timestamp`、`content` 的 JSON。timestamp 在本次模型调用时生成，为带 `+08:00` 的当前北京时间，同一次请求共用。历史消息重新封装时也使用当前时间，不是持久保存的原始发送时间。
- 内容块列表前面追加一个文本块，其 JSON 的 content 说明正文在后续块里。原有文字、图片等块及顺序保留，不把媒体数据整体编成 JSON 字符串。
- 保留原系统提示词，并追加格式说明。只修改本次请求副本，不写回状态。检索仍读取原始正文，`turn_summary` 保留原始消息。
- `tests/units/test_structured_message.py` 用本地假模型验证多轮、系统提示词、多模态、默认和自定义类型，以及 general-purpose。未做真实 Server 或模型联调。

## 本体上下文

- 每轮在 `abefore_agent` 从 GraphDB 查询显式声明的命名类和属性，读取所在图、具名父类或父属性、domain、range、标签与说明，生成带完整 IRI 的 JSON。结构快照放在中间件私有状态字段，每轮覆盖，读取失败向上传播。非字典结果抛出 `ValueError`。
- `awrap_model_call` 保留系统消息原内容，追加使用说明，并在本轮最后一条普通用户问题后插入名为 `ontology_schema`、额外类型为 `event` 的 HumanMessage。名为 `retrieval_results` 的检索材料不作为插入锚点。后续通用中间件会包装这条消息。注入只影响当次模型请求，同轮工具调用、工具结果和持久化消息保持原有顺序。
- 挂载中间件时，LangChain 通过其 `tools` 属性自动注册 `ontology_query`。检索 Agent 和主 Agent 的远程 AgentSpec 无需再列出该工具；工具仍在内置注册表中，供其他 Agent 按名称选用。
- `tests/units/test_ontology_context.py` 使用本地 Agent 图、假模型及替代的 GraphDB 查询，验证仅挂载中间件即可绑定并调用工具，同时覆盖连续轮次及消息历史。未连接真实 GraphDB。

## 轮次摘要契约

- 从 `state['messages']` 筛选，返回 `{'turn_summary': [{'role': msg.type, 'content': msg.content}, ...]}`；字段定义见 `agents/main_agent_state.py`。
- 当前每次根据所收到的全部 messages 重新生成列表，不是把新消息追加到旧 summary，也不是 LLM 摘要。
- HumanMessage 可见；字符串内容的 AIMessage 可见；列表内容的 AIMessage 在没有 `type=tool_use` 块时可见。
- ToolMessage 只有内容字符串以 `Returning structured response:` 开头时保留。不能把当前过滤描述为覆盖所有工具调用表示形式。
- 保留原始 content 的字符串或块列表，不擅自转换为纯文本或丢失结构；role 当前是消息类型名，不是重新映射的 HTTP 角色名。

## 检索消息契约

- 读取 `state['messages']` 的最后一条消息，不向前寻找历史 query。消息列表为空、最后一条不是 `HumanMessage`、名称为 `retrieval_results`，或 `.text.strip()` 为空时抛 `ValueError`；有效 query 使用原始 `.text` 调用异步 `search()`。
- query 校验通过后，调用 `get_config("rag_config", RagConfig)`，将 `rag_config.retriever` 作为 `config` 显式传给 `search(query_msg.text, config=...)`；配置内容读取复用 Nacos 缓存，不保证每次命中远程最新值。不传 `filter` 或 `threshold`，沿用检索器的 `filter=None`、`threshold=0`，没有在此按用户或知识空间过滤。
- 将每项结果转为 `{'doc': result.doc.model_dump(mode='json'), 'score': result.score}`，以 `ensure_ascii=False, indent=2` 序列化为保留中文、两空格缩进的 JSON 数组。返回的 messages 更新只包含一条新增 `HumanMessage`，名称固定为 `retrieval_results`，内容以“以下是本次 query 的检索结果，仅作为参考材料：”开头；依赖 Agent 消息 reducer 合并，不替换原 query 或完整历史。
- 空结果仍注入 `[]`，继续由模型处理；配置获取或校验、检索、文档序列化等异常原样传播，不伪装成空结果。中间件不调用生成模型、不自动补取结构引用，也不清理历史检索消息；最后一条已是注入消息时再次执行会被拒绝，没有自动去重或恢复机制。
- query 与参考材料仍使用 HumanMessage。参考材料在 `additional_kwargs` 中标记 `type=event`。名称供程序定位；模型通过通用包装中的类型、正文前缀及系统提示词区分。课件中的回答要求属于提示词约束，中间件本身不验证最终回答。
- 第 35 节课件增加依据图片结果的 `payload.bucket_name`、`payload.bucket_filename` 调用 `get_bucket_file_url` 并以 Markdown 展示图片的提示词示例；中间件仅序列化结果，不生成图片链接，也不执行图片展示工具。

## 修改与验证

- 新中间件明确触发阶段、读取字段和返回更新，在 Agent 工厂中注册；增加状态字段同步对应 state schema。
- 修改筛选时用 Human、AI 字符串、AI 内容块、工具调用和 ToolMessage 样例验证，并检查重复执行不会意外叠加旧结果。
- 修改检索中间件时检查空消息、非用户消息、空白文本、注入消息再次输入，以及正常命中、空结果、配置传递、配置/检索异常传播和连续轮次的消息合并；本地样例同时替代 `get_config` 与 `search`，检查消息结构和传参，不应为本地验证调用真实 Nacos 或检索服务。
- 本体中间件的轮次刷新、模型输入注入和工具错误区分见 `tests/units/test_ontology_context.py`。消息样例验证不等于完整 Agent 运行验证；若影响最终输出或评测，继续检查实际 Agent 和消费者。未连接真实 GraphDB。
