<div align="center">

# Agent-Project · 企业级 AI Agent 开箱即用项目模板

**一套面向生产环境的企业级 Multi-Agent 工程架构与开箱即用项目模板**

[![Python](https://img.shields.io/badge/Python-3.13.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Server-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![DeepAgents](https://img.shields.io/badge/DeepAgents-Multi--Agent-4F46E5)](https://github.com/langchain-ai/deepagents)
[![Milvus](https://img.shields.io/badge/Milvus-3.0.2_Hybrid_RAG-00A1EA)](https://milvus.io/)
[![Nacos](https://img.shields.io/badge/Nacos-3.2_AI_Registry-2B6CB0)](https://nacos.io/)
[![Langfuse](https://img.shields.io/badge/Langfuse-v4_Observability-000000)](https://langfuse.com/)
[![uv](https://img.shields.io/badge/uv-Package_Manager-DE5FE9)](https://docs.astral.sh/uv/)

**简体中文** | [English](./README.en.md)

</div>

---

## 项目简介

**Agent-Project** 是一套经过完整工程化打磨的**企业级 AI Agent 项目模板与参考架构**。它并非简单的 Demo 脚本，而是从一开始就按生产可用标准构建：内置 **5 层单向依赖模块化架构**、**多 Agent 编排与动态配置治理**、**分层长期记忆系统**、**结构化混合检索 RAG + 领域本体知识图谱**、**非阻塞式人在回路（HITL）交互工作流**、**用户级容器沙箱与产物交付**，以及**全链路可观测与自动化评测体系**。

无论你要构建企业销售助手、研发协同 Agent、知识库问答平台还是复杂业务审批流，都可以直接基于本模板 **开箱即用、按需裁剪、快速落地**。

---

## 核心能力（开箱即用）

| 能力域 | 核心特性 |
| --- | --- |
| **5 层模块化架构** | `interfaces → agents / workflows → domains → infra → core` 严格单向分层，公共契约下沉 `core/contracts`，彻底消除跨层倒依赖与 `utils` 膨胀，天然支持演进为多服务 |
| **多 Agent 编排与动态治理** | 基于 **LangGraph Server + Deep Agents**，配合 **Nacos AI Registry** 统一动态托管 AgentSpec、Prompt、Skill、MCP 与沙箱配置，支持主/子 Agent 委派与结构化输出 |
| **生产级分层记忆系统** | 原始消息自动增量归档至 **Milvus Storage V3**；后台按用户串行排队调用 `memory_agent` 维护沙箱 Wiki（场景 / 用户 / 经验三层记忆）；支持 Token 阈值自动裁剪上下文与占位回查 |
| **Agentic 混合 RAG + 本体图谱** | 飞书文档按标题树结构化解析、父子引用切片与增量版本索引；**Milvus 3.0 稠密 + BM25 稀疏混合检索与重排**；集成 **GraphDB（SPARQL）** 实时注入显式本体 Schema 与图谱查询 |
| **非阻塞式人在回路工作流** | 内置通用工作流引擎（线程级执行锁、中断卡片按 `interrupt_id` 持久化去重、状态追踪与分页查询），开箱支持审批、单选及多字段交互表单，用户处理后自动恢复并异步通知主 Agent |
| **用户级安全沙箱与产物交付** | 基于 **OpenSandbox** 为每位认证用户提供持久化私有卷与只读共享 Skill 卷；产物在沙箱内直传 **MinIO** 并生成可访问链接，严禁跨用户越权 |
| **企业 IM 流式交互接入** | 内置飞书长连接 WebSocket 监听与多模态附件落盘，统一适配父/子 Agent 流式事件，以 200ms 节流合并刷新流式 Markdown 卡片，支持交互表单回调校验与恢复 |
| **全链路可观测与自动化评测** | 集成 **LiteLLM 统一模型网关** + **Langfuse v4** 全链路追踪、Webhook 告警与离线 Benchmark 评测框架，支持按指标阈值自动生成质量回归报告 |

---

## 系统分层架构

系统遵循**严格的 5 层单向依赖原则**（上层仅依赖下层，底层零业务耦合）：

```mermaid
flowchart TD
    L5["第 5 层 · interfaces 外部接入层<br/>FastAPI Webhooks / 飞书长连接消息与卡片回调"]
    L4A["第 4 层 · agents 编排与运行时<br/>AgentFactory / 中间件 / 工具注册表 / Runner / 各业务 Agent"]
    L4B["第 4 层 · workflows 业务与数据图<br/>交互工作流（ask_user / ontology_update / sales_proposal）<br/>流水线图（feishu_doc_index / delete_old_trace）"]
    L3["第 3 层 · domains 核心业务领域<br/>knowledge（RAG 构树/切片/存储/检索）· memory（归档/提取/中间件/工具）· workflow_engine"]
    L2["第 2 层 · infra 外部系统适配器<br/>Nacos / LLM & Embedding / Feishu SDK / MinIO / OpenSandbox / GraphDB / Langfuse"]
    L1["第 1 层 · core 零依赖核心层<br/>Settings / JWT Security / Context / 跨层 Contracts（Agent & Card）/ Pure Utils"]
    EVAL["evals 独立评测子包<br/>数据集读取 / 实验编排 / 来源指标与 LLM-as-a-Judge 评分器"]

    L5 --> L4A
    L5 --> L4B
    L5 --> EVAL
    L4A --> L3
    L4B --> L3
    L4B --> L4A
    L3 --> L2
    L2 --> L1
    L4A --> L2
    L4A --> L1
    L3 --> L1
    EVAL --> L4A
```

---

## 技术栈全景

| 分类 | 核心组件 | 用途 |
| --- | --- | --- |
| **语言与工程工具** | Python `3.13.11`、`uv`、`Pydantic v2`、`pytest`、`Pyright` | 强类型异步工程栈与毫秒级依赖管理 |
| **Agent 与工作流引擎** | `LangGraph`、`LangGraph Server`、`LangChain`、`Deep Agents` | 状态图编排、Checkpointer TTL、多 Agent 协作、结构化输出 |
| **配置与治理中心** | `Nacos 3.2`（AI Registry） | 统一管理 AgentSpec、Prompt、Skill、MCP 与运行时配置 |
| **模型网关与推理** | `LiteLLM`、`OpenAI Compatible API`、`ReasoningChatModel` | 统一多模型路由、会话粘性、限流熔断与思维链提取 |
| **向量与混合检索** | `Milvus 3.0.2`（Standalone + Storage V3）、`langchain-milvus` | 知识库文档与原始消息存储、HNSW 稠密 + BM25 稀疏混合检索 |
| **本体与知识图谱** | `Ontotext GraphDB`（SPARQL 1.1） | 领域本体建模、推理、显式 Schema 注入与受审 SPARQL 更新 |
| **沙箱与对象存储** | `OpenSandbox 1.1`、`MinIO`（`aiobotocore`） | 用户级隔离代码/文件执行环境、产物直传与预签名分发 |
| **接入层与 IM** | `FastAPI`、`lark-oapi`（飞书官方 SDK） | 自定义 HTTP 路由、Webhook、飞书长连接消息与流式交互卡片 |
| **可观测与评测** | `Langfuse v4` | Trace 追踪、Prompt 管理、在线告警与数据集驱动的自动化回归评测 |

---

## 目录结构

```text
.
├── deploy/                              # 所有部署与基础设施配置（一键拉起本地全套环境）
│   ├── docker-compose.yml               # Langfuse / LiteLLM / Nacos / OpenSandbox / Milvus / GraphDB / MinIO
│   ├── docker-compose.neo4j.yml         # 可选：Neo4j 图数据库编排
│   ├── litellm-config.yaml              # LiteLLM 模型网关配置
│   ├── opensandbox_config.toml          # OpenSandbox 服务端配置
│   ├── milvus/                          # Milvus 重排扩展配置（user.yaml.example）
│   ├── nacos/                           # Nacos 插件配置
│   └── sandbox/                         # 用户沙箱 Dockerfile 与空白 /root/memory Wiki 模板
├── assets/                              # 非运行期资产（配置模板、Skills、本体与评测样例）
│   ├── nacos/                           # 待发布到 Nacos 的 AgentSpec 与系统指令模板
│   ├── skills/                          # Agent Skills 源码与打包产物
│   ├── ontology/demo.ttl                # 示例领域本体定义
│   └── fixtures/                        # 示例知识库文档、评测集 CSV 与业务线索样例
├── src/agent_project/
│   ├── core/                            # 【第1层】config/ · security/ · context.py · contracts/ · utils/
│   ├── infra/                           # 【第2层】nacos/ · llm/ · feishu/ · storage/ · sandbox/ · graphdb/ · observability/
│   ├── domains/                         # 【第3层】knowledge/feishu_doc/ · memory/ · workflow_engine/
│   ├── agents/                          # 【第4层】base/ · middlewares/ · tools/ · runner.py · 各业务 Agent 入口
│   ├── workflows/                       # 【第4层】interactive/（交互工作流）· pipelines/（数据与维护流水线）
│   ├── interfaces/                      # 【第5层】http/（FastAPI & Webhooks）· feishu/（消息与卡片回调）
│   └── evals/                           # 独立评测子包（dataset / experiment / evaluators）
├── tests/
│   ├── unit/                            # 离线单元测试（全量 Mock，无需外部服务，1000+ 用例）
│   ├── integration/                     # MinIO / OpenSandbox Deploy / Milvus 真实集成测试
│   └── benchmark/                       # Langfuse 数据集质量回归测试与阈值报告
├── langgraph.json                       # LangGraph Server 统一入口、Auth、HTTP 与 Checkpointer TTL 配置
├── pyproject.toml                       # 依赖声明与 uv_build 构建配置
└── Makefile                             # 常用开发、构建、容器与测试快捷命令
```

---

## 快速开始（5 分钟开箱运行）

### 1. 环境准备

- **Python** `3.13.11`
- **[uv](https://docs.astral.sh/uv/)**（推荐用于依赖与虚拟环境管理）
- **Docker** 与 **Docker Compose**

### 2. 克隆仓库并安装依赖

```bash
git clone https://github.com/songyipan/agent-project.git
cd agent-project
uv sync
```

### 3. 配置环境变量

```bash
# 1. 复制环境变量模板并按需填写 API Key、飞书、Nacos、Milvus、Langfuse 等配置
cp .env.example .env

# 2. （可选）如需启用 Milvus 模型重排，复制并填写重排凭据（已在 .gitignore 中忽略）
cp deploy/milvus/user.yaml.example deploy/milvus/user.yaml
```

### 4. 一键启动基础设施栈

```bash
# 启动全套基础设施（Langfuse / LiteLLM / Nacos / OpenSandbox / Milvus / GraphDB / MinIO）
make docker-recreate

# 或者仅启动 Milvus Standalone（含专用 etcd 与 MinIO）
docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait milvus
```

### 5. 启动 Agent 服务

```bash
# 开发模式（监听 0.0.0.0:80，单 worker 支持 10 并发任务）
make dev

# 调试模式（额外开放 5678 调试端口）
make debug
```

---

## 本地服务访问入口

启动基础设施与 Agent 服务后，可通过以下地址访问各组件控制台：

| 服务 | 访问地址 / 端点 | 说明 |
| --- | --- | --- |
| **Agent Server API** | `http://localhost` | LangGraph Server 运行入口与自定义 FastAPI 路由 |
| **LangSmith Studio** | `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:80` | 可视化调试所有注册的 Agent 与工作流图 |
| **Langfuse 管理后台** | `http://localhost:3000` | 全链路 Trace、Prompt 与 Benchmark 实验管理 |
| **LiteLLM 网关** | `http://localhost:4000/ui/`（API：`http://localhost:4000/v1`） | 模型统一代理、路由与用量观测（默认本地账号见 Compose） |
| **Nacos 控制台** | `http://localhost:8080/` | AgentSpec、Prompt、Skill 与 MCP 动态配置中心 |
| **OpenSandbox API** | `http://127.0.0.1:8090/docs` | 用户级隔离容器沙箱控制面 |
| **Shared MinIO** | 控制台 `http://localhost:9003` / API `http://localhost:9002` | 产物与用户文件共享对象存储 |
| **Milvus Standalone** | WebUI `http://127.0.0.1:9091/webui/` / gRPC `127.0.0.1:19530` | 文档知识库与原始消息混合检索（健康检查 `/healthz`） |
| **GraphDB Workbench** | `http://127.0.0.1:7200/` | 领域本体存储与 SPARQL 查询界面 |

---

## 基于本模板快速二次开发

本模板将公共底座与业务实现清晰隔离，扩展新业务只需按层新增模块：

1. **新增一个业务 Agent**
   - 在 `src/agent_project/agents/` 继承 `AgentFactory`，按需覆写 `get_business_middlewares()`、`get_response_format()` 或 `get_state_schema()`；
   - 在 `langgraph.json` 中注册图入口（如需作为子 Agent 委派，同步加入 `agents/base/agent_factory.py` 的 `_AGENT_FACTORIES`）；
   - 在 Nacos 发布对应的 `AgentSpec` 与系统提示词（参考 `assets/nacos/` 模板）。
2. **新增一个模型工具**
   - 在 `src/agent_project/agents/tools/` 实现异步 `@tool` 函数，并在 `agents/tools/__init__.py` 中注册，随后即可在 Nacos 中按需为任意 Agent 勾选启用。
3. **新增一个交互式工作流**
   - 在 `src/agent_project/workflows/interactive/<name>/` 编写 `state.py`、`nodes.py`、`graph.py`、`spec.py`；
   - 在 `domains/workflow_engine/registry.py` 注册 `WorkflowSpec`，并在 `langgraph.json` 暴露图入口，即可自动复用工作流锁、发卡去重、表单校验与状态查询。
4. **构建沙箱镜像与服务镜像**
   ```bash
   # 构建用户沙箱镜像（内置 Python / Node.js / uv / pnpm / MinIO 工具与 /root/memory 模板）
   docker build -t opensandbox-python-node:1.0 -f deploy/sandbox/Dockerfile .

   # 构建 Agent 服务镜像
   make build TAG=v1.0.0
   ```

---

## 测试与质量回归

```bash
# 运行全部离线单元测试（无需外部服务，1000+ 用例）
make test-units

# 运行 MinIO / OpenSandbox / Milvus 真实集成测试（需先启动对应容器服务）
MINIO_INTEGRATION=1 uv run pytest -q tests/integration/test_minio.py
MILVUS_INTEGRATION=1 uv run pytest -q tests/integration/test_feishu_doc_schema.py
make test-integrations

# 运行基于 Langfuse 数据集的自动化 Benchmark 质量回归
make test-benchmark DS=retrieve
```

---

## 安全与工程约定

- **凭据隔离**：`.env` 与 `deploy/milvus/user.yaml` 均已加入 `.gitignore`，严禁将真实密钥、Token 或生产数据提交到仓库。
- **身份可信边界**：所有用户身份统一来自 JWT 认证上下文（`agent_project.core.context.get_user_id`），沙箱卷、对象存储前缀与记忆查询强制按认证用户隔离，绝不信任模型参数传入的用户标识。
- **架构文档导航**：各层级与核心子模块均维护了对应的 `AGENTS.md`，便于团队成员与 AI 编程助手快速理解约束边界。
