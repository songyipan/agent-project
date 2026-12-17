# 业务事件处理

## 职责与入口

- 本目录负责业务事件回调与注册，底层飞书连接、IPC 和并发分发由 `../feishu/event` 提供。
- `listener.py:HANDLERS` 注册 `im.message.receive_v1` → `message/message_handler.py:message_handler` 和 `card.action.trigger` → `card/card_handler.py:card_handler`。
- `start_feishu_events()` 由 FastAPI lifespan 在 Server 事件循环内 await：先注册回调以捕获该循环，再调用单例的 `start_listener()`；不等待远程连接就绪。
- `cancel_feishu_events()` 同步关闭整个单例监听器；异步调用方通过 `asyncio.to_thread` 隔离关闭等待。关闭后不能重新启动，不等待或取消已提交的业务回调。
- `__init__.py` 为空；导入本目录不启动监听，实际入口见 `../app/main.py`。

## 当前消息行为与限制

- `card` 子目录验证单选或通用表单的填写内容，再替换原卡片表单为审批、选择或填写结果。工作流卡片在本进程按线程串行处理验证、更新和 `resume_workflow(wait=True)`，等待本轮推进完成再处理下一份提交；普通卡片不执行业务。验证返回错误字符串时更新单选或通用表单内提示、刷新提交序号并结束。工作流卡片在填写校验和任何更新前查询线程，核验工作流、中断及操作人是否为当前处理人；非法、过期或无权限提交直接抛错，不修改卡片。不再回显 JSON，不调用 Agent。具体契约见 `card/AGENTS.md`。
- `message` 子目录负责接收消息解析、卡片结构和流式回复，并可在流式结束后显式追加审批或单选表单，具体契约见 `message/AGENTS.md`；旧的 `event/message_handler.py` 已迁入该目录。reply 不会自动追加表单。
- 当前解析发送者 open_id 及 text/file/image/audio/media/post，附件以 UUID 文件名保存到用户私有卷 `/root/uploads/`，将正文和原始文件名/沙箱路径映射组成内容块，由 reply 调用 `utils/run_agent.py` 的 `send_agent_message`，指定 `main_agent` 和 `user` 消息类型，并向发送者单聊投递状态和正文流式更新的卡片；独立读取模型流，每隔约 200 毫秒合并刷新最新快照，结束前提交最终内容。即使收到群消息，也不向原群发送或回复原消息。
- 当前仅支持上述消息类型；不筛选聊天/发送者类型，无事件去重、自动重试或业务异常记录；回调内部失败不会由底层分发器作为监听故障报告。
- 已通过 utils/run_agent 接入 main_agent，可信长连接事件的发送者 open_id 作为 user_id 签发 JWT；固定用户/Agent 线程和排队由运行函数处理。不建立额外用户映射表，不自动运行索引；可用工具与子 Agent 仍由远程 AgentSpec 决定。

## 设计与修改约束

- 目标：将飞书消息接入服务生命周期并验证业务回调调用路径。选定方案：集中注册表加 `message` 子目录中的回复入口调用共用 `send_agent_message`，复用已有监听器、run_agent 与 Card。原因：业务处理与 SDK 连接分离，不增加依赖。实现状态：源码已接入，reply 编排有本地 Mock 测试，未进行真实服务验证。
- 新事件在 HANDLERS 中显式注册；飞书远程订阅和权限需另行配置，本地注册不自动配置远程应用。
- 事件业务处理留在本目录，共用的 Agent 卡片发送编排位于 `utils/run_agent.py`。同步 SDK 调用的线程隔离由 API 层负责，不在 Server 循环中直接调用阻塞 SDK。
- 本目录事件回调本身不经过 LangGraph HTTP 认证；信任官方长连接交付的发送者身份，再签发 JWT 请求 Agent Server；不得把消息正文的身份字段作为认证依据。

## 验证

- tests/units/test_message_reply.py 通过 Mock Card 和 run_agent 覆盖 reply 编排；test_feishu_card_callback.py 覆盖卡片交互注册、worker 转交、工作流回调恢复、审核人与中断核验、普通卡片跳过业务、缺失操作人及恢复失败。test_card_interaction.py 覆盖自定义单选验证、交互区更新、生成端序号交接及 handler 执行顺序。`test_message_attachments.py` 覆盖消息解析、同名附件唯一路径、用户卷映射、内容块及下载/上传失败阻断 Agent；完整监听和生命周期仍无专门测试。
- 后续本地测试应替换监听器与 Card，核对注册、启停、单聊目标、累计文本更新、收尾及异常行为，避免连接真实飞书或发送消息。
- 本轮进行了回复编排的本地测试与类型检查；真实订阅、消息收发、Server 生命周期及关闭时的任务行为仍未验证。
