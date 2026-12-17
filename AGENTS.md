# Agent-Project 开发指令

## 适用范围与阅读顺序

- 本文件适用于整个项目。修改源码前，沿目标路径逐级阅读 `src/AGENTS.md`、`src/agent_project/AGENTS.md` 和模块内的 `AGENTS.md`；子目录只补充局部规则。
- 文件名统一使用大写 `AGENTS.md`，不要同时创建 `Agents.md` 等大小写变体。

## 沟通与操作边界

- 当用户提问，或没有明确命令进行某种操作时，不改动工程的任何东西；回答问题或给出建议即可。可以按需进行无副作用的只读查看，不将讨论、询问或建议自动视为实施授权。
- 只有用户明确要求执行操作时，才在已授权范围内实施。不得仅因发现问题或认为某项修改有益，就自行修改代码、配置、依赖或指令文件，也不得执行会改变工程状态、数据或服务的命令。
- 保留已有修改，不顺手重构、提交或变更无关文件。下面的指令维护规则同样受此操作边界约束：只读讨论中发现指令过时，应告知用户并建议更新，不自动落盘。

## 项目定位与当前边界

- 当前项目是 Python Agent 服务：以 LangGraph Server 提供运行入口，主 Agent 使用 Deep Agents，检索 Agent 使用 LangChain create_agent 组装，以 Nacos 管理 AgentSpec、Prompt、Skill、MCP 与沙箱配置。
- Langfuse 用于追踪、离线评测和 Webhook；OpenSandbox 提供用户执行环境；MinIO 用于产物存储与交付；模型通过 OpenAI 兼容接口及自定义模型适配层调用。
- 当前 RAG 模块提供飞书标准树构建、到 Documents 的本地结构提取及进一步切片；`rag/store/feishu_doc` 提供 Milvus 初始化与缓存的 LangChain Milvus 对象，支持文档向量化写入和稠密/BM25 混合检索。`graphs/feishu_doc_index` 已编排目录分批、版本比较、构树、加载、切片、写入和旧版本清理，并注册为独立服务图；运行时显式调用，不在服务启动时自动入库，索引流程尚未接入 Agent。图片识图仍为占位，流程限制与验证边界见图模块指令。
- `retrieve_agent` 已注册为独立 Agent 服务入口：`retrieve_context` 在 Agent 执行前，读取 Nacos `rag_config.retriever`，以最后一条普通用户消息和该配置调用飞书检索器，将结果作为命名消息追加给模型。同一工厂还挂载 `OntologyContextMiddleware`：每轮从 GraphDB 读取显式本体结构，只注入当次模型请求，并通过中间件自动提供 `ontology_query`，远程 AgentSpec 无需再列出该工具。主 Agent 工厂同样挂载该中间件。检索工厂直接调用 LangChain `create_agent`，保留 `ToolStrategy(RetrieveResponse)`，不组装 Skill、子 Agent 或沙箱后端，配置读取也跳过 Skill 同步。成功生成的结构化结果位于状态的 `structured_response`，包含 `status`、Markdown `answer`、`sources` 和 `gaps`。系统提示词仍由 Nacos 提供，第 34、35、36 节课件分别提供检索生成、图片展示和格式化输出提示词示例，不会自动加载。内置注册表已加入 `get_bucket_file_url`，可生成默认 1 小时的 MinIO GET 预签名链接；Agent 使用该工具仍需在远程 AgentSpec 中配置，不能据本地注册推断远程已启用。当前子 Agent 注册表包含 `retrieve_agent`、`delivery_agent` 和 `proposal_info_agent`，是否启用由主 Agent 的远程 AgentSpec 决定；检索回答的质量回归入口见 `benchmarks`，图片展示仍无专门链路测试，本轮未进行真实服务联调。本体查询的单元测试替代了 GraphDB，未做真实仓库联调。
- `delivery_agent` 已注册为产物生成与部署的独立 Agent 入口及可选子 Agent，复用 Deep Agents 基础工厂、用户沙箱与通用消息中间件。模型、提示词、Skill 和工具由 Nacos 配置；可按需接入 sales-proposal Skill 与 deploy 工具，不在服务代码中固定 PDF 流程。通过 `ToolStrategy(DeliveryResponse)` 返回状态中的 `structured_response`，包含 `status`、Markdown `answer`、产物列表 `artifacts` 和 `gaps`；具体契约见 agents 指令。
- 报价流程由 Agent 补全信息，再由后续节点询问、确认并生成产物。`agents/proposal_info_agent.py` 定义工厂及 `ProposalRole`、`ProposalQuestion`、`ProposalInfoResponse`，按 Nacos 配置委派 `retrieve_agent` 理解或检索企业资料，以生成完整报价 JSON 为固定目标，返回逐轮补全的 `proposal`、依据说明 `information` 与按角色组织的业务问题 `questions`。`proposal` 字段与 `sales-proposal` Schema 对齐，中间态允许 `null`；`questions` 为空时检查 JSON 无缺失值，业务真实性与冲突解决仍依赖 Agent 判断。已接入 `sales_proposal` 工作流：报价信息补全 Agent 在持久化子图中保留上下文，按实际接收人动态扇出表单并收齐答复，补齐后由 `delivery_agent` 生成并部署 PDF；产物缺口退回信息补全，成功后后台通知双方 `main_agent` 交付，执行异常沿用公共执行层记录与传播逻辑；最终不审批、不中断。
- 内置工具注册表已加入 `milvus_search` 和 `milvus_query`，分别复用 Nacos 检索配置执行混合检索、通过异步 Milvus 客户端按标量条件补查切片；工具契约见 `src/agent_project/tools/AGENTS.md`。第 38 节课件提供自主检索与结构补查提示词，仍以现有中间件的首轮材料为起点；使用工具需配置远程 AgentSpec，不据本地注册推断已启用。工具未实现用户级知识空间授权，首次调用可能触发存储初始化；本轮未做真实服务验证。注册表另有 `ontology_query`，按 SPARQL 查询 GraphDB 并返回原始 JSON；检索 Agent 由本体中间件自动挂载，其他 Agent 仍需远程 AgentSpec 配置后才会调用。连接使用 `GRAPHDB_` 配置，更新函数尚未注册为工具。注册表另有 `run_workflow`、`get_workflow_status` 和 `list_workflows`：启动时按工作流契约校验并补齐 Agent 输入，列表只返回当前认证用户关联的流程并按创建时间倒序分页，按线程 ID 查询状态不做用户隔离；远程 AgentSpec 需另行启用。本地测试使用 SDK Mock，未做真实 Server 联调。
- `benchmarks` 按 Langfuse 数据集名称选择评测配置，当前仅注册 `retrieve`，评测其结构化回答的来源精准率、来源召回率、回答正确性和完整性；LLM 评分 Prompt 优先读取 Nacos，空 Prompt 使用内置模板。回归报告逐项读取 `Evaluation.metadata.test.threshold` 判定，不再使用固定的总体相似度；评分口径与验证边界见 `src/agent_project/benchmarks/AGENTS.md` 和 `src/agent_project/benchmarks/evaluators/AGENTS.md`。第 37 节课件说明质量评估方法，`resource/评测数据集` 提供 CSV，不会自动导入 Langfuse。
- 本地 Compose 提供 Milvus Standalone `v3.0.2`，使用专用 `milvus-etcd`、`milvus-minio` 与三个 `milvus_standalone_*` 命名卷，不复用 Shared MinIO 或已有旧 Milvus 卷。存储初始化使用 PyMilvus，`get_store()` 使用 `langchain-milvus` 连接该服务；其锁定版本 0.4.0 在非 Windows 平台传递引入 `milvus-lite`，当前运行仍使用 Standalone，不使用本地 Lite 数据库。
- `feishu/api` 通过官方 `lark-oapi` SDK 实现应用身份的用户信息查询、知识库目录、Docx 只读调用、图片下载、用户/群文本消息发送与撤回，以及 CardAPI/Card 卡片创建、投递和更新；索引图已调用 WikiAPI 和 DocxAPI，尚未接入 Agent 工具。`feishu/event` 提供子进程 WebSocket 监听与主进程回调分发，`event` 负责业务回调注册，`event/message` 处理消息并调用 main_agent 流式更新卡片；FastAPI lifespan 已接入启动与关闭，启动不等待远程连接就绪，缺少飞书凭据会导致启动失败。当前回调解析 text/file/image/audio/media/post，将附件下载到发送者私有卷的 `/root/uploads/<uuid>.<原后缀>`，再将正文和原始文件名/沙箱路径映射组成 content blocks 交给 main_agent；普通 JSON 文件也按原始字节保存，不在入口解析附件正文。可信长连接事件的发送者 open_id 作为 user_id，由 run_agent 签发 JWT、复用线程并排队；向发送者单聊展示状态和单次模型生成的累计正文；独立读取模型流，每隔约 200 毫秒合并刷新最新快照，正常结束前补发最终内容。已注册 `card.action.trigger`，子进程沿用原始事件转交，不返回自定义 toast，`event/card` 的验证函数返回 None 或错误字符串；失败时由 handler 更新表单内错误提示并刷新提交序号，通过时按回传序号将原卡片表单替换为结果文字，工作流卡片最后调用 resume_workflow；更新前查询线程核验工作流、待处理中断及可信操作人，非法或无权限回调直接抛错，不更新卡片；普通卡片仅更新展示结果，不再回显 JSON。不调用 Agent。交互区必须作为生成端最后一次更新，追加函数先关闭流式再预留回调序号；无共享序号存储或业务幂等保证。未接入索引，不建立额外用户映射表。附件解析/保存、消息资源下载、reply 编排、卡片回调转交、审核核验及恢复链路有 Mock 测试，底层消息发送/卡片 API、完整监听生命周期仍未验证，本轮未做真实租户或 Server 联调。第 39 节课件提供消息监听与发送示例，第 40 节介绍卡片创建、流式更新和收尾。
- `utils/run_agent.py` 提供 SDK 异步生成器：将可信业务入口的 user_id 签为短期 JWT，按用户和 Agent 复用固定线程并在 Server 排队执行，统一父、子 Agent 事件，返回共享 `AgentStatus` 与单次模型生成累计的 Markdown 快照（不跨生成拼接）；子 Agent 正文超过 200 字符时仅展示前 200 字符加省略号，主 Agent 不截断；同模块新增 `send_agent_message(agent_name, message, *, user_id, message_type="event")`，支持字符串或 Content Block 数组，通过飞书卡片发送指定 Agent 的状态和回复。`run_agent` 的 `message_type` 默认 `user`，来源类型写入 `additional_kwargs.type`。飞书 reply 只委托该函数并显式传 `user`；业务主动通知默认 `event`，身份和收件人都使用可信业务入口提供的 OpenID。已接入本体更新审核结果及 ask_user 用户决断通知，未接入定时调度，未做真实联调。`security` 验证 JWT 取得身份，仅保留身份验证和 owner/namespace 资源隔离，不再配置或判断操作权限；已移除模拟 token 和模拟权限查询，评测入口也改为签发 JWT；未接入生产用户中心。配置使用 `AGENT_SERVER_URL`、`AGENT_TOKEN_SECRET`、`AGENT_TOKEN_TTL_SECONDS`，详见 config/security/utils 指令。本地 SDK Mock、令牌及事件适配测试不代表真实 Server 联调。告警 Webhook 已验签并接收事件，尚未实现短信或邮件通知。
- `graphs` 保存手工构建的普通 LangGraph 图，不存放通过 LangChain 或 Deep Agents 创建的 Agent 图；当前包含清理图、飞书文档索引图、本体更新图和 ask_user 用户询问图。`ontology_update` 的审核及更新逻辑不依赖 AI，审核结果通知通过 main_agent 生成。初始化时按三个 OpenID 读取发起人、FDE 和主管的飞书用户资料并保存到状态，审核中断携带三份资料；依次执行 FDE 和主管审核，默认不跳过，显式启用本人免审时仅跳过与发起人 OpenID 相同的步骤，审核完成后执行 SPARQL 更新，服务入口复用 Langfuse 追踪包装。通过 workflow 执行入口可发送或复用中断交互卡片，直接调用 Server 图不发送审核交互卡片。审核结果由节点安排本进程后台任务调用 `send_agent_message` 通知，发送不阻塞审核，异常记日志且不阻止后续流程，服务重启不自动补发。FDE 结果发给申请人，主管结果发给 FDE 和申请人，同一次结果按 OpenID 去重。审核回调已核验处理人及当前中断后接入恢复，真实链路待联调。调度计划由外部服务管理，代码中没有自动注册定时计划的逻辑。

- `event/message/card_schema.py` 统一定义审批、单选和通用表单契约，新增 `FormField` 和 `FormInteraction`，支持描述文本、多行文本和单选组成的多字段表单，已纳入 `WorkflowCardConfig.interaction`。已接入卡片生成、填写校验、错误提示、结果展示及工作流恢复。工作流按服务端当前中断的表单定义校验，并在任何卡片更新前核验操作人。普通表单只展示结果。本地 Mock 链路通过，未做真实飞书联调。详见 `src/agent_project/graphs/workflow/AGENTS.md`。

## 架构与目录导航

- `agents/memory_agent.py` 通过 `MemoryAgentFactory` 继承 `AgentFactory`，按 Nacos 配置模型、提示词和工具，提供 `factory`/`factory_with_trace`。待发布配置与提示词位于 `resource/agent/memory_agent/`；不自动发布；已在 `langgraph.json` 注册 `memory_agent` 服务入口，未注册业务子 Agent。空白 Wiki 模板位于 `docker/sandbox/memory/`，构建时复制到 `/root/memory/`，不自动迁移已有用户卷。当前 `middlewares/memory/` 提供记忆中间件、记忆读取工具和使用提示词，以及独立的 `extract_memory` 异步函数（直接通过 Server 按用户排队调用 Memory Agent，由 Agent 内部中间件用 `input_messages` 替换旧消息并清除旧摘要引用），已实现模型请求中的记忆系统提示词追加，以及用户输入、AI 回复和工具结果的 `created_at` 补充，`aafter_agent` 已接入状态消息增量归档与后台记忆提取，已实现每轮读取沙箱记忆索引并在各次模型请求末尾追加 `memory` JSON 消息，已实现按 Token 阈值等待本次记忆提取后保留本轮、以占位消息替换旧历史，中间件已挂载到 `main_agent`，位于通用消息包装之前，其他 Agent 未挂载。
- 原始消息存储位于 `rag/store/raw_message`，独立集合 `memory_messages`，提供追加、按 ID 获取、自由条件列表及混合搜索；公开查询限定用户，新增去重仅由进程内锁保护，跨进程需上游串行调度。List 使用键集游标，Search 在配置的固定候选窗口内分页（默认 1000），游标不是快照。完整消息与检索文本使用 `TEXT`，需要 Milvus Storage V3（`common.storage.useLoonFFI: true`）；查询工具已由 `tools/memory.py` 接入，记忆 Agent 通过远程 `AgentSpec.tools` 启用。部署说明见 `src/agent_project/rag/store/raw_message/README.md`。
- 业务对话 Agent 的中间件分为通用和业务两层。通用列表由 `middlewares.get_common_middlewares()` 维护，当前包含结构化消息中间件；主 Agent、检索 Agent、general-purpose 和自定义子 Agent 都接入。模型输入里的 HumanMessage 包装为 `type`、`timestamp`、`content`；媒体块保留，程序材料和委派任务标记为 `event`，缺省为 `user`。时间是本次模型请求的封装时间，原始状态不变。本轮只做本地假模型验证，未验证真实模型质量或 Server 链路。

| 路径 | 职责 |
| --- | --- |
| `src/agent_project/core` | 【第 1 层】零业务/外部依赖核心：`config/`（环境 Settings）、`security/`（JWT 与认证授权）、`context.py`（请求上下文）、`contracts/`（跨层 Agent/Card 契约）及 `utils/`（纯无状态工具） |
| `src/agent_project/infra` | 【第 2 层】外部系统适配器：`nacos/`、`llm/`（模型/推理/Embedding）、`feishu/`（SDK API 与长连接监听）、`storage/`（MinIO）、`sandbox/`（OpenSandbox 客户端与 Deep Agents 后端）、`graphdb/`（SPARQL）及 `observability/`（Langfuse 追踪/签名/清理） |
| `src/agent_project/domains` | 【第 3 层】核心业务领域：`knowledge/feishu_doc/`（构树/加载/切片/存储/检索）、`memory/`（原始消息存储、归档提取服务、记忆中间件与查询工具）及 `workflow_engine/`（工作流契约、注册、执行锁、发卡去重与 SDK 调度） |
| `src/agent_project/agents` | 【第 4 层】Agent 装配与运行：`base/`（`AgentFactory`、`MainAgentState`）、`middlewares/`、`tools/`、`runner.py`（流式运行与卡片发送）及 `main_agent` / `retrieve_agent` / `delivery_agent` / `proposal_info_agent` / `memory_agent` |
| `src/agent_project/workflows` | 【第 4 层】LangGraph 图：`interactive/`（`ask_user`、`ontology_update`、`sales_proposal`）与 `pipelines/`（`feishu_doc_index`、`delete_old_trace`） |
| `src/agent_project/interfaces` | 【第 5 层】外部接入层：`http/`（FastAPI 自定义路由、Langfuse Webhook、飞书监听生命周期）与 `feishu/`（飞书消息解析/附件/回复与卡片交互回调） |
| `src/agent_project/evals` | 独立评测子包：数据集与按名称选择的实验配置、`evaluators/`（Agent 任务、来源指标与 LLM 回答评分） |
| `deploy` | 部署与外部服务配置：`docker-compose*.yml`、`litellm-config.yaml`、`opensandbox_config.toml`、`milvus/`、`nacos/` 与 `sandbox/`（沙箱 Dockerfile 与空白记忆 Wiki 模板） |
| `assets` | 非运行期业务资产：`nacos/`（待发布 AgentSpec 与提示词）、`skills/`（与 `skills.zip`）、`ontology/demo.ttl`、`fixtures/`（示例知识库、评测 CSV 与销售线索） |
| `tests/unit` | 离线单元测试（Mock 外部依赖，无需启动外部服务） |
| `tests/integration` | MinIO、Deploy 与 Milvus 集成测试，按环境变量启用 |
| `tests/benchmark` | 依赖真实 Agent、Langfuse、Nacos 和模型的质量回归；按每项评分返回的阈值生成报告 |

运行入口由 `langgraph.json` 定义：`memory_agent` 指向 `agent_project.agents.memory_agent:factory_with_trace`，`main_agent` 指向 `agent_project.agents.main_agent:factory_with_trace`，`retrieve_agent` 指向 `agent_project.agents.retrieve_agent:factory_with_trace`，`delivery_agent` 指向 `agent_project.agents.delivery_agent:factory_with_trace`，`proposal_info_agent` 指向 `agent_project.agents.proposal_info_agent:factory_with_trace`，`delete_old_trace` 指向 `agent_project.workflows.pipelines.delete_old_trace:graph`，`feishu_doc_index` 指向 `agent_project.workflows.pipelines.feishu_doc_index.graph:factory_with_trace`，`ontology_update` 指向 `agent_project.workflows.interactive.ontology_update.graph:factory_with_trace`，`ask_user` 指向 `agent_project.workflows.interactive.ask_user.graph:factory_with_trace`，`sales_proposal` 指向 `agent_project.workflows.interactive.sales_proposal.graph:factory_with_trace`；鉴权入口是 `agent_project.core.security.auth:auth`，自定义 HTTP 应用是 `agent_project.interfaces.http.main:app`。调整导出名称或模块路径时同步检查该文件。

- 检查点保留决策：目标是支持长期会话并减少历史快照占用；选定方案是在 `langgraph.json` 全局配置 `checkpointer.ttl`，使用 `keep_latest`、`default_ttl=60` 分钟、`sweep_interval_minutes=5` 分钟，暂不在业务代码中手动清理。原因是当前不需要时间旅行，保留线程及继续运行所需的最新状态即可。实现状态：已配置并完成本地配置检查，未重启服务或验证实际清理。`keep_latest` 的到期窗口会在运行结束或线程状态更新后刷新，到期后由后台扫描清理，不是固定每小时执行一次，也不负责裁剪最新状态中的消息。当前安装的 in-memory runtime 未实现线程 TTL 扫描，且拒绝 `keep_latest` 手动清理；Deep Agents 的消息状态使用 `DeltaChannel`，实际部署后端对增量恢复链的保留能力仍需验证，配置校验通过不能证明清理已生效。

## 环境与常用命令

- 从项目根目录执行命令。Python 版本按 `pyproject.toml` 固定为 `3.13.11`，依赖使用 uv 管理，安装用 `uv sync`。
- 配置项见 `.env.example` 和各 Settings 类。不要将实际 `.env` 内容、访问密钥或令牌写入文档、日志和测试输出。

| 命令 | 用途与前提 |
| --- | --- |
| `make dev` | 启动 LangGraph 开发服务，端口 80，每个 worker 最多并发运行 10 个任务；按配置依赖外部服务 |
| `make debug` | 开发服务另开调试端口 5678，每个 worker 最多并发运行 10 个任务 |
| `docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait milvus` | 仅启动 Milvus Standalone 及其专用 etcd、MinIO，并等待健康检查 |
| `make build TAG=<镜像标签>` | 构建 Agent 服务镜像 |
| `make test-units` | 本地单元测试（`tests/unit`），无需启动外部服务 |
| `MINIO_INTEGRATION=1 uv run pytest -q tests/integration/test_minio.py` | 仅验证真实 MinIO，使用随机测试桶 |
| `MINIO_INTEGRATION=1 DEPLOY_INTEGRATION=1 DEPLOY_SANDBOX_IMAGE=<已准备的镜像> uv run pytest -q tests/integration/test_deploy.py` | 真实 MinIO 与 OpenSandbox 部署验证 |
| `make test-integrations` | 当前 Makefile 同时启用 MinIO 和 Deploy，并固定镜像为 `opensandbox-python-node:1.0`；Milvus 测试需另设 `MILVUS_INTEGRATION=1` |
| `MILVUS_INTEGRATION=1 .venv/bin/pytest -q tests/integration/test_feishu_doc_schema.py` | 真实 Milvus 随机隔离库的 Schema 同步、历史标题局部更新及检索验证；Nacos/飞书使用 Mock |
| `make test-benchmark DS=<数据集名称>` | 对已注册配置的真实数据集评测，当前为 `DS=retrieve`；会调用 Agent、Nacos 和模型并记录实验 |
| `make test-benchmark DS=all` | 遍历 Langfuse 全部数据集；遇到未注册配置的数据集会报错，注意调用量和费用 |

`make docker-recreate` 会强制重建 Compose 容器，不是普通测试的准备步骤。集成测试不会替你启动服务或构建镜像；详细测试契约见 `tests/integration/README.md`，若其命令说明与 Makefile 不一致，以实际 Makefile 和测试启用条件为准。

Milvus SDK 端口为 `127.0.0.1:19530`，健康检查及 WebUI 为 `127.0.0.1:9091`；专用 MinIO API / 控制台为 `127.0.0.1:19000` / `127.0.0.1:19001`。Milvus 容器设置 `TZ=Asia/Shanghai` 使用东八区；WebUI 日期显示需另行核对，不能仅凭容器时区推断。Compose 将 `deploy/milvus/user.yaml` 只读挂载到 `/milvus/configs/user.yaml`；该文件为 DashScope 模型重排预留 `qwen_rerank` 凭据和 `ali.url`。仓库只提交 `deploy/milvus/user.yaml.example`，本地复制后填写真实 Key 和完整 Endpoint；`user.yaml` 已加入忽略列表，真实凭据不得提交。当前是未启用 Milvus 身份认证的本地开发部署，MinIO 凭据不用于 Milvus 登录。部署修改检查 Compose 配置、服务健康和实际 SDK 读写；不要用 `down -v` 清理测试。新命名卷利用镜像目录的 UID/GID `999:999` 初始化权限，恢复外部数据卷后需另行核对所有权。

## 全局修改与验证要求

- 实现功能前先检查是否有适用的公开库，优先使用成熟、知名的库，尤其是官方库或官方 SDK；不要仅为了减少依赖而自行重写这些库已有的能力。确有不适用之处时，说明具体原因。需要新增安装库时，先向用户说明库名、用途和选择理由，获得用户明确许可后再添加依赖并安装；同一会话中已获许可的安装不重复询问，已有依赖可直接复用。
- 遵循局部现有风格，新接口补充准确的类型标注；不要为了统一排版扩大修改范围。项目尚未定义统一 formatter/linter 配置，不虚构检查命令。
- 异步路径使用异步客户端；同步 SDK 的阻塞调用需要适当隔离，例如 `asyncio.to_thread`。不要在已有事件循环内调用 `asyncio.run`。
- 用户身份来自认证上下文；不得通过模型可填写的参数选择其他用户的沙箱或对象前缀。
- 模型可修复的参数错误与认证、配置、服务错误应保持区分；不要捕获所有异常后伪装成功。
- 按改动选择验证：纯文档检查路径、命令与事实；缓存改动运行单元测试；存储和部署改动运行对应集成测试；Agent 行为改动按场景评测。不要对所有改动默认执行整个测试目录。
- 缺少外部服务时报告未验证项。区分源码检查、本地测试、Mock 和真实服务验证；测试跳过不等于验证通过。
- 模块接口、入口、环境变量、资源路径或行为契约变化时，同步检查相关调用方、测试和指令文件。
- 工作流工具或具体工作流的名称、功能、输入参数、默认值、处理流程或结果语义变化时，同一轮已授权开发中同步维护 `resource/skills/workflow/SKILL.md` 与对应 reference；新增工作流补充主文档目录和详细 reference。

## 课件配图要求

- 课件图片默认不加标题，以图形、嵌套、连线、箭头、位置和颜色直观表达概念关系或流程，让图片本身承担解释作用。
- 不在图片中堆叠文字说明；必须使用文字时，仅保留少量必要的概念名、标签或简短示例，不用大段文字代替图形表达。

## 保持的设计约束

- 环境连接参数由 Settings 管理，Agent 行为资源由 Nacos 组装；避免把远程配置复制成多个本地硬编码版本。
- 普通用户沙箱使用私有可写 `/root` 和共享只读 `/shared`；共享资源维护沙箱可以写 `/shared`，不能将这一权限扩展到普通用户沙箱。
- Deploy 在沙箱内直传 MinIO；目录部署先清理目标前缀再上传，单文件只覆盖同名对象。目录替换不是原子操作，上传失败不恢复旧文件。
- 评测标准必须可比较；调整 Prompt、评分维度、权重、数据集或门槛时说明变化，不通过放宽标准掩盖回归。
- 新的持久设计决策用“目标、选定方案、原因、实现状态”简短记录；长篇讨论放独立文档并链接，不把未实现方案写成现有行为。

## AGENTS.md 的维护规则

- **快捷指令“更新指令文件”**：用户发送这几个字，即明确授权执行本节的指令维护流程，无需再次确认。以当前工程 Git Diff 为依据检查改动，更新受影响的 `AGENTS.md`，并按下述新增规则补齐缺失的指令文件。
- **检查改动**：先查看 `git status --short`、`git diff` 和 `git diff --cached`，覆盖未暂存与已暂存改动；同时读取未跟踪的新文件，避免 Git Diff 未显示它们而漏查。用户指定比较范围时按其范围执行，否则默认检查当前相对 HEAD 的未提交更改。
- **定位与同步**：沿变更路径阅读各级 `AGENTS.md`，核对当前源码、调用方、配置和测试，判断哪些指令需要更新；新目录或缺失局部职责、契约与验证说明的目录按需创建 `AGENTS.md`。移动、删除和跨模块变更同步清理旧路径，并更新受影响的上下层指令；仍准确的文件不必改动。
- **执行边界与交付**：该快捷指令授权修改或创建指令文件，不授权顺手修改业务代码、配置、课件正文或其他文档，也不授权运行有外部副作用的命令或提交代码。保留已有修改；完成后检查差异、路径和事实一致性，简要报告更新/新增的文件、验证范围及发现但未修改的问题。没有需要更新的内容时直接说明。
- 维护范围包括根目录及各级子目录的 `AGENTS.md`。根目录记录项目全局事实和共同规则，子目录记录本目录的职责、实际行为与局部约束；避免重复上层内容，不将其他目录的实现写成本目录的能力。
- **何时新增**：在用户授权的开发中新增源码目录或独立业务模块时，同步新增对应的 `AGENTS.md`；已有目录缺少指令且需要明确职责、关键契约或局部验证方式时，在授权范围内补齐。不为缓存、构建产物、虚拟环境等生成目录创建指令文件。
- **课件目录例外**：`课件` 目录不创建 `AGENTS.md`；不因新增或修改课件而补建指令文件，也不在指令文件中逐节记录课件内容。目录导航只需简要说明这里保存课件。
- **何时修改**：目录职责、调用流程、入口或导出、接口与数据结构、配置项与默认值、资源路径、权限边界、错误语义、依赖要求、测试命令或覆盖范围发生变化时，在同一轮已授权修改中更新受影响的指令文件。功能完成、移除或替换后，同步更新实现状态，删除失效描述。
- **目录移动或删除**：移动模块时同步调整指令的适用范围、路径和上下层引用；删除模块时移除其指令，并清理根目录导航及其他指令中的失效引用。
- **以当前事实为依据**：编写和更新前核对本目录源码、配置、入口和测试；命令以实际定义为准，外部行为以可核实的文档或真实验证为准。不得凭目录名、旧指令或计划推断能力已经实现。
- **区分事实与要求**：当前实现、开发约束、已确定但未实现的方案应明确区分。发现代码未满足某项约束时，记录实际差距，不将约束表述成已经具备的保证；未经验证的行为标明验证边界。
- **同步上下层**：局部变化影响全局架构、导航或共同契约时，同时更新根目录；影响其他模块调用关系时，检查并更新相应目录的指令，保证各层描述一致。
- **完成前核对**：逐项确认本次改动涉及的指令仍与目录事实一致，路径存在、命令有效、状态准确且没有相互矛盾。维护指令不能成为扩大业务修改范围的理由；授权范围外发现的过时内容应向用户说明并提出建议。
