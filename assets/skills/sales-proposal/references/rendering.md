# 环境准备与生成检查

本 Skill 不携带固定生成程序，由 Agent 在报价工程内创建、复用和维护。默认路径是 JSON Schema 校验 → Jinja 渲染 HTML → WeasyPrint 生成 PDF，适用于随包的中文 A4 模板。已有工程使用其他可用方案时，先检查其效果与兼容性再决定是否调整。

## 环境与字体

先读取工程 `ENVIRONMENT.md`，检查 Python、uv、工程 `.venv` 中的库是否实际可导入，排版引擎能否运行，中文字体是否能被找到。不要仅凭“之前安装过”的记录跳过检查。

- Python 依赖：Jinja2 负责模板，jsonschema 负责结构与日期检查，WeasyPrint 负责 PDF；记录在工程 `pyproject.toml` 和 `uv.lock` 中。初建时按实际需要添加；已有锁文件时优先同步锁定依赖。生成、校验和预览均使用工程环境，不全局安装这些 Python 包。
- 系统库：WeasyPrint 还依赖 Pango、Harfbuzz 等原生库。Debian Bookworm 可按实际缺失情况安装 `libpango-1.0-0`、`libpangoft2-1.0-0`、`libharfbuzz-subset0`；以所选版本的 [WeasyPrint 官方安装说明](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation) 为准。
- 中文字体：优先复用实际可用的 Noto CJK 或文泉驿字体。可安装系统字体包，例如 Debian 的 `fonts-noto-cjk`；也可把来源可靠且允许使用的字体文件放到工程 `fonts/`，通过模板 `@font-face` 指向实际文件。复制模板到版本目录后检查相对字体路径仍正确。
- PDF 预览：使用当前可用的 PDF 页面渲染工具；缺少时可准备 Poppler 等工具并记录实际命令。只提取文字不能代替视觉检查。

系统包安装发生在容器系统层，操作与恢复方法记在工程中；字体文件可由工程目录管理。记录安装成功的包和实际字体名，不将下载完成当作字体已生效。所有安装在当前工具和权限允许的范围内执行，遇到无法解决的环境错误就报告具体缺项，不伪造产物。

## 生成脚本需要保证的行为

输入为一个版本目录中的 UTF-8 `data.json`、`schema.json`、`template.html`。输出为同目录的 `rendered.html` 和 `proposal.pdf`。相对图片、字体和样式资源须有正确的基准目录，不能依赖命令碰巧从哪个目录执行。

1. 读取 JSON 时对金额使用十进制数处理，避免二进制浮点数导致 `multipleOf: 0.01` 误判；拒绝 NaN/Infinity。Data 和 Schema 的顶层均应为对象。
2. 使用 JSON Schema Draft 2020-12 校验器自检 Schema 并校验 Data，显式开启 `FormatChecker` 以检查日期；参见 [jsonschema 校验说明](https://python-jsonschema.readthedocs.io/en/stable/validate/)。
3. 在渲染前检查 `amount = quantity × unit_price`、总额等于行金额之和、有效期不早于出具日期。按已确认的业务规则取舍到分；没有约定且小数数量导致不足一分时，将缺失的舍入规则写入结构化结果的 gaps，由调用方补齐，不擅自设定财务口径。检查失败时指出字段或明细行，不静默接受冲突数据。
4. 使用 Jinja `StrictUndefined` 和 HTML 自动转义，字段缺失即报错，普通业务文本不能被当作 HTML 执行。模板中的条件和循环用于排版，不在模板里决定业务价格。参见 [Jinja API](https://jinja.palletsprojects.com/en/stable/api/)。
5. 保存填好内容的 HTML，再生成 PDF；只有真实生成成功后才能记录成功。模板允许增加页数，不强行压成四页而截断内容。

Schema 自身不能验证全部业务关系；即使上游提供的数据已经通过结构校验，本次生成或修改后仍需核对金额与日期。需要修改 Schema 时，应保留当前版本的业务要求，保持字段与模板一致。

## 生成后的检查

- 核对 PDF 的客户、项目、报价编号、版本、金额、有效期与本版本数据一致；重点检查用户要求修改的内容是否实际更新。
- 将 PDF 各页渲染为图片，查看中文是否缺字、表格是否溢出或重叠、跨页是否截断、页码与页边距是否正常、长文本是否完整。
- 修改源文件后重新生成并检查受影响页面；对于可能影响整体分页的调整，检查全部页面。保留最终版本的预览和检查记录。
- 报价不因渲染成功自动获得审核通过状态；未经确认的事项应如实返回，不声称已经发给客户。
