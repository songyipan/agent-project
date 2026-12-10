from typing import Literal, NotRequired, TypedDict

from pydantic import JsonValue


class OntologyUpdateInput(TypedDict):
    title: str
    """本次更新的审核标题。"""
    sparql: str
    """等待审核和执行的 SPARQL Update 语句。"""
    description: str
    """本次更新想要完成的事情。"""
    supervisor_open_id: str
    fde_open_id: str
    requester_open_id: str
    """发起流程的用户 OpenID，由可信业务入口提供。"""
    skip_self_review: NotRequired[bool]
    """审核员与发起人相同时是否跳过该步审核，默认 False。"""


class OntologyUpdateState(OntologyUpdateInput):
    requester_info: NotRequired[dict[str, JsonValue]]
    """初始化节点从飞书读取的发起人资料。"""
    fde_info: NotRequired[dict[str, JsonValue]]
    """初始化节点从飞书读取的 FDE 审核员资料。"""
    supervisor_info: NotRequired[dict[str, JsonValue]]
    """初始化节点从飞书读取的主管审核员资料。"""
    status: NotRequired[Literal[
        "initialized", "fde_approved", "fde_skipped",
        "supervisor_approved", "supervisor_skipped", "rejected", "completed",
    ]]
