"""提供共享工作流的启动、恢复、状态记录与查询功能。"""

import asyncio
import json
from copy import deepcopy
from datetime import datetime
from typing import TypedDict, cast
from zoneinfo import ZoneInfo

from langgraph_sdk import get_client
from langgraph_sdk.client import LangGraphClient
from langgraph_sdk.schema import Command, Input
from pydantic import JsonValue

from agent_project.core.config.agent_settings import agent_settings
from agent_project.core.contracts.card import (
    CONTENT_ID,
    STATUS_ID,
    append_interaction,
    create_card_json,
)
from agent_project.infra.feishu.api import Card
from agent_project.infra.feishu.event import FeishuEvent
from agent_project.domains.workflow_engine.registry import WORKFLOWS, WorkflowName
from agent_project.domains.workflow_engine.execution_lock import workflow_lock
from agent_project.domains.workflow_engine.interrupt_cards import get_sent_card, record_sent_card
from agent_project.core.security.agent_token import create_agent_token
from agent_project.core.context import get_thread_id

_WORKFLOW_USER_ID = "shared_workflow"


class WorkflowSummary(TypedDict):
    thread_id: str
    workflow_name: str
    title: str
    description: str
    started_at: str


class WorkflowPage(TypedDict):
    items: list[WorkflowSummary]
    next_offset: int | None


def _validate_input(workflow_name: WorkflowName, input: dict[str, JsonValue]) -> None:
    """检查注册名称和输入容器，再委托工作流校验业务字段；异常直接传播。"""
    if not isinstance(workflow_name, str) or workflow_name not in WORKFLOWS:
        raise ValueError(f"不支持的工作流名称：{workflow_name}")
    if not isinstance(input, dict):
        raise ValueError("input 必须是字典")
    WORKFLOWS[workflow_name].validate_input(input)


def _get_client() -> LangGraphClient:
    """以固定共享身份创建客户端，使用 SDK 默认超时配置。"""
    if not agent_settings.server_url.startswith(("http://", "https://")):
        raise ValueError("AGENT_SERVER_URL 必须为 HTTP(S) 地址")
    token = create_agent_token(_WORKFLOW_USER_ID)
    return get_client(
        url=agent_settings.server_url,
        headers={"Authorization": f"Bearer {token}"},
    )


async def record_workflow_status(
    message: str,
    thread_id: str | None = None,
) -> None:
    """追加带北京时间的状态信息，未传线程 ID 时读取当前图执行上下文。

    固定使用 shared_workflow 身份及同名 namespace，以 thread_id 为 key，
    value 为 {"content": 完整文本}。首次写入创建记录，后续以 Markdown
    分割线连接新旧内容。调用方组织业务文案，本函数不推进工作流。

    参数无效或无法取得线程 ID 时抛 ValueError；已有记录格式错误抛
    TypeError，配置、网络及取消异常直接传播。每次调用独立管理 SDK 客户端。
    读取后写回不是原子追加，调用方须串行记录同一线程；不提供并发写入
    保护或重试幂等保证。此函数仅供可信业务代码调用。
    """
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message 必须是非空字符串")
    if thread_id is None:
        thread_id = get_thread_id()
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("无法取得有效的 thread_id，请显式传入或在图执行上下文中调用")
    namespace = (_WORKFLOW_USER_ID,)
    async with _get_client() as client:
        item = await client.store.get_item(namespace, key=thread_id)
        content = ""
        if item is not None:
            value = item["value"]
            if not isinstance(value, dict) or not isinstance(value.get("content"), str):
                raise TypeError("工作流状态记录的 content 必须是字符串")
            content = value["content"]
        timestamp = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(
            sep=" ",
            timespec="seconds",
        )
        entry = f"{timestamp}\n\n{message}"
        content = f"{content}\n\n---\n\n{entry}" if content else entry
        await client.store.put_item(
            namespace, key=thread_id, value={"content": content}
        )


async def get_workflow_status(thread_id: str | None = None) -> str | None:
    """读取线程已保存的完整状态文本，无记录时返回 None。

    未传线程 ID 时从当前图执行上下文读取；无有效 ID 抛 ValueError。
    返回共享 Store 中的 content 原文，不推断状态、不查询实时运行信息，
    不创建记录或刷新 TTL。已有 content 非字符串抛 TypeError，配置、网络
    及取消异常直接传播。仅供可信业务代码调用，不核验业务参与人权限。
    """
    if thread_id is None:
        thread_id = get_thread_id()
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("无法取得有效的 thread_id，请显式传入或在图执行上下文中调用")
    async with _get_client() as client:
        item = await client.store.get_item(
            (_WORKFLOW_USER_ID,),
            key=thread_id,
            refresh_ttl=False,
        )
    if item is None:
        return None
    value = item["value"]
    if not isinstance(value, dict) or not isinstance(value.get("content"), str):
        raise TypeError("工作流状态记录的 content 必须是字符串")
    return value["content"]


async def list_workflows(
    open_id: str, *, limit: int = 20, offset: int = 0,
) -> WorkflowPage:
    """分页查询关联用户的工作流，按线程创建时间从新到旧排列。

    使用共享身份查询线程元数据，不读取图状态或修改记录。
    next_offset 为 None 表示没有下一页；分页期间新增/删除线程可能导致
    偏移变化，不提供跨页快照。旧线程未记录关联信息，不自动回填。
    open_id 是查找条件，不是详情查询授权规则。
    """
    if not isinstance(open_id, str) or not open_id.strip():
        raise ValueError("open_id 必须是非空字符串")
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("limit 必须为 1～100，offset 不能小于 0")
    async with _get_client() as client:
        threads = await client.threads.search(
            metadata={"related_users": {open_id: True}},
            limit=limit + 1,
            offset=offset,
            sort_by="created_at",
            sort_order="desc",
            select=["thread_id", "created_at", "metadata"],
        )
    items: list[WorkflowSummary] = []
    for thread in threads[:limit]:
        metadata = thread["metadata"] or {}
        fields = {name: metadata.get(name) for name in ("workflow_name", "title", "description")}
        if any(not isinstance(value, str) for value in fields.values()):
            raise TypeError("工作流基本信息的名称、标题和描述必须是字符串")
        started_at = thread["created_at"]
        items.append({
            "thread_id": thread["thread_id"],
            "workflow_name": cast(str, fields["workflow_name"]),
            "title": cast(str, fields["title"]),
            "description": cast(str, fields["description"]),
            "started_at": started_at.isoformat() if isinstance(started_at, datetime) else started_at,
        })
    return {"items": items, "next_offset": offset + limit if len(threads) > limit else None}


async def run_workflow(
    workflow_name: WorkflowName,
    input: dict[str, JsonValue],
    *,
    card: Card | None = None,
) -> str:
    """创建工作流实例并安排本地后台任务，返回 thread_id。

    Args:
        workflow_name: 本接口支持且已在 Server 注册的工作流名称，
            运行时检查注册表，未知名称抛出
            ValueError。输入校验委托对应 WorkflowSpec.validate_input。
        input: JSON 可序列化的业务输入，具体结构和必填项由工作流定义。
            本体更新的 requester_open_id 由可信业务入口填入，表示业务
            发起人，不用于 Server 认证或线程归属。
        card: 本轮中断可复用的标准卡片，未传时按中断配置新建并发送。
            调用方保证它已发送给当前处理人、尚未追加交互区，并在调用前
            停止且等待所有更新；交接后不能再更新或 finish。仅限同一事件循环。

    Returns:
        新建实例的 thread_id，供后续查询和恢复。返回表示线程已创建、
        本地后台任务已安排，不保证
        Server 此刻已接收到运行请求，也不表示流程已经完成。

    错误约定：
        校验、线程创建及启动记录失败直接抛出；启动记录失败时保留已创建线程，
        不安排后台运行。后台提交或执行异常在任务内传播，
        异常及完成信息写入共享 Store，中断信息由具体图记录。取消保持传播，不自动重新提交。
        连接中断或本地取消不代表远程停止，结果不明时应先核查原线程。

    调用边界：
        每次调用创建独立线程，以 shared_workflow 身份访问 Server。
        输入在提交前深拷贝，避免调用方返回后修改后台正在使用的数据。
        标题、描述及关联用户由 Spec 根据完整输入取得。
        创建线程时同时保存工作流名称、标题、描述及关联用户，创建时间作为发起时间；
        随后记录完整初始输入，再安排执行。关联不表示收到卡片或已审核。
        调用方需运行在持续存活的事件循环中；本地后台任务不跨进程重启恢复。
        中断后生成并发送或更新交互卡片；可调用 resume_workflow 恢复原线程。
        审核回调已由 event/card 接入；共享 Store 已记录本轮状态，可通过 get_workflow_status 查询记录文本。
    """
    _validate_input(workflow_name, input)
    inputs = deepcopy(input)
    title, description = WORKFLOWS[workflow_name].get_title_and_description(inputs)
    for field, value in (("title", title), ("description", description)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"get_title_and_description 返回的 {field} 必须是非空字符串")
    open_ids = WORKFLOWS[workflow_name].get_related_open_ids(inputs)
    if not isinstance(open_ids, list) or any(
        not isinstance(open_id, str) or not open_id.strip() for open_id in open_ids
    ):
        raise ValueError("get_related_open_ids 必须返回非空字符串组成的列表")
    async with _get_client() as client:
        thread = await client.threads.create(metadata={
            "workflow_name": workflow_name,
            "title": title,
            "description": description,
            "related_users": dict.fromkeys(open_ids, True),
        })
    thread_id = thread["thread_id"]
    await record_workflow_status(
        f"工作流「{workflow_name}」启动：线程已创建，等待执行。\n\n"
        f"初始图状态：\n```json\n{json.dumps(inputs, ensure_ascii=False, indent=2)}\n```",
        thread_id=thread_id,
    )
    asyncio.create_task(
        _execute_workflow_run(workflow_name, thread_id, input=inputs, card=card),
        name=f"workflow:{workflow_name}:{thread_id}",
    )
    return thread_id


async def resume_workflow(
    workflow_name: WorkflowName,
    thread_id: str,
    event: FeishuEvent,
    *,
    wait: bool = False,
) -> None:
    """恢复原线程；默认安排后台任务，wait=True 等待本轮推进及卡片处理完成。

    接收完整飞书事件，内部调用对应 WorkflowSpec.build_command(event) 转为 SDK 命令。
    调用方须先核验操作人、线程所属工作流及待处理中断；本函数检查注册名称、
    线程 ID 和事件类型，业务提交值由 Spec 校验，不查询线程或验证业务权限。
    卡片回调在按线程持锁时使用 wait=True，防止后续提交在前次推进期间被拒绝。
    转换失败直接抛出，不安排任务；转换结果深拷贝后交给统一执行逻辑，
    不创建线程或复用上一轮审核卡片。
    默认后台调用需持续存活的事件循环；执行和卡片异常保持传播，尚无异常收集。
    """
    if not isinstance(workflow_name, str) or workflow_name not in WORKFLOWS:
        raise ValueError(f"不支持的工作流名称：{workflow_name}")
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id 必须是非空字符串")
    if not isinstance(event, FeishuEvent):
        raise ValueError("event 必须是 FeishuEvent")
    command = deepcopy(WORKFLOWS[workflow_name].build_command(event))
    if wait:
        await _execute_workflow_run(workflow_name, thread_id, command=command)
        return
    asyncio.create_task(
        _execute_workflow_run(workflow_name, thread_id, command=command),
        name=f"workflow:{workflow_name}:{thread_id}",
    )


async def _execute_workflow_run(
    workflow_name: WorkflowName,
    thread_id: str,
    *,
    input: dict[str, JsonValue] | None = None,
    command: Command | None = None,
    card: Card | None = None,
) -> dict[str, JsonValue]:
    """同一进程内串行推进同一线程，避免并发恢复与发卡发生冲突。"""
    async with workflow_lock(thread_id):
        return await _execute_workflow_run_locked(
            workflow_name, thread_id, input=input, command=command, card=card,
        )


async def _execute_workflow_run_locked(
    workflow_name: WorkflowName,
    thread_id: str,
    *,
    input: dict[str, JsonValue] | None = None,
    command: Command | None = None,
    card: Card | None = None,
) -> dict[str, JsonValue]:
    """首次执行和恢复共用的一轮推进及结果处理入口。

    workflow_name 显式传入，避免为取得名称额外查询线程。
    input 与 command 必须且只能提供一个；首次执行使用 input，恢复使用
    command。函数自行签发共享身份 Token 并管理客户端生命周期，避免
    外层入口返回时关闭后台任务正在使用的客户端。
    command 使用 SDK 的 Command 字典，例如 {"resume": True}；恢复入口
    的业务调用方负责核验操作人、待处理中断及提交值，本函数不创建线程或校验初始输入。

    runs.wait 返回本轮输出，包含可能存在的 __interrupt__；不把审核拒绝
    视为执行异常。SDK、HTTP、卡片及取消异常保持传播。中断后调用 spec.build_card
    并发送或更新交互卡片；异常及结束输出追加到共享 Store，中断信息由具体图记录，当前不会自动恢复中断。
    记录失败直接抛出；处理异常时若记录也失败，仍抛原异常并链接记录异常。
    card 的交接要求同 run_workflow，仅用于本轮唯一中断；多个中断须分别新建卡片。
    无中断时不操作传入的卡片；后续只给尚无持久化发卡记录的新中断创建卡片。
    由外层入口直接安排后台任务，本函数不创建额外任务。
    """
    if (input is None) == (command is None):
        raise ValueError("input 和 command 必须且只能提供一个")
    phase = "提交或等待图执行"
    try:
        async with _get_client() as client:
            result = await client.runs.wait(
                thread_id,
                workflow_name,
                input=cast(Input, input) if input is not None else None,
                command=command,
                multitask_strategy="reject",
                on_disconnect="continue",
                raise_error=True,
            )
        phase = "处理图输出"
        if not isinstance(result, dict):
            raise TypeError("工作流输出必须是字典")
        interrupts = result.get("__interrupt__")
        if interrupts:
            if not isinstance(interrupts, list):
                raise ValueError("__interrupt__ 必须是列表")
            if card is not None and len(interrupts) != 1:
                raise ValueError("复用卡片时本轮必须只有一个中断")
            for pending in interrupts:
                phase = "处理中断信息"
                if not isinstance(pending, dict) or not isinstance(
                    pending.get("value"), dict
                ):
                    raise ValueError("中断 value 必须是字典")
                interrupt_id = pending.get("id")
                if not isinstance(interrupt_id, str) or not interrupt_id.strip():
                    raise ValueError("中断缺少有效的 id")
                config = WORKFLOWS[workflow_name].build_card(pending["value"])
                phase = "查询中断卡片记录"
                if await get_sent_card(thread_id, interrupt_id) is not None:
                    continue
                phase = "发送或更新中断卡片"
                interaction = config.interaction.model_copy(deep=True)
                interaction.payload.update(
                    {
                        "workflow_name": workflow_name,
                        "thread_id": thread_id,
                        "interrupt_id": interrupt_id,
                    }
                )
                current_card = card
                if current_card is None:
                    current_card = await Card.create(
                        create_card_json(content=config.content),
                        receive_id=config.open_id,
                    )
                else:
                    await current_card.patch_element(
                        CONTENT_ID, {"content": config.content}
                    )
                await current_card.patch_element(
                    STATUS_ID,
                    {"content": f"<font color='grey'>{config.status}</font>"},
                )
                await append_interaction(current_card, interaction)
                phase = "记录中断卡片"
                await record_sent_card(thread_id, interrupt_id, current_card.card_id)
            # TODO: 记录本轮中断对应的待办。
        else:
            phase = "记录完成状态"
            await record_workflow_status(
                f"工作流「{workflow_name}」已执行完成。\n执行结果：\n"
                f"{json.dumps(result, ensure_ascii=False, indent=2)}",
                thread_id=thread_id,
            )
        return cast(dict[str, JsonValue], result)
    except (Exception, asyncio.CancelledError) as error:
        if phase == "记录完成状态":
            raise
        if isinstance(error, asyncio.CancelledError):
            message = f"工作流「{workflow_name}」在{phase}期间，本地任务被取消；不代表远端图已停止。"
        else:
            message = (
                f"工作流「{workflow_name}」在{phase}时发生异常："
                f"{type(error).__name__}: {error}"
            )
            if phase == "提交或等待图执行":
                message += "\n若为提交或连接异常，远端执行结果可能未知，需核查原线程。"
        try:
            await record_workflow_status(message, thread_id=thread_id)
        except Exception as record_error:
            raise error from record_error
        raise
