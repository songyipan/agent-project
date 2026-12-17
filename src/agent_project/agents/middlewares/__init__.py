"""业务对话 Agent 共用的中间件，各 Agent 的业务中间件另行提供。"""

from langchain.agents.middleware import AgentMiddleware

from agent_project.agents.middlewares.structured_message import structured_message


def get_common_middlewares() -> list[AgentMiddleware]:
    """放在业务中间件之后，统一处理它们注入的消息。"""
    return [structured_message]
