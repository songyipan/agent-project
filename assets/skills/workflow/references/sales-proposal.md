# 销售报价

当用户明确要求根据客户线索生成销售报价方案时，调用 `run_workflow`，workflow_name 为 `sales_proposal`。

## Agent 输入

input 只接受以下七个必填非空字符串，不接受 null、空字符串或额外字段。

| 字段 | 含义 |
| --- | --- |
| customer_name | 客户企业或组织名称 |
| contact_name | 客户方业务对接人 |
| contact_info | 至少一种联系方式 |
| requirements | 业务场景、问题与预期效果 |
| usage_scale | 用户数、并发量或数据规模，允许明确的估计值 |
| budget | 预算金额或范围，也可明确填写“预算未明确” |
| delivery_requirements | 交付时间、部署环境及服务要求，未确定事项需明确标注 |

不要自行编造线索；缺少这些基本信息时先通过 ask_user 收集。产品选型、商务条款等进一步缺口由报价工作流中的报价信息补全 Agent 检索与询问处理，无需在启动前全部确定。

```json
{
  "workflow_name": "sales_proposal",
  "input": {
    "customer_name": "示例科技有限公司",
    "contact_name": "张先生",
    "contact_info": "demo@example.com",
    "requirements": "建设内网企业知识问答服务",
    "usage_scale": "预计峰值八并发",
    "budget": "20万元左右",
    "delivery_requirements": "内网部署，期望合同签订后四周交付，具体验收安排尚未确定"
  }
}
```

禁止传入 `sales_owner_open_id`、`supervisor_open_id`、info_response、answers、status 或通知目标。销售负责人由当前认证用户确定，主管由 Nacos `workflow_config.sales_proposal.supervisor_open_id` 指定。主管未配置或仅含空白时，输入转换契约自动使用销售负责人（当前认证的发起用户）的 OpenID，不由模型补填。同一人承担两个角色时合并表单，完成通知也只发送一次。配置读取异常或非法非空值仍按配置错误处理。

## 流程与结果

1. 报价信息补全 Agent（proposal_info_agent）接收线索，返回完整 proposal 快照、依据 information 和按角色组织的 questions。
2. 有问题时，按实际接收人动态扇出，同时向各人发出独立表单；同一人承担多个角色时合并为一张卡片。答复顺序不限，未收齐前不进入下一轮。所有答复收齐后交回报价信息补全 Agent，它在同一报价线程的持久化子图中继续，可反复循环。没有 questions 后进入生成。
3. 产物生成 Agent（delivery_agent）根据完整报价 JSON 和依据，通过 sales-proposal Skill 生成、检查并部署 PDF。发现缺口、未完成检查或未取得 PDF 链接时，将内部反馈退回报价信息补全 Agent，继续检索或组织人工问题，解决后重新生成；不把这些缺口直接作为最终结果通知用户。真实服务异常向上传播。
4. **没有最终审批中断。** 结果在后台分别通知销售主管和销售负责人的 main_agent，同一人只通知一次，由各自主 Agent 向当前用户交付文件链接。此步骤只处理成功产物。

收到完成事件时，使用 delivery_response.artifacts 中本次 PDF 的实际 URL，简要展示名称、版本和必要限制。不要重新生成、再次启动流程或询问是否同意交付；另一参与人由系统另行通知。链接来自真实部署工具的结果，不能自行拼造或根据沙箱路径推测链接。

completed 表示生成结果满足契约且成功通知任务已安排，不证明双方已收到通知。通知为进程内后台任务，失败记录日志，服务重启不自动补发。模型、配置或网络等真正的执行异常由公共工作流执行层记录后继续抛出，不另行通知用户；有 thread_id 时先查询原流程，不因结果未明而重复创建。

## 接入与副作用

已注册 Server 入口、工作流目录、输入转换、表单循环和通知节点；本地内存检查点、假模型与 Mock 测试不代表真实服务联调。需要配置 两个 Agent 的 Nacos AgentSpec、报价信息补全 Agent 的检索子 Agent、产物生成 Agent 的 sales-proposal Skill/deploy，以及沙箱、MinIO 和飞书。图内直接调用两个 Agent，无需 main_agent 将它们配置为子 Agent；主 Agent 仍需启用工作流工具及本 Skill。

流程会调用模型和企业检索，生成/部署文件，发送表单与结果通知。Agent 使用销售负责人的私有沙箱；主管通过产物链接接收文件，不因参与流程而取得负责人的沙箱权限。PDF 内容正确性、链接实际可用性及通知效果仍需真实环境验证。

多人表单的剩余中断不会因其他人提交而重复发卡；同一进程内提交按工作流线程串行核验和恢复。当前没有跨进程分布式锁，发卡与持久化记录也不是原子事务。当前业务仍配置负责人和主管两个角色，动态扇出结构支持未来扩展，新增角色时仍需同步人员配置与角色契约。
