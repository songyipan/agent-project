# 普通 LangGraph 图

## 职责与入口

- 本目录保存直接使用 LangGraph 状态、节点和边构建的普通图，不存放通过 LangChain `create_agent` 或 Deep Agents `create_deep_agent` 创建的 Agent 图；Agent 组装放在 `agents`。
- 普通图可用于后台任务或其他确定流程，不要求具备 cron 调度。每个模块明确自身状态、节点和图导出。
- `workflow` 保存统一 `WorkflowSpec`、注册表及 SDK 执行入口，目前注册 `ontology_update`、`ask_user` 和 `sales_proposal`。对外入口校验后，以共享身份创建独立线程并安排本地后台任务，返回 thread_id；内部启动/恢复共用 runs.wait 等待一轮中断或结束并取得输出，不维护任务集合、完成回调或日志。中断卡片已通过 Card 与 append_interaction 发送或复用原卡片；提供 resume_workflow 接收飞书事件、内部调用 Spec 转为 SDK Command，默认在原线程安排后台恢复，卡片入口传 wait=True 等待本轮完成；执行层将启动及完整初始输入、异常和完成状态写入共享 Store，中断由具体图记录，独立待办记录保留 TODO，已提供 get_workflow_status 按线程查询记录文本；启动时通过 get_title_and_description 和 get_related_open_ids 契约根据完整输入生成标题/描述及用户关联，写入线程元数据，list_workflows 使用共享身份按关联用户和创建时间倒序分页查询基本信息，卡片回调已由 event/card 按线程持锁核验并等待恢复完成；中断发卡标记按 interrupt_id 保存到 Store，部分恢复不重发剩余卡片；不使用 Webhook，不提供进程重启恢复，不是新增 Server 图入口。各工作流通过自己的 spec.py 提供校验、中断到卡片配置及飞书事件到 SDK 恢复命令的转换能力，名称由注册表键统一维护；公共 `WorkflowCardConfig` 包含接收人、状态栏文案、正文和交互配置，执行入口调用配置生成并追加交互区；复用卡片须由调用方保证接收人正确并交出更新权。
- `ask_user/graph.py:factory_with_trace` 以 `ask_user` 注册，图仅一个 ask_user 中断节点；支持多字段表单、强制允许自定义的单选或二元审批，恢复后记录决断并在后台通知当前用户 main_agent，节点不等待 Agent 执行。身份、输入、通知及验证边界见 `ask_user/AGENTS.md`；无需启动前二次确认，交互方式选择规则维护于 workflow Skill。
- 当前 `delete_old_trace.py:graph` 使用 `StateGraph` 导出 START → delete_old_trace → END，在 `langgraph.json` 以 `delete_old_trace` 注册，入口为 `agent_project.graphs.delete_old_trace:graph`。节点调用 `utils/cleanup_expired_traces.py`，状态返回 `submitted_count`。
- `feishu_doc_index/graph.py:factory_with_trace` 在 `langgraph.json` 以 `feishu_doc_index` 注册；每次工厂调用创建独立的目录迭代器，分批扇出到单文档子图，完成版本比较、构树、加载、切片、写入和旧版本实体清理。统计、错误边界和当前流程限制见 `feishu_doc_index/AGENTS.md`。
- `ontology_update/graph.py:factory_with_trace` 以 `ontology_update` 注册，复用 Langfuse 追踪包装；先初始化发起人、FDE 和主管的飞书用户信息，再按 FDE、主管的顺序审核，中断携带三人的资料；默认均需布尔值 true 通过，启用 `skip_self_review` 时仅跳过与发起人相同的审核步骤，完成后异步执行 SPARQL 更新；审核及更新逻辑不依赖 AI，审核结果通过本进程后台任务调用 send_agent_message/main_agent 通知，审核节点不等待发送完成，通知异常记录日志且不阻止后续流程，FDE 结果发给申请人，主管结果发给 FDE 和申请人，同一次结果按 OpenID 去重。输入、中断载荷、拒绝行为和本地验证见 `ontology_update/AGENTS.md`；通过 workflow 执行入口可发送审核卡片，直接调用 Server 图不会发送审核交互卡片，但仍发送审核结果通知；审核身份核验和回调恢复已由 event/card 接入，真实链路待联调。

工作流另提供 `workflow/service.py:record_workflow_status`，通过 SDK 向共享 Store 的 `("shared_workflow",)` namespace 追加自然语言过程记录，以 thread_id 为 key；省略 ID 时从图执行上下文读取。函数已接入启动、恢复共用的执行逻辑，记录启动及完整初始输入、异常及完成结果；本体更新图审核节点负责记录等待审核及通过/拒绝结果、审核人姓名及 OpenID，独立待办记录尚未接入；同一线程要求串行调用，细节见 `workflow/AGENTS.md`。

## 当前清理图的删除范围与计数

- 保留天数来自 `LANGFUSE_TRACE_RETENTION_DAYS`；缺失或不大于零时使用 30 天，不能解释为关闭清理。
- 截止时间使用 UTC。查询 root observations，按截止时间收集 trace_id，先收集后删除，避免删除影响后续分页。
- 最多读取 10 页，每页 50 条，去重后每批最多 50 个 trace_id 提交；单次最多提交 500 个 trace 的删除请求。
- 返回值是已提交删除请求的 trace 数量，不是确认从存储移除的数量；Langfuse 异步执行删除。
- 当前按配置对应的 Langfuse 项目查询，没有按单个用户或会话过滤；不能将它描述为用户级清理。
- 服务错误向调用方传播，不把清理失败记录为零并伪装成功。

## 扩展、调度与修改

- 本目录提供可被外部调度的图，不在模块导入时创建 cron，也不自动注册运行频率。
- 新增普通图时定义独立的状态、节点和图导出；只有需要作为服务入口时才注册 `langgraph.json`。导入只完成定义和编译，不执行任务副作用。
- 调整模块名称、导出或目录时同步服务入口和所有引用；不要将 LangGraph 调度 API 的 `crons:*` 权限名称随目录更名一起替换。
- 调整保留期、分页、删除范围或上限时同步本文件、公共清理函数和配置说明。

## 验证方式

当前没有专门的清理测试。可用替代客户端验证 UTC 截止时间、分页上限、去重、批次和异常传播；真实调用会删除数据，应使用隔离测试项目与可删除 fixture。不要为了检查图能否加载就直接调用节点，也不要把提交成功称为异步删除完成。飞书索引图的验证边界见其下级指令，不能用清理图的检查代替。

- sales_proposal/graph.py:factory_with_trace 已注册为销售报价服务图；四个节点各用一个模块，信息补全 Agent 使用持久化子图，按实际接收人动态扇出表单并收齐答复；产物缺口退回补全，PDF 成功生成后通知双方 main_agent，执行异常沿用公共执行层记录与传播逻辑，不进行最终审批。人员配置、状态与通知边界见 sales_proposal/AGENTS.md；通用执行层发送信息表单，结果通知为进程内后台任务。
