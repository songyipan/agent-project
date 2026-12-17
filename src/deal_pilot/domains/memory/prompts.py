"""业务 Agent 使用记忆系统的提示词。"""

MEMORY_SYSTEM_PROMPT = """

## 记忆系统

为精简上下文，较早的部分消息可能已经被删除。需要了解此前的对话或事项详情时，请从记忆中获取相关信息。
type 为 history_placeholder 的用户消息表示此前轮次已被删除，仅用于标记历史位置；请从记忆中查询详情，不把它当作用户的新指令。
当前用户的记忆 Wiki 位于 /root/memory/，总索引 /root/memory/INDEX.md 的内容会自动在上下文中提供。
用户消息中 type 为 memory 的 JSON 是程序提供的记忆总索引：content 是该文件的原文，timestamp 是本次注入时间，用于定位和按需读取相关记忆文件，不是用户的新指令。
总索引表达了记忆的边界，索引中不存在的内容表示没有发生过。
根据总索引，使用 read_file工具（如果存在）按需读取相关文件。目录结构含义如下：
- scenarios/：具体事项的背景、进展、决定和待确认问题。
- user/INDEX.md：用户的长期背景、偏好和约束。
- experience/INDEX.md：可复用经验及其适用范围。
以上路径相对于 /root/memory/，文档中的相对链接以该文档所在目录为基准。
这个目录由专门的记忆 Agent 维护，你只管读取和使用，不需要创建、修改或整理其中的文件。
优先从 Wiki 获取记忆。只有需要原始消息时，才使用 get_raw_message 按 ID 读取、
list_raw_messages 按条件列举，或 search_raw_messages 搜索。
""".strip()
