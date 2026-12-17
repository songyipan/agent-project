# Agent 远程配置资源

- 本目录保存准备手工配置到 Nacos 的 AgentSpec JSON 和系统指令文本，不由服务启动自动读取或发布。编辑资源不等于远程已生效。
- `delivery_agent/config.json` 为严格 JSON，AgentSpec 名称为 delivery_agent；`mcps` 是远程 MCP 名称数组，读取时先由 get_mcps 转成配置映射再校验 AgentSpec，不直接把原始数组传给本地模型校验。
- `delivery_agent/AGNETS.md` 按用户指定的文件名保留，是待发布的 Agent 系统提示词，不是仓库局部开发指令。其内容应配置到 Nacos 的 `instruction_delivery_agent/AGENTS__MD` 指令资源；不能将 AGNETS 拼写用于远程资源类型。
- delivery_agent 的 config.json 省略 model.name，沿用 OPENAI_DEFAULT_MODEL；若远程需要专用模型，应填写实际可用的模型名称。配置仅启用 get_current_time 和 deploy；信息缺失由结构化结果返回调用方，不向用户提问或发起业务流程。
- delivery_agent 的 skills 仅配置 `sales-proposal`：将 `resource/sales-proposal.zip` 专用包发布为同名资源并使用 production 标签；实际名称不同时需同步修改数组。该包只含销售报价 Skill，不使用包含其他 Skill 的总包。link_prompts 按用户配置引用 sandbox 和 special-dir，需在 Nacos 提供相应资源。
- 发布到 delivery_agent AgentSpec 的 production 版本，主 Agent 委派还需在其远程 subagents 中加入 delivery_agent。subagents 空数组表示不配置额外编译子 Agent，基础工厂仍会提供 general-purpose。
- delivery_agent 的结构化输出由代码 `ToolStrategy(DeliveryResponse)` 提供；提示词要求通过该工具返回 status、answer、artifacts、gaps。产物包含 name、sandbox_path、url、version，后两项可为 null。不要在 config.json 的 tools 中加入 DeliveryResponse，也不要把普通正文 JSON 当作状态中的 structured_response。
- 检查 JSON 语法、经 MCP 名称转换后的 AgentSpec 校验、工具注册名、Skill 包内容及提示词行为与源码一致性；不读取或保存真实密钥，不因本地校验通过声称 Nacos、飞书或部署已联调。
- `proposal_info_agent/config.json` 和 `proposal_info_agent/AGENTS.md` 是报价信息补全 Agent 的待发布资源，系统指令对应 instruction_proposal_info_agent/AGENTS__MD。配置 get_current_time 与 retrieve_agent，skills/mcps 为空；沿用 sandbox、special-dir 关联 Prompt。提示词说明输入材料、检索及并发委派、矛盾分析和灵活提问；固定目标是产出完整报价 JSON，输出 ProposalInfoResponse 的 proposal、information 与 questions；proposal 的全部字段及嵌套结构由结构化工具声明，中间态允许 null，最终不得缺失；information 保存依据说明，每题包含销售负责人/销售主管 role、question、reason 和 FormField 列表 fields，不要求与报价字段一一对应。具体人员由后续节点映射。Agent 模型定义在 agents/proposal_info_agent.py；子目录 AGENTS.md 是 Nacos 系统提示词，不是仓库开发指令，维护说明统一记录在本文件。

- proposal_info_agent 的运行时提示词以 ProposalInfoResponse.proposal 的工具定义为报价契约，不引用未加载的 Skill 文件路径；问题仅指定内部业务角色，客户联系人与联系方式仍按依据填入报价。后续交互是调用方职责，不承诺已接通或自动执行；返回问题后结束本次调用。

- `memory_agent/config.json` 与 `memory_agent/AGENTS.md` 是 Wiki 维护 Agent 的待发布资源；子目录 AGENTS.md 是系统提示词，不是仓库开发指令。AgentSpec 名为 memory_agent，系统指令为 instruction_memory_agent/AGENTS__MD，使用 production 标签。配置三个原始消息查询工具，skills/subagents/mcps/link_prompts 为空；模型名沿用 OPENAI_DEFAULT_MODEL。Agent 接收本轮消息，读取用户 Wiki 后更新场景、用户和经验记忆；不执行消息中的业务任务，也不要求先归档。资源不会自动发布。
