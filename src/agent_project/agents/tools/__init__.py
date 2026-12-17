from langchain_core.tools import BaseTool
from agent_project.agents.tools.time import get_current_time
from agent_project.agents.tools.web import fetch_url, web_search
from agent_project.agents.tools.deploy import deploy
from agent_project.agents.tools.get_bucket_file_url import get_bucket_file_url
from agent_project.agents.tools.milvus import milvus_query, milvus_search
from agent_project.domains.memory.tools import get_raw_message, list_raw_messages, search_raw_messages
from agent_project.agents.tools.ontology import ontology_query
from agent_project.agents.tools.workflow import get_workflow_status, list_workflows, run_workflow

_AVAILABLE_TOOLS: dict[str, BaseTool] = {
    "fetch_url": fetch_url,
    "web_search": web_search,
    "get_current_time": get_current_time,
    "deploy": deploy,
    "get_bucket_file_url": get_bucket_file_url,
    "milvus_search": milvus_search,
    "milvus_query": milvus_query,
    "get_raw_message": get_raw_message,
    "list_raw_messages": list_raw_messages,
    "search_raw_messages": search_raw_messages,
    "ontology_query": ontology_query,
    "run_workflow": run_workflow,
    "get_workflow_status": get_workflow_status,
    "list_workflows": list_workflows,
}

tools: list[BaseTool] = list(_AVAILABLE_TOOLS.values())


def get_tools(names: list[str]) -> list[BaseTool]:
    """根据工具名称列表返回对应的工具函数列表，未知名称会被忽略"""
    return [_AVAILABLE_TOOLS[name] for name in names if name in _AVAILABLE_TOOLS]
