# 飞书消息业务

## 文件职责与调用链

- 上层 `../listener.py` 注册 `im.message.receive_v1`，调用 `message_handler.py:message_handler`；本目录不启动监听或配置远程订阅。
- `message_handler.py` 从原始事件读取可信发送者 `sender_id.open_id`、message_id、message_type 和 content；依次调用 `content.parse_message`、`attachments.save_attachments`、`content.build_content_blocks`，最后 await `reply(open_id, blocks)`。
- `card_schema.py` 定义 `STATUS_ID = "status"`、`CONTENT_ID = "answer"` 和 `create_card_json(*, content="")`：JSON 2.0、fill 宽度、16px 内边距；初始为灰色小字号“正在处理…”状态行，经分隔线连接正常字号空 Markdown 正文（以空格占位），不包含交互区。该函数只生成 JSON；组件 ID 必须与更新目标一致。
- `append_interaction(card, interaction)` 为异步接口，接收已有 Card 和审批、单选或通用表单配置，调用 Card.add_elements，在 CONTENT_ID 正文组件后追加分隔线和表单，保留已有正文和状态。要求卡片包含该正文 ID，同一卡片由调用方保证只追加一次；先 await card.finish()，然后追加表单，并在按钮 value 中携带 update_sequence=追加完成序号+1。表单使用固定 element_id="interaction_form"。调用前必须完成并等待其他卡片更新；调用后生成端不能再更新或 finish，此后由回调使用该序号更新错误提示并刷新提交序号，或在验证通过后替换表单。SDK 锁、序号及异常传播复用 Card；不支持并发追加或跨进程持续更新。
- `status.py` 直接复用 `utils/run_agent.py` 中的 `AgentStatus(StrEnum)`，不再定义 Literal 别名或另一份状态枚举。普通类 `CardStatus(status_type: AgentStatus, payload=None)` 保存状态类型和浅拷贝的载荷（默认独立空字典），通过 `get_text()` 的固定模板生成展示文本，无需传入文案。调用工具读取 `tool_name`，失败读取 `reason`；仅展示去除首尾空白后的非空字符串，缺失或类型不符时使用通用状态文案。调用方应传入适合用户阅读的原因，其他载荷字段不自动展示。卡片配置和回复过程共用此类生成状态文案。
- `reply.py:reply(receive_id, receive_text)` 接受字符串或内容块列表并原样传递，只调用 `utils/run_agent.py:send_agent_message("main_agent", receive_text, user_id=receive_id, message_type="user")`。卡片投递、流式刷新与收尾由该共用函数负责，契约见 `../../utils/AGENTS.md`。
- `__init__.py` 为空，没有导入时执行逻辑。旧入口 `event/message_handler.py` 已移除。

## 当前边界与修改约束

- `attachments.save_attachments(user_id, message_id, attachments)` 使用 MessageAPI 下载原始字节，复用 SandboxBackend 的用户卷映射及只读共享卷，将文件保存到 `/root/uploads/<uuid><suffix>`，返回 `[{original_name, sandbox_path}]`。user_id 只能由可信业务入口传入；原名只用于展示，路径仅取 UUID 与简单扩展名，不把原名拼入命令。原名优先取事件 file_name，其次取下载响应；无原名时以资源 Key 加 MIME 后缀代替。空列表不访问沙箱，目录创建、下载或上传任一失败则抛错，不调用 Agent；已保存文件不回滚，不自动清理或重试。
- `content.parse_message` 提取纯文本和资源引用；post 先取 content，缺失才取 content_v2，不将两份正文重复拼接。提取内嵌 img/file/media/audio 和同级 files，按资源 Key 去重；文字、链接、@、标题、分段等转为文本。视频只保存视频本身，不另存封面。未知消息、未知元素及文件夹显式报错。
- `content.build_content_blocks(text, files)` 将正文与文件映射分别放入标准 text block，文件映射使用 JSON 字符串保留原名，文件名已包含在绝对路径中；只有附件也可生成消息，全部为空报错。不生成模型原生 file/image block，不解析 PDF/Office 或执行文件内容；文件处理由 Agent 的沙箱工具承担，能力取决于沙箱镜像中的工具。
- 目标：用户附件在后续 Agent 执行中可访问。选定方案：上传与 Agent 复用同一可信 OpenID 到私有卷的映射，文件统一存于卷内 `/root/uploads/`。原因：只需共享持久卷，无需保证容器相同。实现状态：本地 Mock 验证卷映射与写入链路；回调无 runtime 时沙箱 ID 缓存回退到进程内 Store，可能与 Agent 使用不同容器；真实 OpenSandbox 挂载及跨容器读写尚未验证。
- `ApprovalInteraction` 提供业务 `payload`，生成同意/拒绝两个表单提交按钮，审批表单使用 horizontal 排列、right 对齐和 8px 按钮间距；`action.value` 携带 `kind="approval"`、`decision="approve"/"reject"` 和 `payload`。`SingleSelectInteraction` 提供 `options`、默认“请选择”的 `placeholder`、默认 False 的 `allow_custom` 和业务 `payload`；单选字段 name 为 `choice`，默认不预选；allow_custom=False 时必选，True 时选填，点击提交按钮统一回传，提交按钮携带 `kind="single_select"`、`allow_custom`、`update_sequence` 和 `payload`；审批按钮也携带 update_sequence。单选表单在提交按钮前预留空白 Markdown 错误区（INTERACTION_ERROR_ID="interaction_error"），提交按钮使用 SELECT_SUBMIT_ID="submit_choice"。
- 单选配置的 `options` 至少一项，`SelectOption.label/value` 非空且 value 不重复。allow_custom=True 时仅追加说明文字和始终可见的 `custom_text` 输入框，不追加“其他”选项。说明位于文本框上方，提示自定义内容优先、至少填写一项；下拉框和文本框均为非必填。业务回调读取 `action.form_value`，去除 custom_text 首尾空白后优先使用非空自定义内容，否则使用 choice；两项皆空时提示补填，不推进业务。该验证已在 `../card` 实现：空提交返回错误字符串，由 handler 更新表单内红色错误提示并停止；有效提交后表单替换为结果文字。工作流卡片由 `../card` 核验当前线程、中断及操作人后调用恢复入口；普通卡片只更新展示，不再回显 JSON。payload 默认独立空字典，生成卡片时深拷贝，不与配置共享嵌套数据。
- 发送对象是发送者 open_id，不使用原消息 chat_id/message_id；函数名 reply 不代表调用飞书的消息回复接口。reply 仍使用无交互区的默认卡片。表单只在显式调用 `append_interaction` 时追加。卡片交互由相邻的 `../card` 模块验证、展示结果并恢复关联工作流。
- 支持 text/file/image/audio/media/post；不筛选聊天类型、发送者类型。字段缺失、非法 JSON、不支持的消息、富文本元素及文件夹附件会直接报错。没有事件去重或发送 uuid，重复事件可能生成多张卡片。
- 回复复用 `send_agent_message` 的异常与取消传播、读取任务清理及卡片收尾。本目录不再维护另一套刷新循环。
- 当前无业务日志、自动重试、消息去重或业务持久化。底层分发器不读取业务任务结果，不能假设抛出的失败已记录。关闭生成器仅断开消费，run_agent 的 on_disconnect=continue 意味着已提交的 Server Run 可能继续执行。
- 消息事件解析与回复入口留在本目录，共用的 Agent 卡片发送编排由 `utils/run_agent.py` 提供，SDK 请求和序号/锁管理复用 `feishu/api`。可信飞书长连接事件中的发送者 open_id 直接作为项目 user_id，由 run_agent 签发 JWT，Server 验签后用于线程及资源隔离；不使用消息正文提供的用户 ID，不建立额外用户映射表。reply 不是可接受任意外部用户 ID 的公开接口。
- 目标：用户回复和主动通知复用同一套发送逻辑。选定方案：reply 指定 main_agent 和 user 类型，委托 `send_agent_message`，复用 AgentOutput 和 CardStatus/Card。原因：状态、正文累计、身份签发及队列逻辑已有统一实现。实现状态：本地 Mock 业务测试通过，未验证真实飞书与 Agent Server 联调；需要有效的飞书凭据及 AGENT_SERVER_URL/AGENT_TOKEN_SECRET。

## 验证

- `tests/units/test_card_schema.py` 用假 Card 验证默认卡片不含交互区、审批与自定义单选的表单结构、payload 深拷贝、finish 后再追加，以及预留的回调序号。`tests/units/test_card_interaction.py` 使用真实 Card 对象并 Mock 底层 API，覆盖自定义单选输入、结果替换以及 finish、追加、回调的序号交接。未发送真实卡片，未验证飞书客户端动态追加、表单替换或真实回调。
- `tests/units/test_message_reply.py` Mock Card 与 run_agent，验证 reply 的 main_agent/user 参数，以及主动通知的指定 Agent、OpenID、默认 event、字符串和内容块原样传递、空初始卡片、突发片段合并、慢卡片请求不阻塞流读取、周期状态刷新、跨生成正文替换、清空正文、最终提交顺序、失败、取消及收尾。`test_run_agent.py` 覆盖 SDK 输出适配和 CardStatus 文案。未发送真实消息，未验证真实订阅、卡片渲染速度或服务生命周期。`tests/units/test_message_attachments.py` 覆盖独立资源、post 正文与 files、重复资源去重、原名保留和安全唯一路径、用户卷映射、纯文字不访问沙箱、仅附件，以及失败时不调用 Agent。

## 通用表单契约

- `card_schema.py` 统一定义审批、单选和通用表单三类交互契约。`FormField` 和 `FormInteraction` 由工作流的 `WorkflowCardConfig` 引用，卡片模块不依赖工作流模块。
- `FormInteraction.fields` 至少包含一个字段，按列表顺序展示且 name 唯一。`submit_label` 默认为“提交”且非空，payload 默认为独立空字典。
- `FormField` 的 `name`、`label` 为非空字符串；`type` 必填，限定 text、textarea、single_select；`required=False`、`placeholder=""`、`default=None`、`options=[]`。初始值为字符串或 None；None 表示不预填，required 不要求提供初始值。文本字段不能配置非空 options；单选必须有选项，复用 `SelectOption`，value 唯一，非 None 的 default 必须匹配某个 value。
- 字段 name 和 label 不能是空白字符串，name 不能使用 `interaction_form` 或 `submit_form`。单选 value 不允许全空白。
- 表单按字段顺序生成标签和组件。text 和 textarea 使用 input，single_select 使用 select_static。未提供 default 时不预填。提交按钮 name 为 `submit_form`，文本使用 `submit_label`。`action.value` 包含 `kind="form"`、字段定义、`update_sequence` 和深拷贝 payload。用户填写值由 `action.form_value` 按 name 返回。
- `FormInteraction.validate_values` 检查必填、文本类型、未知字段及选项范围，返回首个错误字符串或 None，不改写输入、不补回默认值。卡片回调与 ask_user 节点直接恢复共用此校验。
- 通用表单与单选共用 `interaction_error` 提示区。错误时只更新提示及按钮回传序号，保留输入；通过后按字段顺序显示 label 与文本或选项 label，未填可选项显示“未填写”。提交校验见 `../card/AGENTS.md`，工作流接入见 `../../graphs/workflow/AGENTS.md`。
- 本地 Mock 验证配置、组件生成、初始值、错误重提、结果转义与工作流恢复。未发送真实表单，实际飞书客户端展示和保留输入行为待联调。
