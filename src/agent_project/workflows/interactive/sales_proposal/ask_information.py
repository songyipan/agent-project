"""信息表单节点：每个接收人独立中断，回答由图的 reducer 汇总。"""

from typing import cast

from langgraph.types import interrupt
from pydantic import JsonValue

from agent_project.agents.proposal_info_agent import ProposalQuestion
from agent_project.core.contracts.card import FormInteraction
from agent_project.workflows.interactive.ask_user.spec import parse_answer
from agent_project.workflows.interactive.sales_proposal.state import InformationTask


async def ask_information(state: InformationTask) -> dict[str, dict[str, dict[str, JsonValue]]]:
    questions = [ProposalQuestion.model_validate(question) for question in state["questions"]]
    form = FormInteraction(fields=[field for question in questions for field in question.fields])
    payload = {
        "stage": "collect_information", "open_id": state["open_id"], "title": state["title"],
        "content": "\n\n".join(f"{q.question}\n\n原因：{q.reason}" for q in questions),
        "fields": [field.model_dump(mode="json") for field in form.fields],
    }
    answer = parse_answer(interrupt(payload))
    if answer["kind"] != "form":
        raise ValueError("报价信息补全必须提交表单")
    values = cast(dict[str, JsonValue], answer["values"])
    error = form.validate_values(values)
    if error is not None:
        raise ValueError(error)
    return {"answers": {state["open_id"]: {
        "open_id": state["open_id"],
        "questions": [question.model_dump(mode="json") for question in questions],
        "values": values,
    }}}
