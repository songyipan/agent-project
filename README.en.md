<div align="center">

# Agent-Project · Enterprise Out-of-the-Box AI Agent Project Template

**A Production-Grade, Multi-Agent Architecture & Ready-to-Ship Boilerplate for Enterprise AI Applications**

[![Python](https://img.shields.io/badge/Python-3.13.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Server-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![DeepAgents](https://img.shields.io/badge/DeepAgents-Multi--Agent-4F46E5)](https://github.com/langchain-ai/deepagents)
[![Milvus](https://img.shields.io/badge/Milvus-3.0.2_Hybrid_RAG-00A1EA)](https://milvus.io/)
[![Nacos](https://img.shields.io/badge/Nacos-3.2_AI_Registry-2B6CB0)](https://nacos.io/)
[![Langfuse](https://img.shields.io/badge/Langfuse-v4_Observability-000000)](https://langfuse.com/)
[![uv](https://img.shields.io/badge/uv-Package_Manager-DE5FE9)](https://docs.astral.sh/uv/)

[简体中文](./README.md) | **English**

</div>

---

## Overview

**Agent-Project** is a production-ready, **enterprise-grade AI Agent project template and reference architecture**. Designed far beyond toy demos, it provides a complete, batteries-included engineering foundation out of the box: a **strict 5-layer modular monolith architecture**, **multi-agent orchestration with centralized dynamic governance**, a **hierarchical long-term memory system**, **structured hybrid RAG + semantic ontology reasoning**, **non-blocking Human-in-the-Loop (HITL) workflows**, **per-user container sandboxes**, **enterprise IM streaming integration**, and **automated benchmark evaluation**.

Whether you are building an enterprise sales copilot, internal operations assistant, knowledge retrieval platform, or complex approval automation, you can clone this template, configure your environment, and ship production agents immediately.

---

## Out-of-the-Box Capabilities

| Capability | Highlights |
| --- | --- |
| **5-Layer Modular Architecture** | Strict unidirectional dependency flow (`interfaces → agents / workflows → domains → infra → core`). Shared contracts live in `core/contracts`, eliminating reverse coupling and bloated `utils` while remaining ready to split into microservices later. |
| **Multi-Agent Orchestration & Governance** | Built on **LangGraph Server + Deep Agents**, backed by **Nacos AI Registry** for dynamic management of `AgentSpec`, prompts, skills, MCP servers, and sandbox configs — supporting parent/sub-agent delegation and structured outputs. |
| **Production Hierarchical Memory** | Incrementally archives raw messages to **Milvus Storage V3**; asynchronously runs a per-user serialized `memory_agent` queue to maintain a 3-tier Markdown Wiki (`scenarios` / `user` / `experience`) inside user sandboxes; automatically trims context upon reaching token thresholds with placeholder recovery. |
| **Agentic Hybrid RAG & Ontology** | Tree-structured document parsing with parent/child references and incremental version indexing; **Milvus 3.0 Dense + BM25 Sparse hybrid search & reranking**; **GraphDB (SPARQL)** integration for live explicit ontology schema injection and semantic queries. |
| **Non-Blocking HITL Workflows** | Reusable workflow engine featuring per-thread execution locks, persistent `interrupt_id` card deduplication, status history, and paginated listing — supporting approvals, single-select, and multi-field forms with async agent callbacks upon completion. |
| **Isolated Sandboxes & Delivery** | **OpenSandbox** per-user persistent private volumes + read-only shared skill volumes; direct in-sandbox artifact uploads to **MinIO** with pre-signed URLs and strict tenant isolation. |
| **Enterprise IM Streaming UX** | Built-in Feishu WebSocket long-connection listener, multimodal attachment staging to user sandboxes, unified parent/sub-agent stream snapshots, 200ms coalesced Markdown streaming cards, and interactive form callbacks. |
| **Observability & Eval Regression** | **LiteLLM** unified model gateway + **Langfuse v4** end-to-end tracing, signed alert webhooks, and a dataset-driven benchmark runner with per-metric threshold gating. |

---

## Layered Architecture

The codebase enforces a **clean 5-layer unidirectional architecture** where lower layers carry zero business or framework lock-in:

```mermaid
flowchart TD
    L5["Layer 5 · interfaces (Inbound Adapters)<br/>FastAPI Webhooks / Feishu WebSocket Events & Interactive Card Callbacks"]
    L4A["Layer 4 · agents (Orchestration & Runtime)<br/>AgentFactory / Middlewares / Tool Registry / Runner / Domain Agents"]
    L4B["Layer 4 · workflows (LangGraph StateGraphs)<br/>Interactive Workflows (ask_user / ontology_update / sales_proposal)<br/>Background Pipelines (feishu_doc_index / delete_old_trace)"]
    L3["Layer 3 · domains (Core Business Capabilities)<br/>knowledge (RAG Tree/Split/Store/Retrieve) · memory (Archive/Extract/Middleware/Tools) · workflow_engine"]
    L2["Layer 2 · infra (External System Adapters)<br/>Nacos / LLM & Embedding / Feishu SDK / MinIO / OpenSandbox / GraphDB / Langfuse"]
    L1["Layer 1 · core (Zero-Dependency Kernel)<br/>Settings / JWT Security / Request Context / Shared Contracts (Agent & Card) / Pure Utils"]
    EVAL["evals (Isolated Evaluation Suite)<br/>Dataset Loader / Experiment Runner / Retrieval & LLM-as-a-Judge Evaluators"]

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

## Tech Stack

| Layer | Technologies | Purpose |
| --- | --- | --- |
| **Runtime & Tooling** | Python `3.13.11`, `uv`, `Pydantic v2`, `pytest`, `Pyright` | Strongly typed async stack with fast, deterministic dependency resolution |
| **Agent Orchestration** | `LangGraph`, `LangGraph Server`, `LangChain`, `Deep Agents` | Stateful graphs, checkpointer TTL, multi-agent delegation, structured outputs |
| **Dynamic Governance** | `Nacos 3.2` (AI Registry) | Centralized versioning & hot-loading of AgentSpecs, prompts, skills, and MCP configs |
| **Model Gateway** | `LiteLLM`, OpenAI-Compatible APIs, `ReasoningChatModel` | Multi-provider routing, session stickiness, fallback/circuit-breaking, reasoning extraction |
| **Hybrid Vector Store** | `Milvus 3.0.2` (Standalone + Storage V3), `langchain-milvus` | Enterprise document chunks & raw message archive with Dense + BM25 RRF hybrid search |
| **Semantic Knowledge Graph** | `Ontotext GraphDB` (SPARQL 1.1) | Domain ontology modeling, reasoning, schema context injection, and audited updates |
| **Sandbox & Object Storage** | `OpenSandbox 1.1`, `MinIO` (`aiobotocore`) | Per-user isolated execution containers, direct artifact deployment, pre-signed links |
| **API & IM Channels** | `FastAPI`, `lark-oapi` (Official Feishu SDK) | Custom HTTP routes, signed webhooks, WebSocket listeners, streaming interactive cards |
| **Observability & Evals** | `Langfuse v4` | Distributed tracing, prompt registry, alert pipelines, and automated regression suites |

---

## Project Structure

```text
.
├── deploy/                              # One-command local infrastructure & container configs
│   ├── docker-compose.yml               # Langfuse / LiteLLM / Nacos / OpenSandbox / Milvus / GraphDB / MinIO
│   ├── docker-compose.neo4j.yml         # Optional: Neo4j enterprise compose stack
│   ├── litellm-config.yaml              # LiteLLM gateway configuration
│   ├── opensandbox_config.toml          # OpenSandbox server configuration
│   ├── milvus/                          # Milvus rerank config template (user.yaml.example)
│   ├── nacos/                           # Nacos plugin states
│   └── sandbox/                         # User sandbox Dockerfile & blank /root/memory Wiki template
├── assets/                              # Non-runtime business assets & templates
│   ├── nacos/                           # AgentSpec & prompt templates ready to publish to Nacos
│   ├── skills/                          # Agent Skill source files & packaged bundle
│   ├── ontology/demo.ttl                # Sample RDF/OWL ontology definition
│   └── fixtures/                        # Sample enterprise docs, eval CSVs & business leads
├── src/agent_project/
│   ├── core/                            # [L1] config/ · security/ · context.py · contracts/ · utils/
│   ├── infra/                           # [L2] nacos/ · llm/ · feishu/ · storage/ · sandbox/ · graphdb/ · observability/
│   ├── domains/                         # [L3] knowledge/feishu_doc/ · memory/ · workflow_engine/
│   ├── agents/                          # [L4] base/ · middlewares/ · tools/ · runner.py · domain agents
│   ├── workflows/                       # [L4] interactive/ (HITL workflows) · pipelines/ (indexing & maintenance)
│   ├── interfaces/                      # [L5] http/ (FastAPI & Webhooks) · feishu/ (IM message & card handlers)
│   └── evals/                           # Isolated evaluation package (dataset / experiment / evaluators)
├── tests/
│   ├── unit/                            # Offline mocked unit test suite (1,000+ tests, zero external deps)
│   ├── integration/                     # Live MinIO, OpenSandbox Deploy & Milvus integration tests
│   └── benchmark/                       # Langfuse dataset regression suite with per-metric thresholds
├── langgraph.json                       # LangGraph Server graphs, auth, HTTP app & checkpointer TTL config
├── pyproject.toml                       # Dependencies & uv_build packaging config
└── Makefile                             # Developer shortcuts for run, build, compose & tests
```

---

## Quick Start (Up and Running in 5 Minutes)

### 1. Prerequisites

- **Python** `3.13.11`
- **[uv](https://docs.astral.sh/uv/)** package manager
- **Docker** & **Docker Compose**

### 2. Clone & Install

```bash
git clone https://github.com/songyipan/agent-project.git
cd agent-project
uv sync
```

### 3. Configure Environment

```bash
# 1. Copy the environment template and fill in your LLM, Nacos, Feishu, Milvus, and Langfuse settings
cp .env.example .env

# 2. (Optional) Configure Milvus rerank credentials (ignored by git)
cp deploy/milvus/user.yaml.example deploy/milvus/user.yaml
```

### 4. Launch Local Infrastructure

```bash
# Start the full stack (Langfuse, LiteLLM, Nacos, OpenSandbox, Milvus, GraphDB, MinIO)
make docker-recreate

# Or start Milvus Standalone only (with dedicated etcd & MinIO)
docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait milvus
```

### 5. Start the Agent Server

```bash
# Development server (0.0.0.0:80, 10 concurrent jobs per worker)
make dev

# Debug server (exposes debug port 5678)
make debug
```

---

## Local Service Endpoints

| Service | Endpoint / Console | Notes |
| --- | --- | --- |
| **Agent Server API** | `http://localhost` | LangGraph Server endpoints & mounted FastAPI app |
| **LangSmith Studio** | `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:80` | Interactive graph inspection & live debugging |
| **Langfuse UI** | `http://localhost:3000` | Traces, prompts, datasets & benchmark runs |
| **LiteLLM Gateway** | `http://localhost:4000/ui/` (API: `http://localhost:4000/v1`) | Unified model proxy, routing & spend tracking |
| **Nacos Console** | `http://localhost:8080/` | Dynamic AgentSpec, Prompt, Skill & MCP registry |
| **OpenSandbox API** | `http://127.0.0.1:8090/docs` | Per-user isolated container sandbox service |
| **Shared MinIO** | Console `http://localhost:9003` / API `http://localhost:9002` | Shared object storage for artifacts & uploads |
| **Milvus Standalone** | WebUI `http://127.0.0.1:9091/webui/` / gRPC `127.0.0.1:19530` | Hybrid search & raw message store (`/healthz` check) |
| **GraphDB Workbench** | `http://127.0.0.1:7200/` | Ontology repository & SPARQL workbench |

---

## Extending the Template

Built for clean customization without touching the core framework:

1. **Add a New Agent**
   - Subclass `AgentFactory` under `src/agent_project/agents/` and override `get_business_middlewares()`, `get_response_format()`, or `get_state_schema()`.
   - Register the graph entrypoint in `langgraph.json` (and add to `_AGENT_FACTORIES` in `agents/base/agent_factory.py` if delegatable as a sub-agent).
   - Publish its `AgentSpec` and system prompt to Nacos (see `assets/nacos/` for examples).
2. **Add a New Tool**
   - Implement an async `@tool` under `src/agent_project/agents/tools/` and register it in `agents/tools/__init__.py`. Enable it per agent dynamically via Nacos.
3. **Add a New HITL Workflow**
   - Create `state.py`, `nodes.py`, `graph.py`, and `spec.py` under `src/agent_project/workflows/interactive/<name>/`.
   - Register the `WorkflowSpec` in `domains/workflow_engine/registry.py` and expose it in `langgraph.json` to inherit execution locks, card deduplication, form validation, and status tracking automatically.
4. **Build Container Images**
   ```bash
   # Build user sandbox image (Python, Node.js, uv, pnpm, MinIO helper & /root/memory template)
   docker build -t opensandbox-python-node:1.0 -f deploy/sandbox/Dockerfile .

   # Build Agent Server production image
   make build TAG=v1.0.0
   ```

---

## Testing & Evaluation

```bash
# Run the full offline unit test suite (1,000+ tests, zero external services required)
make test-units

# Run live integration tests (requires running MinIO / OpenSandbox / Milvus)
MINIO_INTEGRATION=1 uv run pytest -q tests/integration/test_minio.py
MILVUS_INTEGRATION=1 uv run pytest -q tests/integration/test_feishu_doc_schema.py
make test-integrations

# Run automated Langfuse benchmark regression
make test-benchmark DS=retrieve
```

---

## Security & Engineering Conventions

- **Secret Hygiene**: `.env` and `deploy/milvus/user.yaml` are gitignored; never commit live credentials or tokens.
- **Trusted Identity Boundary**: User identity is always resolved from verified JWT auth context (`agent_project.core.context.get_user_id`). Sandbox volumes, storage prefixes, and memory queries strictly isolate tenants and never trust model-supplied user IDs.
- **Module-Level `AGENTS.md`**: Key layers and subsystems include concise `AGENTS.md` specs to guide both human engineers and coding agents.
