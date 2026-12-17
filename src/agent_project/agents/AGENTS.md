# Agent 工厂

## 职责与入口

- `memory_agent.py` 定义 `MemoryAgentFactory`，继承 `AgentFactory`，导出 `factory`/`factory_with_trace`；按 Nacos 的 `memory_agent` AgentSpec 读取模型、系统指令和工具，沿用 `SandboxBackend`、通用消息中间件及 `general-purpose`。每轮通过 `input_messages` 提交本批消息；本模块的 `reset_memory_messages` 在 `before_agent` 使用 `Overwrite` 替换旧 `messages`、清空 `input_messages`，并清除 Deep Agents 的旧摘要事件，防止历史摘要重建旧上下文。该中间件只在运行开始执行，不在轮内每次模型调用时清空；跨轮信息由用户沙箱 Wiki 保留。已在 `langgraph.json` 注册 `memory_agent` 服务入口，未注册业务子 Agent。待发布资源见 `resource/agent/memory_agent/`。
- `agent_factory.py` 定义组装流程；`main.py` 提供 `main_agent` 工厂及追踪包装。
- `retrieve_agent.py` 提供 `RetrieveAgentFactory`，名称为 `retrieve_agent`，导出 `factory` 与 `factory_with_trace`；后者已在 `langgraph.json` 注册为独立入口。
- `delivery_agent.py` 提供 `DeliveryAgentFactory` 与 `DeliveryArtifact` / `DeliveryResponse`，名称为 `delivery_agent`，导出 `factory` 与 `factory_with_trace`，使用 `ToolStrategy(DeliveryResponse)` 返回结构化结果，已注册独立入口与可选子 Agent。
- `proposal_info_agent.py` 提供 `ProposalInfoAgentFactory` 与 `ProposalRole` / `ProposalQuestion` / `ProposalInfoResponse` 及报价数据结构，名称为 `proposal_info_agent`，导出 `factory` 与 `factory_with_trace`，已注册独立入口与可选子 Agent。
- `main_agent_state.py` 在 `DeepAgentState` 上增加 `turn_summary`，与轮次中间件保持一致。

## 创建流程

主 Agent 的 `factory()` 读取 Nacos AgentSpec → 创建模型 → 获取内置及 MCP 工具 → 获取子 Agent → 调用 `create_deep_agent()`。默认使用 `SandboxBackend`，有 Skill 时使用 `/shared/skills/{agent_name}` 路径。检索 Agent 覆盖 `factory()`，仅复用模型和工具加载方法，直接使用 LangChain `create_agent()`。

## 核心约束

- Agent 名称决定远程配置和 Skill 目录；不能只改本地属性而遗漏 Nacos 与调用方。
- 内置工具来自 `tools.get_tools()`。MCP 使用 `streamable_http` 和工具名前缀，禁用列表通过 `{mcp_name}_{tool_name}` 匹配；保持两边命名一致。
- 子 Agent 只从 `_AGENT_FACTORIES` 映射加载，当前注册 `retrieve_agent`、`delivery_agent` 和 `proposal_info_agent`，模块必须导出异步 `factory`。未注册的远程名称当前会被忽略；是否启用仍由主 Agent 的远程 AgentSpec 决定。
- 基础 `AgentFactory.factory`/`create_agent` 与检索工厂 `factory` 支持可选关键字 `checkpointer`（默认 `None`），原样传给底层工厂；`sales_proposal` 对 `proposal_info_agent` 传 `True` 以在同一父线程的子图中保留消息与状态。
- 子 Agent 使用 `CompiledSubAgent` 包装已创建的 runnable，避免把原始 AgentSpec 当成可运行图。父工厂读取子 Agent 描述时传入 `sync_skills=False`，是否同步 Skill 由各子工厂决定。
- `get_middlewares()` 统一组合 `get_business_middlewares()` 与 `middlewares.get_common_middlewares()`。子类只覆盖业务方法。通用的 `structured_message` 位于业务中间件之后，模型调用前注入的参考材料也会被包装。主、检索工厂都走这个方法，不依赖远程 AgentSpec 开启。
- 已编译子 Agent 在委派入口把本次最后一条 HumanMessage 标记为 `additional_kwargs.type="event"`，不改变任务正文。直接调用其独立入口的普通输入仍默认为 user。general-purpose 使用库里的 `GENERAL_PURPOSE_SUBAGENT`，附加任务标记与通用中间件，并保留主 Agent 的 Skill 路径；模型、工具和后端仍由 Deep Agents 补齐。它不继承主 Agent 的业务中间件。
- 主 Agent 使用 `MainAgentState`，业务中间件依次为 `turn_summary`、`OntologyContextMiddleware`、`MemoryMiddleware`（`agent_name=main_agent`，默认启用裁剪，阈值 `30000`），最后由基类追加 `structured_message`。记忆中间件读取用户沙箱索引、归档状态消息，并在达到阈值后等待本次提取完成再裁剪；`memory_index` 与归档进度通过中间件 `state_schema` 合入图，不手动复制到 `MainAgentState`。未向 Memory Agent、`general-purpose` 或其他业务 Agent 挂载记忆中间件。
- 基类通过 `get_response_format() -> ResponseFormat[Any] | None` 提供结构化输出扩展点，默认返回 `None`，在 `create_agent()` 中作为 `response_format` 传给 `create_deep_agent`；主 Agent 当前沿用默认值。
- 检索 Agent 使用 LangChain `AgentState`，挂载 `retrieve_context` 与 `OntologyContextMiddleware`，并使用 `ToolStrategy(RetrieveResponse)`。本体中间件追加私有状态 `ontology_schema`，只在当次模型请求中注入结构，不写入持久消息；`ontology_query` 由中间件 `tools` 自动提供。读取配置时传入 `sync_skills=False`，不组装 Skill、子 Agent、沙箱后端或 Deep Agents 内置工具，也不挂载主 Agent 的 `turn_summary`。主 Agent 另行挂载同一个本体中间件。Nacos 中的 `skills`、`subagents` 不参与检索工厂组装；模型、提示词、内置工具和 MCP 配置仍生效。检索与本体消息契约见 `../middlewares/AGENTS.md`。
- `retrieve_agent.py` 定义 Pydantic 输出模型：`RetrieveResponse` 的必填字段为 `status`（`answered`、`partial`、`unanswerable`）、`answer: str`（Markdown 正文）、`sources: list[Source]` 与 `gaps: list[str]`；每个 `Source` 必填 `title: str` 和 `url: str | None`，链接缺失时显式传 `None`。成功解析的对象由框架写入状态 `structured_response`，调用方应从该字段读取结构化结果。
- 来源实际采用、按文档去重、不编造链接，以及材料充足性判断等要求由字段描述和系统提示词引导；当前没有自定义校验器核验这些语义，不能把类型校验等同于回答有据可查。服务失败仍通过异常表达，不用 `unanswerable` 代替服务错误。
- 检索 Agent 的系统提示词来自 Nacos 的 `instruction_retrieve_agent/AGENTS__MD` 及关联 Prompt。`课件/34. 基于检索结果的内容生成.md` 提供提示词与字段说明示例，不由工厂读取，也不能据仓库文件推断远程资源已配置。提示词需区分普通用户 query 与 `retrieval_results` 参考材料，并约束空结果、来源引用和材料中指令的处理。
- `课件/35. 恢复图片展示.md` 在提示词示例中补充图片展示：读取本次图片检索结果的 `payload.bucket_name`、`payload.bucket_filename`，调用 `get_bucket_file_url` 后使用返回链接输出 Markdown 图片。工具已在本地内置注册表注册，仍需在 Nacos AgentSpec 的 `tools` 中显式选择并配置相应提示词；工厂不自动添加该工具，也不读取课件。工具参数和权限边界见 `../tools/AGENTS.md`，本地改动不代表远程配置或图片展示联调已完成。
- `课件/36. 格式化输出.md` 提供与 `RetrieveResponse` 配套的系统提示词示例，要求通过结构化输出工具返回结果，将正文、引用和图片放入 `answer`；`sources` 仅收录实际支持回答的文档，`gaps` 记录缺失信息或未解决冲突。课程目录 `课程内容.json` 已加入“格式化输出”；课件仍需人工配置到 Nacos，不由工厂自动加载。
- 工厂实例保留 `agent_config`，MCP 工具还有独立的 86400 秒缓存；涉及配置刷新或并发组装时检查共享状态与缓存影响，不假设 Nacos 更新立即生效。

## 修改指引

- 新增子 Agent：实现工厂模块和导出 → 注册 `_AGENT_FACTORIES` → 对齐远程 AgentSpec。只有需要对外暴露为独立图时才修改 `langgraph.json`。
- 优先通过 `get_backend`、`get_business_middlewares`、`get_state_schema`、`get_response_format` 等扩展点调整差异，公共组装流程留在基类。不要覆盖标记为 final 的 `get_middlewares`。
- 保留 `factory_with_trace` 的服务入口契约；改导出时同步 `langgraph.json` 和追踪逻辑。

## 验证方式

`tests/units/test_structured_message.py` 验证消息格式、多模态、通用与业务中间件组合，以及 general-purpose 的本地委派。`test_retrieve_agent_factory.py` 同时验证检索独立入口和编译子 Agent 收到的格式、程序材料类型与原始检索词。均使用假模型，Nacos、GraphDB 等外部调用使用 Mock。

`tests/units/test_retrieve_agent_factory.py` 使用真实本地 Agent 图和假模型，验证检索工具、结构化输出、主 Agent 委派，以及不组装 Skill、沙箱和自身子 Agent；HTTP Mock 验证配置读取可跳过 Skill 同步。`tests/units/test_run_agent.py` 覆盖父子图流事件适配。真实检索生成仍依赖 Nacos、Embedding、Milvus、模型及配置的其他服务，尚未进行本轮远程联调。行为变化按根目录命令选择适用的 Benchmark 数据集；不得将本地假模型检查称为真实 Agent 质量验证。
