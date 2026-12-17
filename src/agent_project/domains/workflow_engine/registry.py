"""通用执行入口支持的工作流及其定义。"""

from typing import Literal

from agent_project.workflows.interactive.ask_user.spec import spec as ask_user_spec
from agent_project.workflows.interactive.ontology_update.spec import spec as ontology_update_spec
from agent_project.workflows.interactive.sales_proposal.spec import spec as sales_proposal_spec
from agent_project.domains.workflow_engine.spec import WorkflowSpec

type WorkflowName = Literal["ontology_update", "ask_user", "sales_proposal"]

WORKFLOWS: dict[WorkflowName, WorkflowSpec] = {
    "ask_user": ask_user_spec,
    "ontology_update": ontology_update_spec,
    "sales_proposal": sales_proposal_spec,
}
