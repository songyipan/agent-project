# 环境与配置模型

## 职责与分工

- `base_settings.py:BaseSettingsWithEnv` 从 `.env` 和进程环境读取配置，忽略额外字段。
- 各 `*_settings.py` 定义并实例化服务连接配置；`nacos` 子目录读取与组装远程行为资源，详细规则见其指令文件。
- Settings 负责地址和凭据等运行配置；AgentSpec、Prompt、Skill、MCP、`sandbox_config`、`rag_config` 及 `workflow_config` 由 Nacos 提供，不混淆两层职责。
- 工作流行为配置定义为 Nacos `workflow_config` / `WorkflowConfig`，包含本体更新的两位审核人 OpenID 与本人免审开关，以及销售报价 `sales_proposal.supervisor_open_id`（默认空字符串）；销售负责人不配置。本体更新的 `convert_agent_input` 读取配置并补齐输入，空审核人 OpenID 回退为当前认证用户 OpenID，免审开关原样传递。销售报价的 `convert_agent_input` 读取主管配置并取得当前认证负责人，主管未提供或仅含空白时回退为当前认证负责人，非空值包含空白字符时抛 `RuntimeError`。

## 配置契约

| Settings | 环境变量前缀 |
| --- | --- |
| OpenAISettings | `OPENAI_` |
| NacosSettings | `NACOS_` |
| SandboxSettings | `OPEN_SANDBOX_` |
| MinioSettings | `MINIO_` |
| LangfuseSettings | `LANGFUSE_` |
| BenchMarkSettings | `BENCHMARK_` |
| TavilySettings | `TAVILY_` |
| FeishuSettings | `FEISHU_` |
| MilvusSettings | `MILVUS_` |
| GraphDBSettings | `GRAPHDB_` |
| AgentSettings | `AGENT_` |

- Settings 实例在模块导入时创建；修改环境后不会自动重建已有实例。验证配置时先准备环境再导入。
- Agent 连接使用 `AGENT_SERVER_URL`，默认 `http://127.0.0.1:80`；`AGENT_TOKEN_SECRET` 默认空，调用签发/验证时要求至少 32 字节的随机密钥，调用端和 Server 必须一致。`AGENT_TOKEN_TTL_SECONDS` 默认 300 秒且必须大于零，只控制身份令牌期限，与 `langgraph.json` 的检查点 TTL 无关。导入不连接服务或签发令牌。
- `.env` 路径相对于运行目录，命令应从项目根目录执行。
- `NacosSettings.server_address` 移除末尾斜线；MinIO endpoint 不含协议，TLS 由 `secure` 控制，API 地址与控制台地址不能混用。
- MinIO 宿主地址用于客户端和交付 URL；`endpoint_in_sandbox` 用于沙箱内直传，两者不要求相同。
- 许多连接参数默认空字符串；默认值不表示已配置或已连通。需要参数的调用方应给出明确错误。
- 飞书读取、消息发送和事件监听共用 `feishu_settings.app_id/app_secret`；为空时 API 调用或监听启动抛出 `FeishuConfigurationError`，导入不检查连接、不发起网络请求。FastAPI lifespan 当前无条件启动监听，因此服务启动需要配置 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`；本地监听启动成功不代表远程连接或订阅就绪。
- `milvus_settings.uri` 默认 `http://127.0.0.1:19530`，`db_name` 默认 `agent_project`，分别对应 `MILVUS_URI`、`MILVUS_DB_NAME`。存储初始化负责创建缺失数据库；Settings 本身不连接或创建数据库。稠密索引配置及新集合的向量维度由 Nacos `rag_config` 提供。
- `graphdb_settings` 提供 `GRAPHDB_URL`（默认 `http://127.0.0.1:7200`）、`GRAPHDB_REPOSITORY`（默认 `agent-project`）、可选的 `GRAPHDB_USERNAME` / `GRAPHDB_PASSWORD` 和 `GRAPHDB_TIMEOUT`（默认 30 秒且大于零）。用户名和密码为字符串；查询及更新函数仅在两者均非空时发送 Basic Auth。导入不连接服务或创建仓库，不管理仓库规则集与一致性检查配置。

## 修改与验证

- 新配置沿用服务前缀，补充类型和必要的校验，同步 `.env.example`、消费者与相关说明；不要写入实际凭据。
- 改名、改默认值或改单位时核对所有调用方。Nacos TTL 的单位为秒；Langfuse trace retention 的单位为天。
- 用临时环境验证解析、默认值和非法值，不修改真实 `.env`。真实连通性需要单独验证，Settings 构造成功不代表服务可用。
