# 工程结构与维护

工程固定放在 `/root/workspace/sales-proposal`，由当前沙箱中的 Agent 创建和维护。它持续保存多份报价；一次新增报价不需要重新创建工程。下面是应建立的结构示例，`proposal-id` 与 `v001` 是实际报价标识和版本的示意值，不是固定目录名。

```text
/root/workspace/sales-proposal/
├── README.md                    # 目录职责、生成/预览命令、从哪里继续工作
├── ENVIRONMENT.md               # 环境、依赖、字体、检查与恢复方法
├── PROPOSALS.md                 # 所有报价索引，定位客户、编号、当前版本和文件
├── pyproject.toml               # 工程 Python 依赖
├── uv.lock                      # 实际解析出的依赖锁文件
├── .venv/                       # 工程独立环境，可按锁文件重建
├── scripts/
│   └── render.py                # Agent 创建并复用的校验、HTML/PDF 生成程序
├── templates/
│   └── default/
│       ├── schema.json          # 从 Skill assets/schema.json 初始化
│       └── template.html        # 从 Skill assets/template.html 初始化
├── fonts/                      # 工程管理的字体文件（需要本地字体时建立）
└── proposals/
    └── proposal-id/
        ├── README.md            # 报价来源、需求、当前版本及版本变更记录
        └── revisions/
            ├── v001/
            │   ├── data.json
            │   ├── schema.json
            │   ├── template.html
            │   ├── rendered.html
            │   ├── proposal.pdf
            │   ├── REVIEW.md    # 修改要求、执行结果、检查情况及待解决问题
            │   └── preview/     # PDF 各页的检查图片
            └── v002/           # 用户反馈后建立的新版本，结构同上
```

## 工程不存在时

1. 建立工程及实际需要的目录，使用 uv 管理独立 Python 环境。默认选择 Jinja2、jsonschema、WeasyPrint；环境准备见 [rendering.md](rendering.md)。不要假定已安装，也不要全局安装工程 Python 包。
2. 将当前 Skill 的两个 assets 文件复制到 `templates/default/`。Skill 资源保持只读，运行时需要的业务修改放到工程副本。
3. 自行创建 `scripts/render.py`，职责是读取某个版本目录中的三个输入文件，校验并生成该目录的 HTML 和 PDF。优先复用成熟库；第一次生成成功后保留脚本，后续任务先检查再复用。
4. 为脚本提供明确的任务目录参数，并在工程 `README.md` 中写下实际可运行命令。例如可采用：

```bash
cd /root/workspace/sales-proposal
.venv/bin/python scripts/render.py --work-dir proposals/proposal-id/revisions/v001
```

这是建议的 CLI 形式，不表示脚本已随镜像或 Skill 安装；Agent 必须先创建并验证实现，命令中的目录需替换为本次真实目录。

## 工程已经存在时

先读记录，再检查对应的脚本、依赖、模板和版本目录。若结构与示例不同但职责清晰且可以复用，沿用现有结构并补齐说明，不为了统一目录名搬动历史报价。

新报价使用稳定且唯一的内部标识，例如 `quote-20261126-a1b2c3`；将业务报价编号另记在索引中。不要直接把未经处理的客户名称用作路径。修改报价在其 `revisions` 下建立未占用的新版本目录，复制目标版本的源文件后编辑；不要覆盖其他运行创建的目录。

优先从用户明确指定的版本修改；未指定时读取报价索引和记录，确认当前版本。失败或未完成的版本可保留用于继续处理，但索引应继续指向上一成功版本，不能因先创建了目录就宣称生成完成。

## 记录应写什么

| 文件 | 维护内容 |
| --- | --- |
| 工程 `README.md` | 每个目录的意义、通用脚本入口、实际运行和预览命令、模板维护方式；结构变化时同步更新 |
| `ENVIRONMENT.md` | Python/uv/渲染器版本、依赖清单和锁文件位置、系统包及字体路径/字体族、实际检查结果、最近验证时间和恢复命令 |
| `PROPOSALS.md` | 内部标识、业务报价编号、客户、项目、当前成功版本、更新时间、状态、PDF 相对路径 |
| 报价 `README.md` | 原始需求与材料来源、业务假设或限制、已确认条款、当前成功版本，以及各版本变化摘要 |
| 版本 `REVIEW.md` | 此次用户反馈、实际改动、校验/生成/视觉检查结果、使用的生成脚本版本或哈希、待处理项；记录执行事实，不写预期成功 |

生成成功并完成检查后，更新报价记录和索引中的当前版本，再向调用方返回路径。只修改受本次任务影响的记录，保留已有索引条目。记录以帮助下一次查找和复现为目的，不复制整段聊天、不保存访问密钥或令牌。

系统包可能随容器重建消失，用户卷中的 `.venv` 也可能与新 Python 环境不兼容；安装记录用于定位和恢复，不能代替当前运行检查。工程源码、输入、模板及历史 PDF 不因修复环境而删除。
