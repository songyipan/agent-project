"""通用执行入口支持的工作流及其定义。"""

from typing import Literal

from deal_pilot.workflows.interactive.ask_user.spec import spec as ask_user_spec
from deal_pilot.workflows.interactive.ontology_update.spec import spec as ontology_update_spec
from deal_pilot.workflows.interactive.sales_proposal.spec import spec as sales_proposal_spec
from deal_pilot.domains.workflow_engine.spec import WorkflowSpec

type WorkflowName = Literal["ontology_update", "ask_user", "sales_proposal"]

WORKFLOWS: dict[WorkflowName, WorkflowSpec] = {
    "ask_user": ask_user_spec,
    "ontology_update": ontology_update_spec,
    "sales_proposal": sales_proposal_spec,
}
