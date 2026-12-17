# 飞书卡片交互业务

## 职责与调用链

- `../listener.py` 注册 `card.action.trigger` → `card_handler.py:card_handler`；本目录不启动连接或配置飞书订阅。
- 接收 `FeishuEvent`，从可信长连接 payload 的 `event.operator.open_id` 确定操作人，缺失或为空时报 ValueError；不使用 action.value、表单或原群聊中的身份字段确定审核权限。
- `card_handler` 将同一个完整 FeishuEvent 依次传给 validation.validate_callback、update.update_card、handle_business；各函数直接读取 event.payload，不转换为 SDK 对象，保留 header、event_id 和未知扩展字段，便于后续业务验证。验证返回 None 时继续成功更新和业务处理；返回错误字符串时，handler await update.update_error(event, error) 后结束。更新异常直接传播，不执行后续业务。
- `validation.py:validate_callback` 对工作流先核验当前中断及处理人，再检查填写内容；普通卡片不查询 Server。对 kind=single_select 且 allow_custom=True 的交互检查至少一项非空：choice 或去除首尾空白后的 custom_text。两者皆空时返回错误字符串“请至少选择一个选项，或填写自定义内容。”；通过或无需该项验证时返回 None。旧参数缺少 allow_custom 时按 form_value 是否含 custom_text 判断。
- `get_workflow_context` 从 action.value.payload 读取 workflow_name/thread_id/interrupt_id；完全没有关联字段表示普通卡片，部分缺失或名称未注册则抛 ValueError。`_validate_workflow_callback` 通过 workflow 的共享客户端查询 threads.get，要求 metadata.workflow_name 匹配、线程处于 interrupted、目标中断仍存在；用该中断的 spec.build_card 返回的 open_id 与可信 operator.open_id 比较，再检查填写内容并调用 build_command 校验提交值；通用表单的业务 ValueError 返回错误字符串，保留表单供重提，其余异常传播。权限不符抛 PermissionError，其余非法关联/过期中断抛 ValueError，服务错误原样传播；这些错误发生在卡片更新前，暂不展示审批错误提示。同一进程内由 workflow_lock 串行保护验证、更新和恢复，后续提交等待前一轮推进完成后再查询；没有跨进程分布式互斥或事务幂等。
- `update.py:update_card` 对 approval 读取 decision，显示绿色“✓ 已同意”或红色“✗ 已拒绝”，使用 Markdown 的 font 标签设置颜色；对 single_select 优先采用允许填写的非空 custom_text，否则展示 choice 的原始值。使用 context.open_message_id 调用 CardAPI.id_from_message，再以 action.value.update_sequence 调用 update_element，将固定 interaction_form 组件替换为 Markdown 结果文字，保留正文和其他组件；用户结果中的 Markdown/HTML 特殊字符转义后显示。
- `update.py:update_error(event, error)` 支持单选和通用表单，使用 CardAPI.batch_update 一次请求局部更新 interaction_error 的红色文字和提交按钮的 behaviors（单选 submit_choice，通用表单 submit_form），将回传 update_sequence 加一；其他回传参数保留。不替换输入组件或整个表单，不修改共享 FeishuEvent，不发送单独文本消息。提示区位于输入内容下方、提交按钮上方；审批错误展示暂未实现。
- `handle_business(event)` 接收已验证并更新卡片后的完整事件：工作流卡片调用 resume_workflow(workflow_name, thread_id, event, wait=True)，普通卡片直接返回。不再发送 JSON 回显，不修改事件；恢复入口内部通过 Spec 转换命令，卡片路径显式传 wait=True，等待本轮推进和卡片处理完成后释放线程锁；不表示整个业务已结束，下一轮仍可中断。不要绕过 card_handler 的审核验证直接使用此函数。
- 目标：完成一次交互后的验证和结果展示。选定方案：生成端先 finish，再追加带预留 update_sequence 的表单；回调用该序号显示错误并交接下次序号，或在通过后替换表单。原因：Notebook 和服务不能共享 Card 对象，此阶段不增加持久存储。实现状态：本地 Mock 测试及类型检查通过，未进行真实飞书联调。

## 边界

- worker 转交事件后返回 None，由 SDK 处理协议回执；没有“已收到操作”的 toast。本函数返回 None，不控制同步回执，业务处理与发送结果也不会回传给 worker。
- 生成端 append_interaction 结束后不得再更新卡片，包括 finish；调用前须停止并等待其他更新。旧卡片缺少错误区/提交按钮 element_id 或 update_sequence，需重新生成；不猜测序号或从零接管。
- 允许验证失败后修改并多次重提，验证通过后完成一次最终交互；不支持成功后的再次选择或共享序号管理。不调用 Agent；工作流卡片通过当前 Server 中断核验审核权限后恢复，身份来自可信回调，业务 payload 仅作为关联线索，不作为权限依据。
- 不提供持久业务幂等或自动重试。重复回调会携带同一序号；若飞书拒绝过期更新，则异常传播且不执行业务。卡片更新成功后业务失败不会回滚卡片，超时也无法证明远端未更新；不能声称严格只处理一次。
- 配置、网络、权限和发送错误直接传播，取消不捕获；本目录没有自动重试或独立事件去重；工作流运行异常由执行层记录并继续抛出，不另行通知用户。

## 验证

- `.venv/bin/pytest -q tests/units/test_card_interaction.py tests/units/test_feishu_card_callback.py`：覆盖验证返回 None/错误字符串且无发送副作用、连续两次错误后成功提交的序号推进、错误更新失败短路与序号耗尽、自定义优先级、审批/单选结果替换、无效序号、收尾/追加/回调序号交接、handler 顺序和失败短路；同时覆盖工作流查询、指定处理人核验、过期/非法中断拦截、普通卡片不恢复、原始事件传给恢复入口、失败传播、worker 转交和注册表验证。CardAPI/MessageAPI 网络边界均 Mock。
- `.venv/bin/pyright --pythonpath .venv/bin/python src/agent_project/event/card src/agent_project/event/listener.py`。
- 不启动真实连接或发送消息；后台订阅、权限和实际投递由真实环境另行验证。

- ask_user 的三种卡片均复用此回调链路；回调本身不调用 Agent，工作流恢复节点安排后续通知。tests/units/test_ask_user.py 覆盖真实表单到恢复、非法用户/过期中断、空单选提示及自定义优先；外部服务 Mock。

## 通用表单回调

- kind="form" 通过 read_form_submission 读取回传 fields 和 form_value；普通卡片按回传规格做填写校验和展示，不执行工作流业务。工作流先核验线程、中断和操作人，再要求交互类型匹配、回传字段定义与 spec.build_card 的 FormInteraction.fields 一致；篡改字段、标签或必填标记均直接报错，不写错误区。
- FormInteraction.validate_values 使用当前中断的字段定义：拒绝未知字段、非字符串值、必填空值（含全空白）及不在 options 中的非空单选值。选填可以省略、为 None 或空字符串；不修改原事件、不裁剪文本、不补回默认值。填写错误返回提示，handler 更新错误区和提交序号后结束；build_command 的业务 ValueError 同样内联显示，配置/服务异常不可包装为业务 ValueError。
- update_card 对通用表单按字段顺序展示 label 与用户值；单选展示选项 label，选填为空显示“未填写”。文本和标签统一经 escape_card_text 转义，保留多行内容。更新成功后再按原事件调用 resume_workflow；更新失败不恢复。
- 表单测试覆盖字段映射/预填、空值和类型/选项/未知字段校验、连续错误后成功的序号交接、结果转义、业务校验错误重提、未授权/过期/篡改规格拦截，以及 SDK 恢复命令。仅 Mock 网络边界，未验证真实飞书和 Server 链路。
