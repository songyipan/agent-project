"""原始消息存储的输入与分页结果；身份由可信调用方单独传入。"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 512:
        raise ValueError("标识必须非空且不超过 512 UTF-8 字节")
    return value


Identifier = Annotated[str, AfterValidator(_identifier)]


class RawMessageInput(BaseModel):
    """id 必须稳定且全局唯一；message 接收完整消息的 JSON 字典。

    LangChain 消息可通过 message.model_dump(mode="json") 传入。
    created_at 为消息首次产生的 UTC 毫秒时间，重试不能重新生成。
    """

    model_config = ConfigDict(extra="forbid")

    id: Identifier
    thread_id: Identifier
    run_id: Identifier | None = None
    agent_name: Identifier
    agent_scope: Identifier = "main"
    sequence: int = Field(ge=0, le=2**63 - 1, strict=True)
    role: Literal["user", "assistant", "tool", "system"]
    message_type: Identifier
    created_at: int = Field(ge=0, le=2**63 - 1, strict=True)
    message: dict[str, JsonValue]


class RawMessage(RawMessageInput):
    user_id: Identifier
    text: str


class MessageSearchResult(BaseModel):
    message: RawMessage
    score: float


class MessagePage(BaseModel):
    items: list[RawMessage]
    next_cursor: str | None = None


class MessageSearchPage(BaseModel):
    items: list[MessageSearchResult]
    next_cursor: str | None = None


class MessageConflictError(ValueError):
    """同一 ID 已对应不同消息；原记录保持不变。"""


class MessageQueryError(ValueError):
    """可由调用者修正的过滤表达式、分页或查询参数错误。"""
