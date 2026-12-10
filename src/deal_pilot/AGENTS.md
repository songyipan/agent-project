# deal_pilot 包

## 职责与边界

这里实现 Agent 服务、认证、工具、配置、沙箱和评测。`__init__.py` 当前只有示例 `hello()`，不是服务启动入口，也不承担统一初始化。

## 主要调用关系

- 业务对话 Agent 的创建入口统一接入 `middlewares.get_common_middlewares()`。主、检索工厂由 `get_middlewares()` 合并业务与通用列表；编译子 Agent 沿用自己的工厂，general-purpose 显式配置通用列表。结构化消息只转换模型请求副本，字符串与多模态均保留原始状态，程序生成的输入标记为 event。
- `langgraph.json` → `agents/main.py:factory_with_trace` → `utils/trace_wrapper.py` → `AgentFactory.factory()`。
- 独立入口 `agents/retrieve_agent.py:factory_with_trace` 使用检索工厂覆盖的 `factory()`，通过 LangChain `create_agent` 组装，不加载 Skill、子 Agent 或沙箱后端，挂载 `middlewares/retrieve_context.py` 与 `middlewares/ontology_context.py`。检索中间件执行前读取 Nacos `rag_config.retriever` 并显式传给 `rag/retriever/feishu_doc/feishu_doc_retriever.py:search`，将检索结果追加到 messages 后交给模型；本体中间件每轮读取 GraphDB 显式结构并只注入当次模型请求，同时自动提供 `ontology_query`。结构化回答仍通过 `ToolStrategy(RetrieveResponse)` 返回。当前子 Agent 注册表仅包含 `retrieve_agent`，是否启用由主 Agent 的远程 AgentSpec 决定。主 Agent 工厂同样挂载本体中间件。
- 主 Agent 工厂读取 `config/nacos` 的 AgentSpec，组装模型、内置工具、MCP、子 Agent 和 Skill，交给 Deep Agents 创建运行图；检索工厂仅复用模型和工具加载，读取 AgentSpec 时跳过 Skill 同步。
- 工具和后端从 `utils/shared.py` 获取认证用户与会话；`backends/sandbox_backend.py` 通过 `utils/sandbox.py` 连接或创建执行环境。
- `tools/workflow.py` 将启动、列表和按 ID 查询接到 `graphs/workflow/service.py`。启动先调用 `validate_agent_input`，再调用 `convert_agent_input`；本体更新从认证上下文和 Nacos `workflow_config` 补齐审核人及免审配置，空审核人 OpenID 回退为发起人。列表按当前用户和创建时间倒序分页。按 `thread_id` 查询状态原文不做用户隔离。三个工具已注册，远程 AgentSpec 是否启用需另行配置。
- `utils/run_agent.py` 通过 SDK 将可信业务入口的 user_id 签为短期 JWT，在确定性用户/Agent 线程中排队运行，统一父、子 Agent 的状态与回复，返回单次模型生成累计的 Markdown 快照（不跨生成拼接，子 Agent 超过 200 字符时仅展示前 200 字符加省略号，主 Agent 不截断）；`security/agent_token.py` 与 `security/auth.py` 验签取得身份，仅保留 owner/namespace 资源隔离，不再判断操作权限，连接/令牌配置由 `config/agent_settings.py` 管理。同模块的 `send_agent_message` 复用运行快照并发送飞书流式卡片，支持字符串或内容块，默认 `event`。飞书 reply 只调用它并显式传 `user`，以可信事件的发送者 open_id 作为 user_id。
- `app` 接收 Langfuse Webhook；实验入口调用 `benchmarks`，按数据集名称选择 `EvalConfig`。当前 `retrieve` 任务显式调用 `retrieve_agent`，读取 `structured_response`，由 `benchmarks/evaluators` 对来源和回答评分。
- `app/main.py:lifespan` → `event/listener.py:start_feishu_events` → `feishu/event` 单例监听器；注册 `im.message.receive_v1` 和 `card.action.trigger` 后启动监听，事件交给 `event/message/message_handler.py` 解析，再由 `event/message/reply.py` 委托 `utils/run_agent.py:send_agent_message`，通过 `Card.create`、`patch_element` 和 `finish` 向发送者单聊展示 main_agent 的状态与流式正文；读取 Agent 输出与卡片刷新分开，约 200 毫秒合并更新一次，结束前提交最终快照。退出时在线程中调用 `cancel_feishu_events` 关闭监听，不等待已有业务回调完成。
- `graphs` 保存手工构建的普通 LangGraph 图；清理图调用 `utils/cleanup_expired_traces.py`，`feishu_doc_index` 通过追踪包装工厂注册为独立服务入口，分批调用单文档索引子图。
- `graphs/ask_user` 是单节点询问工作流，由 `run_workflow` 直接启动，无需二次确认；身份来自认证用户，支持多字段表单、强制允许自定义的单选或同意/拒绝。表单结果按字段名保存，并携带字段定义通知主 Agent。用户决断恢复后记录答案，并安排后台 `send_agent_message` 通知当前用户的 `main_agent`。通知不阻塞图，不保证送达或重启补发；子 Agent 的结果也交给主 Agent 统筹。已注册 Server 入口及 WorkflowSpec，未做真实联调。
- `graphs/ontology_update` 通过追踪包装工厂注册为独立服务入口，先通过 `UserAPI.get_user` 按三个 OpenID 读取发起人、FDE 和主管资料并保存到状态及审核中断载荷，再依次执行 FDE 和主管审核；默认不跳过，启用本人免审时仅跳过与发起人相同的审核步骤，完成后调用 `utils/ontology.py:execute_sparql_update`。审核及更新逻辑不依赖模型。审核结果通过本进程后台任务调用 `send_agent_message` 和 `main_agent` 通知，审核节点不等待发送完成，通知异常记日志且不阻止后续流程：FDE 结果发给申请人，主管结果发给 FDE 和申请人，同一次结果按 OpenID 去重。不负责审核身份核验。审核节点通过 `workflow/service.py:record_workflow_status` 记录中断阶段及通过/拒绝结果、审核人姓名和 OpenID，正常审核恢复不重复追加等待状态。

## 模块分工

- `agents` 负责组装，`tools` 负责模型可调用动作，`middlewares` 负责执行阶段状态处理。
- `graphs` 负责普通图的状态、节点和边连接；通过 LangChain 或 Deep Agents 创建的 Agent 图归属 `agents`，不要按是否有定时调度来区分两个目录。
- `config` 负责配置模型及获取，`security` 负责身份和授权；工具参数不能成为认证依据。
- `backends` 负责 Deep Agents 协议适配，公共沙箱连接逻辑放 `utils/sandbox.py`。
- `benchmarks` 负责数据集读取和实验编排；`evaluators` 保存任务配置、Agent 调用、来源指标公式及 LLM 回答评分模型与 Prompt 默认模板，HTTP 处理放 `app`。逐项阈值判定与报告由 `tests/benchmarks/test_benchmark.py` 完成，Langfuse 实验入口本身不判定回归是否达标。
- `feishu/api` 通过官方 lark-oapi SDK、以应用身份按 OpenID 查询用户信息、读取知识库、Docx、下载文档图片和消息资源、发送用户/群文本及撤回消息，并通过 CardAPI/Card 创建、投递和更新卡片；完整同步 SDK 调用通过 asyncio.to_thread 隔离，直接复用 `config/feishu_settings.py`；WikiAPI 和 DocxAPI 已由索引图调用，Card 已由消息业务回调调用，API 本身不承担解析、索引或检索，尚未注册为 Agent 工具。
- `feishu/event` 负责 SDK 长连接子进程、IPC 和回调提交；`event` 负责业务回调注册及处理，不把业务逻辑放入底层监听器。消息业务拆分在 `event/message`，支持 text/file/image/audio/media/post。附件先保存到发送者私有卷 `/root/uploads/`，再将正文和原始文件名/沙箱路径映射组成内容块交给 main_agent 并更新卡片；可信事件的 open_id 直接作为认证用户 ID，不建立额外映射表。`event/card` 验证卡片交互；返回错误字符串时更新表单内提示并刷新提交序号，返回 None 时替换表单为结果文字，工作流卡片再把完整事件交给 `resume_workflow`。更新前核验工作流、中断和操作人，普通卡片不恢复，不再回显 JSON。底层 worker 转交原始事件后返回 None，不返回 toast。reply 仍发送无交互区卡片，表单只在显式调用 `append_interaction` 时追加。未接入索引。本地 Mock 验证，未做真实服务联调。
- `rag/structure/feishu_doc` 独立提供 `DocxBlock` 列表的原始关系校验和按标题层级构树；异步 `build_tree` 在完整树构建后按文档顺序串行调用图片处理占位函数，等待完成再返回；另有 Data URL、MinIO 私有图片上传及上下文提取辅助函数，尚未编排调用或接入模型识图。content 初始提取纯文本或图片 token，payload 保存代码语言或表格行列数、合并信息；BlockNode 的 to_dict/from_dict 供索引图传递无循环引用的树形状态，本目录不承担切片、索引或检索。
- `rag/loader/feishu_doc` 将已有标准树提取为 LangChain Documents；页面、标题、图片、表格和代码分别成文档，父文档保留正文和子文档占位引用。仅本地转换，不读取飞书、不重新构树或按长度切片。
- `rag/splitter/feishu_doc` 对 loader 结果进一步切片：图片/代码不拆，表格首行表头加单行，页面/章节复用 LangChain 递归切分并保护占位符。切片新增序号与总数，block_id、parent_block_id 等保留来源结构含义；不执行向量化或入库。
- `rag/store/feishu_doc` 使用 PyMilvus 异步客户端显式初始化数据库、集合及稠密/稀疏索引；已有集合先同步可原地更新的 Schema（可空标量新增、VARCHAR 扩容），其他差异预检报错并保留数据；再比较稠密索引类型和度量，变化时释放集合、删除并重建稠密索引后重新加载。另有显式 `backfill_space_titles` 入口，从飞书读取知识空间名称并局部更新历史缺失标题。`get_store()` 首次调用先初始化，再按 Nacos Embedding 配置在线程中构造并缓存 LangChain Milvus 对象。连接配置来自 `config/milvus_settings.py`，索引配置和新集合向量维度来自 Nacos `rag_config`；索引图使用该对象比较版本、写入切片和删除旧版本实体，不在服务启动时自动入库。
- `rag/retriever/feishu_doc` 复用存储对象进行混合检索与重排，返回 `SearchResult(doc, score)`；由检索中间件和 `tools/milvus.py:milvus_search` 调用。`milvus_query` 直接复用存储的异步客户端按标量条件补查切片；两个工具已加入内置注册表，运行时仍需远程 AgentSpec 配置。中间件负责消息注入，Agent 工厂负责模型与远程提示词组装，检索器本身不生成回答。
- `utils` 只保留被其他模块复用的能力，不作为新增业务逻辑的默认归宿。

## 修改与验证

- 调整身份、会话、模型或沙箱配置契约时，沿上述调用链检查受影响模块，不只修改单一函数。
- 注册名、远程 AgentSpec 名称和图导出名是不同层面的标识，改名时逐一核对引用。
- 阅读目标模块的 `AGENTS.md` 后再修改。跨模块改动同步维护局部指令，避免两处描述相互矛盾。
