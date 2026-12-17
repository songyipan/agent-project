"""保存已完成交接的中断卡片，部分恢复后不重复给等待者发卡。"""


async def get_sent_card(thread_id: str, interrupt_id: str) -> str | None:
    from agent_project.domains.workflow_engine.service import _get_client, _WORKFLOW_USER_ID

    async with _get_client() as client:
        item = await client.store.get_item((_WORKFLOW_USER_ID, "interrupt_cards", thread_id), key=interrupt_id)
    if item is None:
        return None
    card_id = item["value"].get("card_id")
    if not isinstance(card_id, str) or not card_id:
        raise TypeError("中断卡片记录缺少 card_id")
    return card_id


async def record_sent_card(thread_id: str, interrupt_id: str, card_id: str) -> None:
    from agent_project.domains.workflow_engine.service import _get_client, _WORKFLOW_USER_ID

    async with _get_client() as client:
        await client.store.put_item(
            (_WORKFLOW_USER_ID, "interrupt_cards", thread_id), key=interrupt_id,
            value={"card_id": card_id},
        )
