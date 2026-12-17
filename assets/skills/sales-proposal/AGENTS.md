# 销售报价 Skill 维护

- 本目录保存项目 Agent 的销售报价 Skill 及随包资源，不是预装到镜像的 PDF 工程。运行时工程由 Agent 按 Skill 在当前用户沙箱 `/root/workspace/sales-proposal` 内创建和维护。
- `SKILL.md` 保留用途、输入边界、生成/修改和交付流程；`references/project.md` 说明工程结构、目录职责与持续记录；`references/rendering.md` 说明环境、字体、校验和视觉检查。不要重新引入固定服务端生成函数或镜像预装工程。
- `assets/schema.json` 和 `assets/template.html` 是本目录随包维护的默认模板，初始内容来自现有销售报价模板。发布和运行不能依赖 Git 忽略的 temp 目录；后续维护以随包资产为依据，修改 Schema 时同步检查模板和说明。
- 用户沙箱内的业务工程、依赖和字体安装由执行 Skill 的 Agent 完成；编辑本 Skill 不代表授权在开发机安装依赖、启动沙箱或生成真实业务报价。
- 信息缺失通过 DeliveryResponse 的 answer/gaps 返回调用方，不向用户提问或等待回复；已有本次可交付产物但未全部完成用 partial，无可交付结果用 blocked。保持与 delivery_agent 结构化输出一致。
- 维护后检查 frontmatter、相对资源链接、Schema/模板字段、工程结构示例，并同步上层说明、`resource/skills.zip` 总包和 `resource/sales-proposal.zip` 专用包。仅本地验证，未发布到 Nacos。
