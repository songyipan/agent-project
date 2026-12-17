"""过滤表达式的组合边界与无状态游标；完整语法由 Milvus 校验。"""

import base64
import binascii
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent_project.domains.memory.store.models import MessageQueryError, _identifier


def literal(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def normalize_filter(filter_expr: str | None) -> str:
    if filter_expr is None:
        return ""
    if not isinstance(filter_expr, str):
        raise MessageQueryError("filter_expr 必须是字符串或 None")
    expr = filter_expr.strip()
    # 只校验表达式不能逃逸外层括号。不重写 Milvus 的函数、运算符或字段语法。
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    for index, char in enumerate(expr):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "([":
            stack.append(char)
        elif char in ")]":
            if not stack or stack.pop() != {")": "(", "]": "["}[char]:
                raise MessageQueryError("filter_expr 的括号不匹配")
        elif expr[index:index + 2] in ("//", "/*", "*/", "--"):
            raise MessageQueryError("filter_expr 不支持注释")
        elif char in "{};#\\" or (ord(char) < 32 and char not in "\n\r\t"):
            raise MessageQueryError("filter_expr 不支持模板占位符、注释、控制字符或语句分隔符")
    if quote or stack:
        raise MessageQueryError("filter_expr 的引号或括号未闭合")
    return expr


def scoped_filter(user_id: str, expr: str = "") -> str:
    _identifier(user_id)
    return f"user_id == {literal(user_id)}" + (f" and ({expr})" if expr else "")


def check_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MessageQueryError("limit 必须是 1～100 的整数")


def binding(*parts: object) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class Cursor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1] = 1
    kind: Literal["list", "search"]
    binding: str
    created_at: int = Field(default=0, ge=0, le=2**63 - 1)
    id: str = ""
    offset: int = Field(default=0, ge=0, le=16384)

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json().encode()).decode()


def decode_cursor(value: str | None, *, kind: Literal["list", "search"], expected: str) -> Cursor | None:
    if value is None:
        return None
    try:
        if not isinstance(value, str) or len(value) > 8192:
            raise ValueError("游标长度无效")
        data = base64.b64decode(value, altchars=b"-_", validate=True)
        cursor = Cursor.model_validate_json(data)
        if cursor.kind != kind or cursor.binding != expected:
            raise ValueError("游标与查询不匹配")
        if kind == "list":
            _identifier(cursor.id)
        return cursor
    except (ValueError, binascii.Error, ValidationError) as exc:
        raise MessageQueryError("cursor 无效或与当前用户、过滤条件、查询配置不匹配") from exc
