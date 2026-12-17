# agent_project 包（5 层模块化单体架构）

## 分层与单向依赖规则

本包按 5 层 + 独立评测子包组织，依赖方向严格自上而下（禁止跨层倒依赖）：

`interfaces（第 5 层） → agents / workflows（第 4 层） → domains（第 3 层） → infra（第 2 层） → core（第 1 层）`

| 层级 | 目录 | 职责与边界 |
| --- | --- | --- |
| 第 1 层 | `core/` | 零业务与外部 I/O 依赖：`config/`（环境 Settings）、`security/`（JWT 与认证授权）、`context.py`（认证用户与线程上下文）、`contracts/`（跨层 Agent/Card 契约）、`utils/`（纯无状态缓存等工具） |
| 第 2 层 | `infra/` | 外部系统适配器（只依赖 `core` 及同层 `infra`）：`nacos/`、`llm/`（模型/推理/Embedding，包入口触发 `openai_reasoning` 注册）、`feishu/`（SDK API 与长连接）、`storage/`（MinIO）、`sandbox/`（OpenSandbox 客户端与 Deep Agents 后端）、`graphdb/`（SPARQL）、`observability/`（Langfuse 追踪/验签/Prompt/清理） |
| 第 3 层 | `domains/` | 核心业务领域：`knowledge/feishu_doc/`（构树/加载/切片/存储/检索）、`memory/`（原始消息存储、归档提取服务、记忆中间件、提示词与工具）、`workflow_engine/`（工作流契约、注册表、执行锁、发卡去重与 SDK 调度） |
| 第 4 层 | `agents/` | Agent 装配与运行：`base/`（`AgentFactory`、`MainAgentState`）、`middlewares/`（通用与业务中间件）、`tools/`（模型工具注册表）、`runner.py`（流式运行与飞书卡片推送）及各具体 Agent 入口（`main_agent`、`retrieve_agent`、`delivery_agent`、`proposal_info_agent`、`memory_agent`） |
| 第 4 层 | `workflows/` | 手工构建的 LangGraph 图：`interactive/`（`ask_user`、`ontology_update`、`sales_proposal`）与 `pipelines/`（`feishu_doc_index`、`delete_old_trace`） |
| 第 5 层 | `interfaces/` | 外部接入层：`http/`（FastAPI 应用、Langfuse Webhook、飞书监听生命周期）与 `feishu/`（消息解析、附件保存、回复与卡片交互回调） |
| 离线评测 | `evals/` | 独立评测子包：数据集、实验配置与 `evaluators/`，仅由 `interfaces/http/experiment_webhook.py` 和 `tests/benchmark/` 调用 |

## 主要调用链

- **LangGraph 入口**：`langgraph.json` → `agents/*:factory_with_trace` / `workflows/*:factory_with_trace` → `infra/observability/trace_wrapper.py`。
- **HTTP & 飞书入口**：`interfaces/http/main.py:lifespan` → `interfaces/feishu/listener.py` → `infra/feishu/event` → `interfaces/feishu/{message,card}` → `agents/runner.py:send_agent_message` / `domains/workflow_engine/service.py:resume_workflow`。
- **主 Agent 装配**：`agents/main_agent.py` 复用 `agents/base/agent_factory.py`，业务中间件依次为 `turn_summary`、`OntologyContextMiddleware`、`MemoryMiddleware`（默认阈值 `30000`），基类末尾统一追加 `agents/middlewares/structured_message.py`。
- **跨层契约解耦**：`AgentStatus`、`AgentOutput`、`CardStatus`、`ApprovalInteraction` / `SingleSelectInteraction` / `FormInteraction` 统一收敛在 `core/contracts/`，消除此前编排层反向依赖接入层的问题。

## 修改与验证

- 新增模块须落到对应层级，不得重新把外部客户端或业务编排堆回通用工具目录。
- 调整图导出或入口路径时同步检查 `langgraph.json`、`deploy/sandbox/Dockerfile`、`Makefile` 及对应测试。
- 跨模块改动同步更新目标目录的 `AGENTS.md`。
