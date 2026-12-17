# 项目 Skill 资源

- 本目录保存供项目 Agent 使用的 Skill 源文件，每个 Skill 使用独立目录和带 name、description frontmatter 的 `SKILL.md`。运行时由既有 Nacos Skill 配置与同步机制加载，新增本地文件不代表远程已发布或启用。
- 源目录由既有 `resource/skills.zip` 恢复，发布包继续保持 `skills/` 顶层结构；修改 Skill 时同步该包中的源文件，不自动发布到 Nacos。
- `resource/sales-proposal.zip` 是仅包含 `sales-proposal/` 顶层目录的专用包，供 delivery_agent 的同名远程 Skill 配置使用；修改销售报价 Skill 时同时同步专用包和总包。
- `sales-proposal` 提供销售报价方案生成和反馈修改指引；随包包含 Schema、Jinja HTML 模板，以及工程结构、环境和检查参考。运行时由 Agent 在当前用户沙箱 `/root/workspace/sales-proposal` 创建或复用工程，维护依赖、字体、报价索引和版本源文件，不依赖镜像内置 PDF 工程；新增本地 Skill 不代表已配置独立 Agent。
- 对于已配置 workflow Skill 和相应工具的 Agent，`ask_user` 是默认询问入口：无需二次确认，按字段收集信息使用 form，选择方案时使用强制自定义的单选，仅明确无第三种情况才使用 approval；结果通过 event 通知当前用户的 main_agent，后续由主 Agent 统筹，不恢复子 Agent 调用栈。字段和边界见 `workflow/references/ask-user.md`。delivery_agent 及销售报价 Skill 不采用此机制，缺口通过结构化结果交还调用方。
- `workflow/SKILL.md` 维护启动、列表查询和详情查询三个工作流工具的公共参数、返回值、使用步骤以及可用工作流目录；`workflow/references/` 每个工作流一篇文档，描述业务参数、含义、示例、实际流程和结果解读。主文档通过相对链接指向 reference，按需读取，避免复制详情。
- 本体更新 reference 约定：发现用户描述与本体描述不一致时，先指出差异并询问更新意愿，说明审核流程，用户明确同意后才调用启动工具；这是 Agent 的交互要求，不是服务端新增的确认校验。
- 后续已授权开发涉及工作流工具契约、工作流新增/删除、输入字段、审核顺序、默认值或结果语义时，同一轮同步维护 Skill 主文档和受影响的 reference。依据 `tools/workflow.py`、工作流注册表及各图的 spec/state/nodes 核对事实，不将计划写成现有能力。
- 工具 docstring 保留用途、必要的结果边界和 Skill 名称指引，不重复 reference 的业务详情。第一版查询不做用户隔离；不得自行引入发起人查询限制。
- 维护时检查 frontmatter、相对链接、示例 JSON 和当前工具/工作流校验是否一致；示例不调用真实服务、不执行数据库更新。未发布的 Skill 不得描述为 Agent 已能读取。

- workflow 新增 sales_proposal reference：七项客户线索、内部人员补齐（主管未配置或仅含空白时使用认证负责人）、动态多人表单、产物缺口退回补全、PDF 成功生成部署及通知双方 main_agent，无最终审批。完成事件由各自主 Agent 展示已有 PDF 链接；执行异常沿用公共工作流记录与传播逻辑，不向用户发送最终缺口结果，不重复发起或询问审批。主文档和 reference 已同步总包，未发布到 Nacos。
