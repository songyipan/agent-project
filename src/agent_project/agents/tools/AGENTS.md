# 模型可调用工具

## 职责与注册

- 工具使用 LangChain `@tool`；复杂输入沿用 Pydantic `args_schema`，描述应让模型理解参数和副作用。
- `__init__.py:_AVAILABLE_TOOLS` 是内置注册表，`get_tools(names)` 按输入顺序选择，当前忽略未知名称。
- 新工具同步注册表、导出和远程 AgentSpec 的工具名称；用户身份从运行上下文读取，不能暴露为模型自由填写的参数。

## 现有工具约束

- `memory.py` 提供 `get_raw_message(message_id)`、`list_raw_messages(filter_expr=None, limit=50, cursor=None)` 和 `search_raw_messages(query, filter_expr=None, limit=10, cursor=None)`，均加入内置注册表。记忆 Agent 及其他业务 Agent 均通过远程 `AgentSpec.tools` 显式启用；主 Agent 通过 `MemoryMiddleware.tools` 自动挂载。
- 三个工具复用 `rag/store/raw_message`，`user_id` 从认证上下文取得，不暴露给模型。List/Search 使用自由 Milvus 条件，`limit` 为 1～100，游标透传。按 ID 返回完整 JSON 或 null；列表返回 `items`/`next_cursor`；搜索返回带 `message`/`score` 的结果页，保留底层候选窗口和非快照分页语义。
- 工具只查询消息，首次调用仍可能触发 Store 初始化。参数校验和 `MessageQueryError` 转为可修复工具错误，身份、配置和服务异常传播。`tests/units/test_memory_tools.py` 使用 Mock 验证注册、身份、分页及错误分类。
- `ontology.py` 提供 `ontology_query(sparql)`，已加入内置注册表，调用 `utils.ontology.execute_sparql` 的查询端点，返回原始 JSON。空白输入及 HTTP 400 转为可修正的工具错误，其他服务错误向上传播。更新函数仅供底层调用，尚未注册为工具。检索 Agent 挂载本体中间件时，LangChain 还会通过中间件 `tools` 自动提供该工具，不要求远程 AgentSpec 再列出名称。
- `web_search`、`fetch_url` 调用同步 Tavily SDK，通过 `asyncio.to_thread` 隔离阻塞；保留原有结构化响应。
- 非阻塞询问使用 `run_workflow("ask_user", input)`，不需要启动前二次确认；Skill 要求所有询问走此入口。旧阻塞式 `ask_user_question` 工具及注册已移除；远程 AgentSpec 若仍配置旧名称，会按未知工具忽略，需使用 `run_workflow`。
- `get_current_time` 当前返回宿主机本地时区的 ISO 时间，虽然工具描述称北京时间，实现未固定 `Asia/Shanghai`；修改时间语义时同时更新描述与测试。

## 工作流工具契约

- 公共使用说明在 `resource/skills/workflow/SKILL.md`，非阻塞询问在 `references/ask-user.md`，本体更新在 `references/ontology-update.md`，销售报价在 `references/sales-proposal.md`。`run_workflow` 的工具描述列出可调用的工作流名称和调用时机，详细参数指向 Skill。
- `run_workflow` 目录新增 `sales_proposal`：仅接受 `customer_name`、`contact_name`、`contact_info`、`requirements`、`usage_scale`、`budget`、`delivery_requirements` 七个非空字符串；具体 Spec 补齐认证负责人及 Nacos 配置主管（未配置或仅含空白时回退为当前认证负责人），动态扇出多人表单并收齐答复，生成并部署 PDF 后通知双方 `main_agent`，无最终审批。
- `workflow.py` 提供已注册的 `run_workflow(workflow_name, input)`、`get_workflow_status(thread_id)` 和 `list_workflows(limit=20, offset=0)`。运行时仍需在 Nacos AgentSpec.tools 中配置这些名称。
- 启动工具按 `validate_agent_input`、`convert_agent_input`、`service.run_workflow` 执行，不读取具体字段或 Nacos 配置。当前本体更新只接受 title、description、sparql，转换契约补齐发起人、审核人和免审开关。工具不直接做完整输入校验，服务层仍保留该校验。
- 启动返回 `thread_id`、`workflow_name` 和安排结果文案，只表示线程和本地后台任务已创建。每次调用创建新实例。卡片由执行层发送，工具不复用 Agent 的流式回复卡片。
- 状态查询按 thread_id 读取共享 Store 原文，不按当前用户过滤；无记录返回明确提示。列表工具用 `get_user_id` 查询当前用户关联的流程，返回 `items` 与 `next_offset`，按创建时间倒序。分页错误作为可修复校验错误，身份缺失和服务异常向上传播。
- 模型参数和 Spec 校验错误作为可修复工具错误返回。身份缺失、配置及服务错误向上传播。本体更新把 Nacos 的 Pydantic ValidationError 包装为 RuntimeError 并保留 cause。
- 验证：`.venv/bin/pytest -q tests/units/test_workflow_tools.py tests/units/test_workflow_list.py`，使用模拟模型和 HTTPX MockTransport，后台图执行替换为 Mock。未验证真实模型选择、Nacos、Server、飞书或 GraphDB。

## Milvus 检索与查询契约

- `milvus.py` 提供已加入内置注册表的 `milvus_search`、`milvus_query`；实际 Agent 使用仍需远程 AgentSpec 配置工具名称。第 38 节课件提供自主检索和结构补查提示词，不自动修改远程配置；当前 `retrieve_agent` 仍保留首轮检索中间件。
- `milvus_search(question, filter=None)` 异步读取 Nacos `rag_config.retriever` 并传给飞书检索器，返回 `[{doc, score}]`；`doc` 为 Document 的 JSON 字典，包含 `page_content` 与 `metadata`。候选数、返回数、检索参数与融合/重排方式由配置控制，分数不是统一的置信概率。
- `milvus_query(filter, limit=20, offset=0)` 通过缓存存储的异步 Milvus 客户端读取 `feishu_doc` 切片，返回含 `text` 和来源/结构字段的原始字典列表，不返回 `dense`、`sparse`，启用动态字段时额外请求 `$meta`。不执行相似度检索，不生成 score，不保证正文顺序或跨页快照一致。
- query 的 filter 必填，空字符串允许不筛选；limit 为 1～100，offset 为 0～16383，且两者之和不得超过 16384。切片主键 `id` 与来源块 `block_id` 不同，`references[].id` 对应来源块；补查应限定已知文档及必要的版本，重建时结合 `order`、`chunk_index`、`table_row_index`。
- 空白 question、超出分页窗口等 `ToolException` 与 Pydantic 参数校验错误作为可修复的工具错误返回；配置、模型及 Milvus 错误（含无效过滤表达式）向上传播，不伪装为空结果。工具未读取认证用户或强制限定可访问的知识空间，不能描述为已具备用户级文档授权。
- 两个工具均沿用 `get_store()` 的首次初始化行为，可能创建或同步数据库、集合与索引；不能将整个调用过程描述为无副作用的只读操作。查询正文自身不写入数据。

## MinIO 临时链接契约

- `get_bucket_file_url(bucket_name: str, bucket_filename: str)` 已加入内置注册表；每次调用使用 `config/minio_settings.py` 的连接配置创建 `MinIO`，将 `bucket_filename` 作为 `presigned_get_file_url` 的 `filename`，异步返回 URL 字符串。
- 工具未显式传入过期时间，沿用客户端默认 1 小时；实际可访问性及有效期仍受对象存在、服务端权限和签名凭据约束。生成链接不预检查对象存在，不上传文件、不建桶或修改桶权限；参数、配置和签名错误原样传播。
- 当前桶名与对象键均由模型填写，工具未读取认证用户，也未校验允许的桶、用户前缀或参数是否来自检索结果。不得将其描述为具备用户级对象授权；需要隔离用户对象时，应在授权开发中补充服务端校验，不能仅依赖提示词。
- 第 35 节课件约定从本次 `kind=image` 的检索结果中读取 `payload.bucket_name`、`payload.bucket_filename`，调用工具后使用实际 URL 输出 Markdown 图片；这是提示词示例，不会自动配置 Nacos AgentSpec 或系统提示词。

## Deploy 数据与错误契约

- 文件留在用户沙箱内，通过 `/sandbox_utils` 的 Python 和 MinIO 客户端直传，不经宿主机下载再上传。沙箱镜像来自项目 `docker/sandbox/Dockerfile`。
- 使用固定桶 `agent-artifacts`，对象前缀为 `{认证用户ID}/{target_dirname}`。沙箱上传地址用 `MINIO_ENDPOINT_IN_SANDBOX`，返回 URL 使用宿主 `MINIO_ENDPOINT`。
- path 为不含 `..` 的沙箱绝对路径；目标和入口为非空相对路径，禁止空段、`.`、`..` 和空字符。入口必须实际存在，单文件入口必须为文件名。
- 目录部署先删除严格带末尾 `/` 的目标前缀，再上传新目录，避免删除名称相似的其他项目；单文件只覆盖同名对象并保留其他对象。
- 目录替换非原子，清理失败停止，上传失败不恢复旧文件。公共 MinIO `upload_dir` 本身不会清理旧对象，不混淆两层语义。
- 返回总数、成功数、失败数、失败原因和成功入口 URL；Deploy failures 的键是沙箱绝对路径，URL 保持入口顺序并编码特殊字符。
- 参数和产物路径错误使用可修复的工具错误；身份、配置、连接和旧对象清理错误终止运行。单文件上传失败计入结果，不能伪装全部成功。
- 上传脚本通过 shell 安全引用传入，结果从 `__DEPLOY_RESULT__=` 标记行解析；错误输出脱敏，不能泄露密钥或编码后的配置。
- 工具只上传产物，不改写网页资源路径；静态页面构建应支持部署子目录。

## 修改与验证

`milvus_search`、`milvus_query` 当前没有专门测试；底层存储测试不能证明工具参数、注册或 Agent 自主补查链路可用。本轮仅核对源码与指令，未验证真实 Milvus、Nacos 或 Agent 工具调用。

`tests/units/test_ontology_context.py` 用替代的 GraphDB 查询覆盖中间件自动绑定，以及 `ontology_query` 把 HTTP 400 转为工具错误、其他 HTTP 状态继续抛出。未调用真实 GraphDB，也不覆盖空白 SPARQL 或更新语句。

`get_bucket_file_url` 当前没有专门测试；`tests/intergrations/test_minio.py` 覆盖底层预签名 URL，但不证明工具注册、Agent 工具选择或图片展示链路可用。本轮仅核对源码与指令，未调用真实 MinIO 或 Agent 服务。

Deploy 修改运行 `tests/intergrations/test_deploy.py` 的相关场景，启用条件见根目录指令；参数 schema 可单独本地验证。测试使用独立随机桶和无持久卷沙箱，不能替换为生产资源。改变部署语义时同步 schema、docstring、测试契约与本文件；测试不覆盖完整 LLM 工具选择或 Agent Server 鉴权。

- ask_user 工作流的 Agent 输入为 title、description、kind（默认 single_select）、options、fields 和 submit_label。单选至少一个选项且程序强制自定义，approval 仅同意/拒绝。form 使用 fields 生成多字段表单，submit_label 默认“提交”，填写结果为 `answer.values`。禁止内部身份、通知目标或 allow_custom 字段；转换契约只读取当前认证用户，不读取 Nacos。结果通过后台 event 通知 main_agent，调用方可结束当前轮次，不等待或轮询；工具代码仍不包含具体工作流分支。`tests/units/test_workflow_tools.py` 增加真实 create_agent 和假模型驱动启动与认证身份的 Mock 验证，不能证明真实模型遵循 Skill。
