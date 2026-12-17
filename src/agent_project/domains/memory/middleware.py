"""记忆中间件：读取索引、保存消息，并在记忆提取完成后按需裁剪。"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from time import time_ns
from typing import Annotated, Any, Literal, NotRequired, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    Runtime,
)
from langchain.agents.middleware.types import (
    ModelCallResult,
    PrivateStateAttr,
)
from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages import BaseMessage
from langchain_core.messages.utils import count_tokens_approximately
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command, Overwrite
from pydantic import BaseModel, Field

from agent_project.infra.sandbox.backend import SandboxBackend
from agent_project.domains.memory.prompts import MEMORY_SYSTEM_PROMPT
from agent_project.domains.memory.service import save_memory
from agent_project.domains.memory.store import RawMessageInput
from agent_project.domains.memory.tools import (
    get_raw_message,
    list_raw_messages,
    search_raw_messages,
)
from agent_project.core.context import get_user_id


class MemoryState(AgentState):

    # 每轮开始读取一次，本轮各次模型调用复用。
    memory_index: Annotated[str, PrivateStateAttr]

    # 最后成功归档且出现在 state.messages 中的源消息 ID，缺省为 None。
    # 用于跳过已归档历史；不指向临时注入消息，归档成功才推进。
    last_archived_message_id: NotRequired[Annotated[str | None, PrivateStateAttr]]

    # 下一条归档消息的序号，缺省为 0；归档成功才推进。
    next_archive_sequence: NotRequired[Annotated[int, PrivateStateAttr]]


class MemoryConfig(BaseModel):
    trim_threshold_tokens: int = Field(default=30000, gt=0)
    enable_trim: bool = Field(default=True)
    agent_name: str = Field(default="main_agent")


class MemoryMiddleware(AgentMiddleware[MemoryState]):
    """注入记忆说明、补充消息时间，并在轮末保存记忆及按需裁剪。"""

    state_schema = MemoryState
    tools = [get_raw_message, list_raw_messages, search_raw_messages]

    def __init__(self, *, config: MemoryConfig | None = None) -> None:
        if config is None:
            config = MemoryConfig()
        self.config = config

    async def abefore_agent(
        self, state: MemoryState, runtime: Runtime
    ) -> dict[str, Any]:
        memory_index = await self._read_memory_index()
        return {
            "messages": self._add_created_at(state["messages"]),
            "memory_index": memory_index,
        }

    async def _read_memory_index(self) -> str:
        """从当前认证用户的沙箱读取完整记忆总索引。"""
        files = await SandboxBackend().adownload_files(["/root/memory/INDEX.md"])
        result = files[0]
        if result.error is not None or result.content is None:
            raise RuntimeError(f"读取记忆总索引失败：{result.error}")
        return result.content.decode("utf-8")

    async def aafter_model(
        self, state: MemoryState, runtime: Runtime
    ) -> dict[str, Any]:
        return {"messages": self._add_created_at(state["messages"])}

    async def aafter_agent(
        self, state: MemoryState, runtime: Runtime
    ) -> dict[str, Any] | None:
        user_id = get_user_id()
        messages = self._to_raw_messages(state, runtime, user_id)
        if not messages:
            return None
        task = await save_memory(messages, user_id)
        update: dict[str, Any] = {
            "last_archived_message_id": messages[-1].message["id"],
            "next_archive_sequence": messages[-1].sequence + 1,
        }
        if self._should_trim(state):
            await task
            update.update(self._trim_messages(state))
        return update

    def _should_trim(self, state: MemoryState) -> bool:
        if not self.config.enable_trim:
            return False
        # 单次调用的上下文用量，不累加历史调用的 Token 消耗。
        last_ai = next(
            (message for message in reversed(state["messages"]) if isinstance(message, AIMessage)),
            None,
        )
        tokens = (
            last_ai.usage_metadata["total_tokens"]
            if last_ai is not None and last_ai.usage_metadata is not None
            else count_tokens_approximately(state["messages"])
        )
        return tokens >= self.config.trim_threshold_tokens

    def _trim_messages(self, state: MemoryState) -> dict[str, Any]:
        """用占位消息替换此前轮次，保留本轮完整消息及系统消息。"""
        last_id = state.get("last_archived_message_id")
        if not last_id:
            return {}
        messages = state["messages"]
        start = [message.id for message in messages].index(last_id) + 1
        placeholder = HumanMessage(
            id=str(uuid4()),
            content="此前轮次的消息已删除，相关信息请通过记忆索引和原始消息查询工具获取。",
            additional_kwargs={
                "type": "history_placeholder",
                "created_at": time_ns() // 1_000_000,
            },
        )
        system_messages = [message for message in messages[:start] if isinstance(message, SystemMessage)]
        return {"messages": Overwrite([*system_messages, placeholder, *messages[start:]])}

    def _to_raw_messages(
        self, state: MemoryState, runtime: Runtime, user_id: str
    ) -> list[RawMessageInput]:
        """转换上次归档位置之后的非系统消息，复用消息中已有的时间。"""
        messages = state["messages"]
        start = 0
        if last_id := state.get("last_archived_message_id"):
            start = [message.id for message in messages].index(last_id) + 1
        pending = [
            message for message in messages[start:]
            if not isinstance(message, SystemMessage)
            and message.additional_kwargs.get("type") != "history_placeholder"
        ]
        if not pending:
            return []
        info = runtime.execution_info
        if info is None or not info.thread_id:
            raise RuntimeError("保存记忆需要当前线程 ID")
        # 去掉当前钩子的节点任务段，保留所属 Agent 图的命名空间。
        scope = info.checkpoint_ns.rpartition("|")[0] or "main"
        roles: dict[str, Literal["user", "assistant", "tool"]] = {
            "human": "user", "ai": "assistant", "tool": "tool",
        }
        records: list[RawMessageInput] = []
        for sequence, message in enumerate(pending, state.get("next_archive_sequence", 0)):
            if not message.id:
                raise ValueError("归档消息缺少 ID")
            # 同一源消息可能出现在不同用户、线程或子 Agent 中。
            identity = json.dumps([
                user_id, info.thread_id, self.config.agent_name, scope, message.id,
            ], ensure_ascii=False)
            records.append(RawMessageInput(
                id=str(uuid5(NAMESPACE_URL, identity)),
                thread_id=info.thread_id,
                run_id=info.run_id,
                agent_name=self.config.agent_name,
                agent_scope=scope,
                sequence=sequence,
                role=roles[message.type],
                message_type=message.additional_kwargs.get("type", "user"),
                created_at=message.additional_kwargs.get("created_at", time_ns() // 1_000_000),
                message=message.model_dump(mode="json"),
            ))
        return records

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelCallResult]],
    ) -> ModelCallResult:
        request = self._append_system_prompt(request)
        return await handler(self._append_memory_index(request))

    def _append_memory_index(self, request: ModelRequest) -> ModelRequest:
        """只追加到本次请求末尾，不把索引消息写入对话历史。"""
        message = HumanMessage(
            content=cast(MemoryState, request.state)["memory_index"],
            additional_kwargs={"type": "memory"},
        )
        return request.override(messages=[*request.messages, message])

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        response = await handler(request)
        # 框架没有 after_tool，在工具返回后补时间。
        if isinstance(response, ToolMessage):
            return self._add_created_at([response])[0]
        if isinstance(response.update, dict) and "messages" in response.update:
            return replace(response, update={
                **response.update,
                "messages": self._add_created_at(response.update["messages"]),
            })
        return response

    def _add_created_at[MessageT: BaseMessage](
        self, messages: list[MessageT]
    ) -> list[MessageT]:
        """没有时间就补当前 UTC 毫秒时间，已有时间保持不变。"""
        created_at = time_ns() // 1_000_000
        return [
            message.model_copy(update={
                "additional_kwargs": {**message.additional_kwargs, "created_at": created_at},
            })
            if "created_at" not in message.additional_kwargs else message
            for message in messages
        ]

    def _append_system_prompt(self, request: ModelRequest) -> ModelRequest:
        """保留原系统提示词，仅在本次模型请求中追加记忆使用说明。"""
        original = request.system_message
        if original is None:
            system = SystemMessage(content=MEMORY_SYSTEM_PROMPT)
        elif isinstance(original.content, str):
            system = original.model_copy(
                update={"content": original.content + "\n\n" + MEMORY_SYSTEM_PROMPT}
            )
        else:
            system = original.model_copy(
                update={
                    "content": [
                        *original.content,
                        {"type": "text", "text": MEMORY_SYSTEM_PROMPT},
                    ]
                }
            )
        return request.override(system_message=system)
