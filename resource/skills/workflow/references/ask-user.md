# 询问用户：ask_user

需要用户补充信息、选择方案或作出决定时，直接通过 `run_workflow` 启动本工作流。启动询问无需用户事先授权或二次确认。工作流只有一个 `ask_user` 中断节点，独立线程等待，不暂停正在对话的 Agent。

## 选择交互方式

- `form`：需要按字段收集信息时使用，适合客户名称、需求说明等多项资料一次填写。支持文本、多行文本和单选；表单内的单选不自动附加自定义输入，答案不适合穷举时使用文本字段。
- `single_select`（默认）：单选必定带自定义输入框。对于单个问题或方案选择，用户可能提出其他想法、修改条件或采用第三种方案时，使用此类型。可以只提供一个建议选项，用户仍可填写自己的答案；不要额外添加“其他”占位选项。
- `approval`：仅同意、拒绝。只有非常确定没有第三种合理情况才使用。拿不准时使用单选；两个预设方案也属于单选。

## 输入字段

| 字段 | 要求 |
| --- | --- |
| `title` | 必填非空字符串，简短概括问题 |
| `description` | 必填非空字符串，写清原任务、必要上下文、具体问题和答案将用于什么后续处理；支持 Markdown |
| `kind` | 可选，默认 `single_select`，另有 `approval`、`form` |
| `options` | 单选必填，至少一项，每项为非空 `label`（显示文案）和 `value`（稳定标识），value 不得重复；approval/form 不填写或传空列表，表单选项写在对应字段的 options 内 |
| `fields` | form 必填、至少一个字段，按列表顺序展示，结构见下表；其他类型不填写或传空列表 |
| `submit_label` | form 的提交按钮文字，默认“提交”；其他类型不设置自定义按钮文字 |

表单字段结构：

| 字段 | 要求 |
| --- | --- |
| `name` | 必填非空且同一表单内唯一，用于识别提交结果；不能使用 `interaction_form`、`submit_form` |
| `label` | 必填非空字符串，面向用户的字段名称 |
| `type` | 必填，`text`、`textarea` 或 `single_select` |
| `required` | 默认 false；业务确实需要的信息设为 true |
| `placeholder` | 输入提示，默认空字符串 |
| `default` | 初始值，字符串或 null，默认 null；只预填已知信息，不猜测业务事实 |
| `options` | 仅 single_select 必填，至少一个非空 label/value，value 唯一；其 default 必须是已有选项 value，文本字段不配置 options |

不能传用户 OpenID、通知 Agent、`allow_custom` 或结果字段。询问对象从当前认证用户取得，顶层 single_select 的自定义输入由程序强制启用，通知入口固定为 `main_agent`。

```json
{
  "workflow_name": "ask_user",
  "input": {
    "title": "选择方案重点",
    "description": "正在准备客户方案。你希望优先突出哪一方面？收到选择后将据此组织方案正文，也可以直接填写其他重点。",
    "kind": "single_select",
    "options": [
      {"label": "降低部署成本", "value": "cost"},
      {"label": "提高推理吞吐", "value": "throughput"}
    ]
  }
}
```

明确只有同意或拒绝时：

```json
{
  "workflow_name": "ask_user",
  "input": {
    "title": "确认原样发送",
    "description": "你已确认最终报价文件和收件人，并说明本次只决定是否原样发送、不再修改。是否按已确认的信息发送？同意后执行发送，拒绝则停止发送。",
    "kind": "approval"
  }
}
```

需要收集多个字段时：

```json
{
  "workflow_name": "ask_user",
  "input": {
    "title": "补充客户需求",
    "description": "正在准备客户方案。请填写客户名称、使用场景和产品类型，收到后将据此组织方案内容。",
    "kind": "form",
    "fields": [
      {"name": "customer_name", "label": "客户名称", "type": "text", "required": true},
      {"name": "requirements", "label": "需求说明", "type": "textarea", "required": true,
       "placeholder": "请说明使用场景和主要需求"},
      {"name": "product", "label": "产品类型", "type": "single_select", "required": true,
       "options": [
         {"label": "训推一体机", "value": "training_inference"},
         {"label": "推理一体机", "value": "inference"}
       ]}
    ],
    "submit_label": "确认需求"
  }
}
```

## 结果与后续处理

1. 启动返回工作流 `thread_id`。这表示已安排，不保证卡片已送达。不要为等待答案阻塞当前轮次、轮询或重复启动；可以继续不依赖答案的工作。
2. 工作流发送卡片并等待。回调核验当前中断与操作人；空单选或表单填写错误可补填重提，保留已有输入；表单按服务端当前中断校验必填、字符串类型及选项范围，拒绝未知字段。单选的非空自定义输入优先，前后空白去除，已选选项被忽略。
3. 用户提交后，同一个节点恢复，将回答保存在 `answer`，记录决断并安排后台通知，随后以 `status=completed` 结束。拒绝也是有效决断，不是异常。
4. `main_agent` 在当前用户的固定会话中收到 `event` 消息，内容包含工作流 ID、标题、完整问题、原选项和回答；form 还包含原字段定义 fields。它负责继续处理原任务，必要时再次委派子 Agent；不会恢复某次子 Agent 的原始调用栈。Studio 等其他入口不保证使用同一个会话，因此 description 应提供足够上下文。

回答为以下四种之一：

```json
{"kind": "single_select", "choice": "cost"}
```

```json
{"kind": "single_select", "custom_text": "先给我两种方案的对比"}
```

```json
{"kind": "approval", "decision": false}
```

```json
{"kind": "form", "values": {"customer_name": "某某科技", "requirements": "用于企业内部知识助手", "product": "inference"}}
```

表单 values 使用字段 name，单选值使用 value 而不是 label。文本保留原始空白与换行，选填字段可以省略、为 null 或空字符串；不会补回 default。结合通知中的 fields 解读答案，未填写不等于用户确认了预填内容。表单提交完成后不支持原卡片再次编辑；后续确有新增信息需求时才发起新的询问。

通知在后台排队，不占用工作流等待 Agent 回复；完成仅表示回答已处理、通知任务已安排，不表示后续业务完成或通知已成功送达。通知异常记录日志，不回滚回答；没有持久通知队列、重启补发或故障重放幂等。需要人工排查时可使用 `get_workflow_status` 查看已保存的决断，不要盲目再问同一问题。

本地注册与 Skill 文件不代表远程已启用；需部署 `ask_user` 服务入口、在 AgentSpec 启用 `run_workflow` 并发布此 Skill。当前验证为内存检查点与 Mock 外部服务，未做真实飞书、Server 或模型选择验证。
