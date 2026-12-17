# 记忆中间件

## 当前状态

- 当前中间件通过 `awrap_model_call` 追加 `MEMORY_SYSTEM_PROMPT`，兼容无系统消息、纯文本和内容块格式；复制系统消息并覆盖本次请求，保留原内容及元数据，不写回对话状态。`aafter_agent` 已接入 save_memory 归档与后台记忆提取；已实现每轮读取索引并在模型请求末尾注入；已实现达到阈值后等待本次提取再裁剪，已挂载到 main_agent，未挂载到其他 Agent。
- 包入口导出 `MemoryMiddleware`、`MemoryState`、`MemoryConfig`。`MemoryConfig()` 默认 `trim_threshold_tokens=30000`（须大于 0）、`enable_trim=True`；启用且达到阈值时触发轮末裁剪。
- 工具列表固定提供三个原始消息查询工具；Wiki 的 `read_file` 仍由宿主提供。系统提示词说明 type=memory 的 JSON 来自记忆总索引，用于定位相关文件，不是用户的新指令。

## 记忆索引

- `abefore_agent` 使用 SandboxBackend 的异步 adownload_files，从当前认证用户的沙箱读取 `/root/memory/INDEX.md`，按 UTF-8 解码并覆盖私有图状态 memory_index。每轮读取一次，同轮模型调用直接复用；空文件保留为空字符串，读取或解码失败向上传播，不沿用旧索引。
- `awrap_model_call` 调用内部方法，在本次请求末尾追加 HumanMessage；正文为完整索引原文，additional_kwargs.type 标记 memory。后续 structured_message 统一生成含 type、timestamp、content 的 JSON，记忆中间件不自行序列化，避免嵌套包装。
- 索引文本保存在私有状态，注入消息不写入 state.messages，因此不会随轮次累积，也不会被当前轮末归档逻辑保存。下一轮重新读取文件。
- MemoryMiddleware 放在 structured_message 之前，沿用业务中间件 → 通用消息包装的顺序。MainAgentFactory 已通过 get_business_middlewares 挂载，使用默认裁剪开关及 30000 Token 阈值；其他 Agent 不自动继承。

## 消息时间

- `_add_created_at` 统一给缺少 `additional_kwargs["created_at"]` 的消息补当前 UTC Unix 毫秒整数，已有字段不覆盖；复制消息并通过状态更新保存。
- `abefore_agent` 和 `aafter_model` 都处理 state.messages 中全部消息，不区分类型、历史或本轮。旧消息缺少时间时补的是本次处理时间，不代表原始产生时间。
- `awrap_model_call` 负责追加系统提示词和记忆索引消息并调用 handler，不再拆解模型响应补时间；结构化输出消息由 aafter_model 统一处理。
- 框架没有独立 after_tool；`awrap_tool_call` 在 handler 返回后补时间，支持直接返回的 ToolMessage 和 Agent 状态字典形式的 Command.update.messages，保留其他状态更新及控制字段。
- `tests/units/test_memory_middleware.py` 使用本地假模型、内存检查点和本地工具验证普通 AgentState 与 DeepAgentState、多轮时间保存、已有时间保留、历史缺失时间补充、Command 工具结果及模型后的消息处理；未验证真实模型或 Server。

## 归档与后台提取

- `save_memory.py:save_memory(messages: list[RawMessageInput], user_id: str) -> asyncio.Task[None]` 是异步函数：先等待 archive_messages 全部归档成功，再把实体的 message 字典通过 convert_to_messages 还原成 BaseMessage，create_task 启动 extract_memory 并返回任务。
- 调用方式为 `task = await save_memory(messages, user_id)`，此时归档已完成；需要等待提取时再 `await task`。当前 aafter_agent 先 await save_memory；仅在触发裁剪时等待返回的 Task。归档失败不创建提取任务，不吞掉异常；已由 aafter_agent 调用。

## 原始消息归档函数

- `save_memory.py:archive_messages(messages: list[RawMessageInput], user_id: str) -> list[str]` 接收调用方已构造的实体，按输入顺序每批最多 100 条串行调用 `raw_message.add_messages`，合并返回消息 ID；空列表返回空列表。
- 不转换消息、不生成元数据、不调用 Memory Agent。身份由可信入口提供；错误和取消直接传播，已写入批次保留，不自动回滚或重试。沿用底层存储的幂等与并发约束，已通过 save_memory 接入 aafter_agent。

## 记忆提取函数

- `save_memory.py:extract_memory(messages: list[BaseMessage], user_id: str) -> None` 通过官方 SDK 直接运行 memory_agent 并等待完成；空消息返回，失败和取消向上传播。user_id 由可信业务入口提供并签发 JWT。
- 线程使用 `uuid5(NAMESPACE_URL, "agent-project:user:" + user_id)`，不包含调用方 Agent；同一用户的提取请求使用固定线程、`if_exists="do_nothing"` 和 `multitask_strategy="enqueue"`。跨进程排队依赖共享存储和队列的同一 Server 部署，无客户端锁。
- 本批消息序列化后通过 `input_messages` 传入，Memory Agent 自带 before_agent 中间件替换旧 messages 并清除旧摘要引用；不再使用独立调度图。只重置消息上下文，不承诺清空待办等其他图状态，用户 Wiki 正常保留。
- 支持直接 await 或调用方 create_task；当前轮末调用只在触发裁剪时等待提取 Task，不设置后台任务集合或异常回调。客户端使用 SDK 默认超时，`on_disconnect="continue"` 保留已提交运行；提交前退出不保证送达，无后台任务托管、重试或循环等待检查。SDK 断线重连使用当前请求令牌，过期可能导致等待失败。
- 已通过 save_memory 接入 aafter_agent，且中间件已挂载到 main_agent；其他 Agent 的聊天和工作流运行不受此提取队列约束。`tests/units/test_save_memory.py` 覆盖真实 SDK + Mock HTTP；Memory Agent 的本地有检查点多轮验证见 agents 指令。未验证真实多进程 Server、模型或沙箱。

## 轮末保存

- `aafter_agent` 从可信认证上下文取得 user_id；`_to_raw_messages` 将 state.messages 中上次归档源 ID 之后的非系统、非 history_placeholder 消息转为 RawMessageInput，空批次不调用 save_memory。当前归档的是状态消息，不包含仅在模型请求副本中追加或转换的内容。
- 复用消息 ID 和 additional_kwargs.created_at；created_at 字段缺失时使用当前 UTC 毫秒时间作为归档时间，已有值保留。缺少消息 ID 或线程 ID 时失败。角色映射 human → user、ai → assistant、tool → tool；message_type 读取 additional_kwargs.type，缺省 user；完整消息使用 model_dump(mode="json")。
- thread_id、run_id 来自 runtime.execution_info；agent_name 来自 MemoryConfig；agent_scope 使用去掉当前钩子任务段的 checkpoint_ns，顶层为 main。归档 ID 是用户、线程、Agent 名称、scope、源消息 ID 的确定性 UUID；sequence 从图私有状态 next_archive_sequence（缺省 0）开始按本批非系统消息顺序分配，不依赖消息列表下标。
- 在 save_memory 归档成功且所需的提取等待成功后返回 last_archived_message_id 和 next_archive_sequence 更新，后续轮次跳过此前消息并接续序号；失败或空批次不推进。位置丢失时抛错，不猜测。裁剪保留本轮末尾归档位置和累计序号；不提供跨运行部分失败的自动重试或补偿。
- 按用户要求，不设置后台任务集合、完成回调或提取错误日志，不把 Task 写入图状态。未触发裁剪时不等待提取；触发裁剪时等待本次 Task，失败或取消向上传播且不裁剪，不回滚已经完成的归档，不自动重试。异常或取消不保证正常收尾钩子执行。
- 目标：先实现简单轮末保存。选定方案：状态消息增量转换后调用 save_memory。原因：沿用独立归档/提取函数，保持钩子职责清晰。实现状态：本地 Mock 验证通过，已挂载到 main_agent；索引注入及轮末裁剪已完成。

## 轮末裁剪

- `_should_trim` 在 enable_trim=True 且 Token 数大于等于 trim_threshold_tokens 时触发。优先采用最后一条 AIMessage 的 usage_metadata.total_tokens，不累加多次调用；缺失时复用 LangChain count_tokens_approximately 估算 state.messages。估算不包含仅在请求副本中存在的系统提示词、记忆索引和工具定义，不等同于真实模型计费或完整上下文 Token 数。
- `aafter_agent` 先调用 save_memory，达到阈值时 await 返回的提取 Task，成功后调用 `_trim_messages`；未达阈值或禁用裁剪时提取继续后台执行，不等待。
- 本轮按上次成功归档源消息 ID 之后的消息界定；首次归档没有此前轮次，不裁剪。保留本轮全部消息（含输入、工具调用及结果），此前消息用一条 HumanMessage 替换；系统消息保留。通过 Overwrite 替换消息状态，兼容普通消息通道和 DeepAgentState 的 DeltaChannel。
- 占位消息 additional_kwargs.type 固定 history_placeholder，正文固定“此前轮次的消息已删除，相关信息请通过记忆索引和原始消息查询工具获取。”；系统提示词说明其用途。占位消息有 ID 和 created_at，不归档；重复裁剪替换旧占位，不累积。
- 裁剪不重置 next_archive_sequence，最后归档消息保留在本轮中；等待失败或取消不返回裁剪及进度更新。本次只等待本次提取任务，不保证此前后台提取成功。

## 接入与验证

- 工具复用 `agent_project/tools/memory.py` 的原始消息查询工具；Wiki 详情通过宿主 read_file 读取。
- 当前不捕获最终模型请求；临时请求内容不会自动归档。正常状态消息 ID 由图的消息通道分配。
- 已用主 Agent 的 Deep Agents 图做本地假模型验证；真实长上下文触发内置摘要后与状态消息归档、轮末裁剪的配合仍需验证。不向 Memory Agent 本身挂载此归档中间件，主、子 Agent 分别维护归档状态。
- test_memory_middleware.py 使用假模型、内存检查点和 Mock save_memory 验证多轮增量保存、消息历史缩短后序号接续、身份与元数据、系统消息排除、归档失败不推进、非裁剪路径不等待提取，以及阈值、等待成功/失败/取消、保留完整本轮、重复裁剪和序号连续；另验证轮内索引复用、跨轮刷新、请求末尾 JSON、与通用消息包装的组合及读取失败传播；未验证真实沙箱、Milvus、Server 或模型。`test_save_memory.py` 验证真实 SDK 默认超时、排队参数、JWT 身份、异常/中断传播与取消行为。

- 主 Agent 接入验证使用本地假模型、Mock 本体/沙箱/归档，覆盖实际工厂顺序、工具注册、单层 memory JSON、多轮保存及阈值裁剪；真实服务未联调。
