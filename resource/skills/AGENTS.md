# 项目 Skill 资源

- 本目录保存供项目 Agent 使用的 Skill 源文件，每个 Skill 使用独立目录和带 name、description frontmatter 的 `SKILL.md`。运行时由既有 Nacos Skill 配置与同步机制加载，新增本地文件不代表远程已发布或启用。
- 源目录由既有 `resource/skills.zip` 恢复，发布包继续保持 `skills/` 顶层结构；修改 Skill 时同步该包中的源文件，不自动发布到 Nacos。
- `ask_user` 是默认询问入口：无需二次确认，按字段收集信息使用 form，选择方案时使用强制自定义的单选，仅明确无第三种情况才使用 approval；结果通过 event 通知当前用户的 main_agent，后续由主 Agent 统筹，不恢复子 Agent 调用栈。字段和边界见 `workflow/references/ask-user.md`。
- `workflow/SKILL.md` 维护启动、列表查询和详情查询三个工作流工具的公共参数、返回值、使用步骤以及可用工作流目录；`workflow/references/` 每个工作流一篇文档，描述业务参数、含义、示例、实际流程和结果解读。主文档通过相对链接指向 reference，按需读取，避免复制详情。
- 本体更新 reference 约定：发现用户描述与本体描述不一致时，先指出差异并询问更新意愿，说明审核流程，用户明确同意后才调用启动工具；这是 Agent 的交互要求，不是服务端新增的确认校验。
- 后续已授权开发涉及工作流工具契约、工作流新增/删除、输入字段、审核顺序、默认值或结果语义时，同一轮同步维护 Skill 主文档和受影响的 reference。依据 `tools/workflow.py`、工作流注册表及各图的 spec/state/nodes 核对事实，不将计划写成现有能力。
- 工具 docstring 保留用途、必要的结果边界和 Skill 名称指引，不重复 reference 的业务详情。第一版查询不做用户隔离；不得自行引入发起人查询限制。
- 维护时检查 frontmatter、相对链接、示例 JSON 和当前工具/工作流校验是否一致；示例不调用真实服务、不执行数据库更新。未发布的 Skill 不得描述为 Agent 已能读取。
