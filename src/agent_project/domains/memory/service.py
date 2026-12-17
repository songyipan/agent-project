"""归档原始消息，并通过 Agent Server 按用户排队提取记忆。"""

import asyncio
from typing import cast
from uuid import NAMESPACE_URL, uuid5

from langchain_core.messages import BaseMessage, convert_to_messages
from langgraph_sdk import get_client
from langgraph_sdk.schema import Input

from agent_project.core.config.agent_settings import agent_settings
from agent_project.domains.memory.store import RawMessageInput, add_messages
from agent_project.core.security.agent_token import create_agent_token


async def save_memory(
    messages: list[RawMessageInput],
    user_id: str,
) -> asyncio.Task[None]:
    """等待归档完成，再启动记忆提取并返回 Task。

    归档失败时直接抛出，不启动提取。调用方可按需等待返回的 Task。
    """
    await archive_messages(messages, user_id)
    agent_messages = convert_to_messages([message.message for message in messages])
    return asyncio.create_task(extract_memory(agent_messages, user_id))


async def archive_messages(messages: list[RawMessageInput], user_id: str) -> list[str]:
    """按每批最多 100 条归档，按输入顺序返回消息 ID。

    user_id 由可信业务入口提供，消息实体由调用方构造。
    失败直接向上传播，已写入的批次保留，不自动回滚或重试。
    """
    message_ids: list[str] = []
    for start in range(0, len(messages), 100):
        message_ids.extend(
            await add_messages(messages[start : start + 100], user_id=user_id)
        )
    return message_ids


async def extract_memory(messages: list[BaseMessage], user_id: str) -> None:
    """等待本批记忆提取完成，也可由调用方用 asyncio.create_task 后台执行。

    user_id 必须来自可信业务入口。无论哪个 Agent 发起提取，同一用户
    都共用 Server 队列；Memory Agent 中间件在每轮开始时替换旧消息。
    空消息直接返回，失败和本地取消原样传播。
    已提交的 Server 运行在客户端断开后继续执行。
    """
    if not user_id.strip():
        raise ValueError("user_id 不能为空")
    if not messages:
        return

    thread_id = str(uuid5(NAMESPACE_URL, f"agent-project:user:{user_id}"))

    def headers() -> dict[str, str]:
        return {"Authorization": f"Bearer {create_agent_token(user_id)}"}

    async with get_client(
        url=agent_settings.server_url,
        api_key=None,
        headers=headers(),
    ) as client:
        await client.threads.create(thread_id=thread_id, if_exists="do_nothing")
        result = await client.runs.wait(
            thread_id,
            "memory_agent",
            input=cast(
                Input,
                {
                    "input_messages": [
                        message.model_dump(mode="json") for message in messages
                    ],
                },
            ),
            multitask_strategy="enqueue",
            on_disconnect="continue",
            headers=headers(),
        )
        if isinstance(result, dict) and "__interrupt__" in result:
            raise RuntimeError(f"memory_agent 运行意外中断: {result['__interrupt__']}")
