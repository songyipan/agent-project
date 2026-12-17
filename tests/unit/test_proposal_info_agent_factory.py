"""本地假模型验证报价信息补全、检索委派和可复用表单输出。"""

import asyncio
import importlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import JsonValue, ValidationError

from agent_project.agents.proposal_info_agent import (
    ProposalData, ProposalInfoAgentFactory, ProposalInfoResponse, ProposalQuestion,
)
from agent_project.agents.retrieve_agent import RetrieveAgentFactory
from agent_project.infra.nacos.nacos_schemas import AgentSpec
from agent_project.core.contracts.card import FormField, FormInteraction, SelectOption

factories = importlib.import_module("agent_project.agents.base.agent_factory")
retrieve = importlib.import_module("agent_project.agents.retrieve_agent")


class ToolModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any) -> "ToolModel":
        return self


def proposal_data() -> dict[str, Any]:
    """可直接用于生成报价的完整示例，不使用未知占位值。"""
    return {
        "supplier": "示例供应商", "project_name": "企业知识问答项目",
        "quote_number": "DRAFT-20261126-001", "version": "V1",
        "issue_date": "2026-11-26", "valid_until": "2026-12-26",
        "customer": {
            "customer_name": "示例客户", "contact_name": "张先生", "contact_info": "demo@example.com",
            "requirements": "内网知识问答", "usage_scale": "峰值八并发", "budget": "20万元",
            "delivery_requirements": "内网部署，合同签订后四周交付",
        },
        "summary": "提供内网知识问答能力",
        "configuration": [{"name": "部署方式", "value": "两台训推一体机"}],
        "selection_basis": "示例配置手册及已确认负载", "solution_conditions": "现场供电网络满足配置手册要求",
        "items": [{"name": "训推一体机", "code": "DEMO-01", "specification": "示例标准配置",
                   "quantity": 2, "unit": "台", "unit_price": 80000, "amount": 160000}],
        "total_amount": 160000, "price_notes": "人民币含税价，无折扣",
        "payment_terms": "按已确认的阶段付款安排执行",
        "delivery_plan": [{"stage": "安装交付", "period": "合同签订后四周内", "description": "两台设备安装与调试"}],
        "acceptance": "客户提供测试数据，完成已约定的功能验收", "support": "一年硬件保修",
        "exclusions": "不含机房改造", "commercial_terms": "无额外商务约定",
    }


def response(with_questions: bool = True) -> ProposalInfoResponse:
    data = proposal_data()
    if with_questions:
        data["customer"]["usage_scale"] = None
        data["payment_terms"] = None
        data["items"][0]["quantity"] = None
        data["items"][0]["amount"] = None
        data["total_amount"] = None
    return ProposalInfoResponse(
        proposal=ProposalData.model_validate(data),
        information=(
            "客户需要内网部署，现有配置测算超预算，范围与负载待确认。付款政策提供两种候选安排（来源：示例付款政策），尚未选定。"
            if with_questions else "已有材料和用户答复已合并：峰值八并发，采用按阶段付款，依据为用户已确认的答复。"
        ),
        questions=[
            ProposalQuestion(
                role="sales_owner",
                question="现有配置测算超预算，请核实客户本期必需的能力、高峰负载，以及可以调整的范围或交期。",
                reason="需由销售负责人核实客户取舍；答案会同时影响需求、配置数量和交付计划，不能直接删减必要项目。",
                fields=[
                    FormField(name="scope_tradeoffs", label="必需能力与可调整范围、交期", type="textarea", required=True),
                    FormField(name="peak_concurrency", label="峰值同时处理的请求数", type="text", required=True),
                ],
            ),
            ProposalQuestion(
                role="sales_supervisor",
                question="公司侧允许本项目采用哪种付款安排？",
                reason="示例付款政策提供两个候选安排，需要销售主管明确本项目允许的商务条件。",
                fields=[FormField(name="payment_terms", label="付款安排", type="single_select", required=True, options=[
                    SelectOption(label="预付后交付", value="prepaid"),
                    SelectOption(label="按阶段付款", value="staged"),
                ])],
            ),
        ] if with_questions else [],
    )


def message(payload: dict[str, Any], call_id: str = "result-1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{
        "id": call_id, "name": "ProposalInfoResponse", "args": payload,
    }])


@pytest.mark.parametrize("with_questions", [True, False])
def test_structured_information_and_form(monkeypatch: pytest.MonkeyPatch, with_questions: bool) -> None:
    expected = response(with_questions)
    get_spec = AsyncMock(return_value=AgentSpec(name="proposal_info_agent"))
    monkeypatch.setattr(factories, "get_agent_spec", get_spec)
    factory = ProposalInfoAgentFactory()
    monkeypatch.setattr(factory, "_get_model", lambda: ToolModel(responses=[message(expected.model_dump(mode="json"))]))

    async def run() -> dict[str, Any]:
        agent = await factory.factory()
        return await agent.ainvoke({"messages": [{"role": "user", "content": "补全这条销售线索"}]})

    result = asyncio.run(run())["structured_response"]
    assert isinstance(result, ProposalInfoResponse)
    assert result == expected
    assert set(result.model_dump()) == {"proposal", "information", "questions"}
    get_spec.assert_awaited_once_with("proposal_info_agent")
    if with_questions:
        assert result.questions[0].role == "sales_owner"
        assert len(result.questions[0].fields) == 2
        assert result.questions[1].role == "sales_supervisor"
        form = FormInteraction(fields=[f for q in result.questions for f in q.fields])
        answers: dict[str, JsonValue] = {"scope_tradeoffs": "保留知识问答，允许分期部署", "peak_concurrency": "8", "payment_terms": "staged"}
        assert form.validate_values(answers) is None
        assert form.validate_values({**answers, "payment_terms": "unknown"}) is not None


@pytest.mark.parametrize("invalid_case", [
    "missing_questions", "blank_information", "duplicate_names", "missing_options",
    "missing_role", "unknown_role", "empty_fields",
])
def test_invalid_output_is_retried(monkeypatch: pytest.MonkeyPatch, invalid_case: str) -> None:
    expected = response()
    invalid = expected.model_dump(mode="json")
    if invalid_case == "missing_questions":
        del invalid["questions"]
    elif invalid_case == "blank_information":
        invalid["information"] = "  "
    elif invalid_case == "duplicate_names":
        invalid["questions"][1]["fields"][0]["name"] = invalid["questions"][0]["fields"][0]["name"]
    elif invalid_case == "missing_options":
        invalid["questions"][1]["fields"][0]["options"] = []
    elif invalid_case == "missing_role":
        del invalid["questions"][0]["role"]
    elif invalid_case == "unknown_role":
        invalid["questions"][0]["role"] = "ou_some_person"
    else:
        invalid["questions"][0]["fields"] = []
    monkeypatch.setattr(factories, "get_agent_spec", AsyncMock(return_value=AgentSpec(name="proposal_info_agent")))
    factory = ProposalInfoAgentFactory()
    monkeypatch.setattr(factory, "_get_model", lambda: ToolModel(responses=[
        message(invalid, "invalid-1"), message(expected.model_dump(mode="json")),
    ]))

    async def run() -> dict[str, Any]:
        agent = await factory.factory()
        return await agent.ainvoke({"messages": [{"role": "user", "content": "整理材料和待询问问题"}]})

    result = asyncio.run(run())
    assert result["structured_response"] == expected
    error = next(m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "invalid-1")
    expected_error = {
        "missing_questions": "questions",
        "blank_information": "information",
        "duplicate_names": "字段 name 不能重复",
        "missing_options": "单选字段必须提供至少一个选项",
        "missing_role": "role",
        "unknown_role": "role",
        "empty_fields": "fields",
    }[invalid_case]
    assert expected_error in error.text


@pytest.mark.parametrize("query_count", [1, 2])
def test_delegates_retrieval_before_returning_questions(monkeypatch: pytest.MonkeyPatch, query_count: int) -> None:
    expected = response()
    retrieval = {
        "status": "partial", "answer": "付款政策提供两种候选安排，尚需选择。",
        "sources": [{"title": "示例付款政策", "url": None}], "gaps": ["本项目选择哪种付款安排"],
    }
    get_spec = AsyncMock(side_effect=lambda name, **kwargs: AgentSpec(
        name=name, description="查询企业资料",
        subagents=["retrieve_agent"] if name == "proposal_info_agent" else [],
    ))
    monkeypatch.setattr(factories, "get_agent_spec", get_spec)
    monkeypatch.setattr(retrieve, "get_agent_spec", get_spec)
    child = RetrieveAgentFactory()
    monkeypatch.setattr(child, "get_business_middlewares", lambda: [])
    monkeypatch.setattr(child, "_get_model", lambda: ToolModel(responses=[AIMessage(content="", tool_calls=[{
        "id": "retrieved-1", "name": "RetrieveResponse", "args": retrieval,
    }])]))
    monkeypatch.setattr(retrieve, "factory", child.factory)
    parent = ProposalInfoAgentFactory()
    monkeypatch.setattr(parent, "_get_model", lambda: ToolModel(responses=[
        AIMessage(content="", tool_calls=[{
            "id": f"task-{index}", "name": "task",
            "args": {"subagent_type": "retrieve_agent", "description": query},
        } for index, query in enumerate([
            "理解标准付款政策与项目付款安排的区别", "查询适用的付款安排和条件",
        ][:query_count])]),
        message(expected.model_dump(mode="json")),
    ]))

    async def run() -> dict[str, Any]:
        agent = await parent.factory()
        return await agent.ainvoke({"messages": [{"role": "user", "content": "查询付款政策，补全报价信息"}]})

    result = asyncio.run(run())
    reports = [m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id.startswith("task-")]
    assert len(reports) == query_count
    assert all(json.loads(report.text) == retrieval for report in reports)
    assert result["structured_response"] == expected
    assert get_spec.await_args_list[0].args == ("proposal_info_agent",)


def test_proposal_contract_matches_delivery_schema() -> None:
    """除中间态允许 null 外，字段及约束必须与最终报价 Schema 保持一致。"""
    path = Path(__file__).resolve().parents[2] / "assets/skills/sales-proposal/assets/schema.json"
    target = json.loads(path.read_text())
    actual = ProposalData.model_json_schema()

    def normalize(value: Any, definitions: dict[str, Any]) -> Any:
        if isinstance(value, list):
            return [normalize(item, definitions) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            return normalize(definitions[value["$ref"].split("/")[-1]], definitions)
        if "anyOf" in value:
            branches = [branch for branch in value["anyOf"] if branch != {"type": "null"}]
            assert len(branches) == 1
            return normalize(branches[0], definitions)
        return {key: normalize(item, definitions) for key, item in value.items()
                if key not in {"$defs", "$schema", "title", "description"}}

    assert normalize(actual, actual["$defs"]) == normalize(target, target["$defs"])


def test_partial_proposal_requires_questions() -> None:
    payload = response().model_dump(mode="json")
    payload["questions"] = []
    with pytest.raises(ValidationError, match="proposal.customer.usage_scale"):
        ProposalInfoResponse.model_validate(payload)


def test_answer_updates_proposal_to_complete_json() -> None:
    before = response()
    payload = before.model_dump(mode="json")
    payload["proposal"] = proposal_data()
    payload["questions"] = []
    after = ProposalInfoResponse.model_validate(payload)
    assert before.proposal.items is not None and before.proposal.items[0].quantity is None
    assert after.proposal.model_dump(mode="json") == proposal_data()
    assert after.questions == []


@pytest.mark.parametrize("change", ["missing_key", "unknown_key", "blank_value", "invalid_date", "empty_items", "negative_price"])
def test_rejects_invalid_proposal_values(change: str) -> None:
    data = proposal_data()
    if change == "missing_key":
        del data["supplier"]
    elif change == "unknown_key":
        data["unexpected"] = "额外字段"
    elif change == "blank_value":
        data["items"][0]["code"] = "  "
    elif change == "invalid_date":
        data["valid_until"] = "2026-02-30"
    elif change == "empty_items":
        data["items"] = []
    else:
        data["items"][0]["unit_price"] = -1
    with pytest.raises(ValidationError):
        ProposalData.model_validate(data)
