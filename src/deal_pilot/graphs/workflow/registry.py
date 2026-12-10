"""通用执行入口支持的工作流及其定义。"""

from typing import Literal

from deal_pilot.graphs.ask_user.spec import spec as ask_user_spec
from deal_pilot.graphs.ontology_update.spec import spec as ontology_update_spec
from deal_pilot.graphs.workflow.spec import WorkflowSpec

type WorkflowName = Literal["ontology_update", "ask_user"]

WORKFLOWS: dict[WorkflowName, WorkflowSpec] = {
    "ask_user": ask_user_spec,
    "ontology_update": ontology_update_spec,
}
