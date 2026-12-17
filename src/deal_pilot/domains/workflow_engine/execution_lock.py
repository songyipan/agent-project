"""同一进程内按工作流线程串行处理提交、运行和卡片发送。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from weakref import WeakValueDictionary


@dataclass
class _ExecutionLock:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    owner: asyncio.Task | None = None


_locks: WeakValueDictionary[str, _ExecutionLock] = WeakValueDictionary()


@asynccontextmanager
async def workflow_lock(thread_id: str) -> AsyncIterator[None]:
    """允许同一 Task 嵌套；等待者保留强引用，无等待者时自动释放锁记录。"""
    entry = _locks.get(thread_id)
    if entry is None:
        entry = _ExecutionLock()
        _locks[thread_id] = entry
    task = asyncio.current_task()
    if task is not None and entry.owner is task:
        yield
        return
    async with entry.lock:
        entry.owner = task
        try:
            yield
        finally:
            entry.owner = None
