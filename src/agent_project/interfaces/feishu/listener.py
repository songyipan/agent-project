from agent_project.infra.feishu.event import feishu_event_listener
from agent_project.interfaces.feishu.card import card_handler
from agent_project.interfaces.feishu.message.message_handler import message_handler

HANDLERS = {
    "im.message.receive_v1": message_handler,
    "card.action.trigger": card_handler,
}


async def start_feishu_events() -> None:
    # 在 Agent Server 的异步启动逻辑中调用，注册时记录 Server 的事件循环。
    for event_name, handler in HANDLERS.items():
        feishu_event_listener.register(event_name, handler)
    feishu_event_listener.start_listener()  # 启动websocket连接


def cancel_feishu_events() -> None:
    """释放整个监听器；异步调用方需在线程中执行。"""
    feishu_event_listener.close()
