# 非阻塞式用户询问

- 目标：Agent 需要询问时直接启动独立工作流，用户决断后通知 Agent 继续。选定方案：复用 LangGraph interrupt、公共工作流执行层、现有飞书表单和 send_agent_message；原因是中断与持久化已有统一机制，不新增依赖或确认步骤。实现状态：`ask_user` 已注册工具目录与 Server 入口，本地内存检查点及 Mock 验证，未做真实联调。
- 图为 START → ask_user → END，仅一个业务节点。`graph.py:factory_with_trace` 复用追踪包装；检查点由 Server 管理，测试注入 InMemorySaver。卡片由 workflow 执行层发送，直接调用 Server 图不会发送询问卡片。
- `state.py` 的 QuestionInput 校验 Agent 字段：title、description 必填且非空，kind 默认 single_select、可选 approval。单选 options 至少一项，复用 SelectOption 和 SingleSelectInteraction 校验，label/value 不得空白且 value 唯一；approval 不接受非空 options。额外顶层字段拒绝；不允许模型传身份、通知目标或 allow_custom。WorkflowInput 额外要求 requester_open_id，由转换契约从 get_user_id 取得，不读取 Nacos、不修改输入。
- `spec.py` 实现七个公共契约，标题/描述来自问题，关联用户只有 requester_open_id。build_card 将完整问题中断映射为当前用户的卡片，single_select 强制 allow_custom=True，approval 仅同意/拒绝。build_command 按 interrupt_id 恢复，parse_answer 对非空 custom_text 去除首尾空白并优先采用，否则保留 choice；审批结果必须是 bool。event/card 复用原有的当前中断与操作人核验，不新增表单配置和选项匹配校验；节点恢复时检查回答类型与选项。
- ask_user 节点在真正抛出 GraphInterrupt 时记录等待状态，正常恢复不重复记录。恢复后先记录回答，再创建本进程后台任务调用 `send_agent_message("main_agent", ..., user_id=requester_open_id, message_type="event")`，返回 answer 和 status=completed。拒绝也正常结束。通知携带工作流 ID、原问题、选项、标准化回答；后台任务集合持有引用，完成后移除。不能在节点内等待 Agent 运行完成，避免占用 Server 名额等待同一 Server 队列。
- 通知交给当前用户 main_agent 的确定性线程，子 Agent 询问也由主 Agent 统筹后续，不恢复原调用栈；Studio 等入口的原线程不保证相同。通知异常记录日志，不回滚回答，取消保持传播；不提供持久队列、重启补发、自动重试或 exactly-once。状态记录失败向上传播，结果记录失败时不安排通知。completed 不表示通知已送达或后续业务完成。
- Skill 在 `resource/skills/workflow`：所有询问直接使用 ask_user；可能有其他想法时用单选且允许自定义，只有明确无第三种情况时才用二元选项。此选择规则由 Skill/工具说明引导，程序只校验形状，不能判断自然语言是否真正二元。
- 验证：`.venv/bin/pytest -q tests/units/test_ask_user.py tests/units/test_workflow_tools.py tests/units/test_feishu_card_callback.py`。覆盖真实单节点图中断、重建恢复、真实表单生成到回调转换、单选/自定义/同意/拒绝、身份来源、非法输入与回调、通知失败保留结果、单执行名额下通知等待不阻塞工作流；外部服务均 Mock。没有启动真实服务或发送真实消息。
