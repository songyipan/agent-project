"""通用执行入口支持的工作流及其定义。"""

from typing import Literal

from deal_pilot.graphs.ontology_update.spec import spec as ontology_update_spec
from deal_pilot.graphs.workflow.spec import WorkflowSpec

type WorkflowName = Literal["ontology_update"]

WORKFLOWS: dict[WorkflowName, WorkflowSpec] = {
    "ontology_update": ontology_update_spec,
}
