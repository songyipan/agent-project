"""验证交互输入、卡片更新和 handler 编排，不调用真实飞书。"""

import asyncio
import importlib
import json
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from agent_project.interfaces.feishu.card.validation import validate_callback
from agent_project.interfaces.feishu.card.update import update_card, update_error
from agent_project.core.contracts.card import (
    FORM_SUBMIT_ID, INTERACTION_ERROR_ID, INTERACTION_ID, SELECT_SUBMIT_ID,
    ApprovalInteraction, FormField, FormInteraction, SingleSelectInteraction, SelectOption, append_interaction,
    _create_interaction_form,
)
from agent_project.infra.feishu.api import Card, CardAPI, MessageAPI
from agent_project.infra.feishu.event.models import FeishuEvent, decode_event
from pydantic import JsonValue

handler_module = importlib.import_module("agent_project.interfaces.feishu.card.card_handler")


def make_event(body: dict[str, JsonValue]) -> FeishuEvent:
    return decode_event(json.dumps({
        "schema": "2.0",
        "header": {"event_type": "card.action.trigger", "event_id": "test-event"},
        "event": body,
    }).encode())


@pytest.mark.parametrize("form, valid", [
    ({}, False),
    ({"choice": "", "custom_text": " \n "}, False),
    ({"choice": "A"}, True),
    ({"custom_text": "自定义方案"}, True),
    ({"choice": "A", "custom_text": "自定义方案"}, True),
])
def test_custom_selection_requires_a_value(monkeypatch, form, valid):
    send = AsyncMock()
    monkeypatch.setattr(MessageAPI, "send_text", send)
    data = make_event({
        "operator": {"open_id": "ou_operator"},
        "action": {
            "value": {"kind": "single_select", "allow_custom": True},
            "form_value": form,
        },
    })
    expected = None if valid else "请至少选择一个选项，或填写自定义内容。"
    assert asyncio.run(validate_callback(data)) == expected
    send.assert_not_awaited()


@pytest.mark.parametrize("kind", ["approval", "single_select"])
def test_other_interactions_skip_custom_validation(monkeypatch, kind):
    send = AsyncMock()
    monkeypatch.setattr(MessageAPI, "send_text", send)
    data = make_event({
        "action": {"value": {"kind": kind, "allow_custom": False}},
    })
    assert asyncio.run(validate_callback(data)) is None
    send.assert_not_awaited()


@pytest.mark.parametrize("value, form, expected", [
    ({"kind": "approval", "decision": "approve"}, {}, "<font color='green'>✓ 已同意</font>"),
    ({"kind": "approval", "decision": "reject"}, {}, "<font color='red'>✗ 已拒绝</font>"),
    ({"kind": "single_select"}, {"choice": "A"}, "已选择：A"),
    ({"kind": "single_select", "allow_custom": True},
     {"choice": "A", "custom_text": "  自定义方案  "}, "已选择：自定义方案"),
    ({"kind": "single_select", "allow_custom": True},
     {"choice": "A", "custom_text": " \n "}, "已选择：A"),
    ({"kind": "single_select", "allow_custom": False},
     {"choice": "A", "custom_text": "忽略"}, "已选择：A"),
    ({"kind": "single_select", "allow_custom": True},
     {"custom_text": "<at>all</at> [x](url)"}, "已选择：&lt;at&gt;all&lt;/at&gt; \\[x\\]\\(url\\)"),
])
def test_update_replaces_only_interaction(monkeypatch, value, form, expected):
    convert = AsyncMock(return_value="card-id")
    update = AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", convert)
    monkeypatch.setattr(CardAPI, "update_element", update)
    data = make_event({
        "context": {"open_message_id": "om_card"},
        "action": {"value": {**value, "update_sequence": 8}, "form_value": form},
    })
    asyncio.run(update_card(data))
    convert.assert_awaited_once_with("om_card")
    update.assert_awaited_once_with(
        "card-id", INTERACTION_ID,
        {"tag": "markdown", "element_id": INTERACTION_ID, "content": expected},
        sequence=8,
    )


@pytest.mark.parametrize("sequence", [None, 0, True, "8", 2147483648])
def test_missing_or_invalid_sequence_does_not_update(monkeypatch, sequence):
    convert = AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", convert)
    data = make_event({
        "context": {"open_message_id": "om_card"},
        "action": {"value": {
            "kind": "approval", "decision": "approve", "update_sequence": sequence,
        }},
    })
    with pytest.raises(ValueError, match="update_sequence"):
        asyncio.run(update_card(data))
    convert.assert_not_awaited()


@pytest.mark.parametrize("interaction", [
    ApprovalInteraction(payload={"review": {"id": "test"}}),
    SingleSelectInteraction(options=[SelectOption(label="方案A", value="A")], allow_custom=True),
])
def test_append_finishes_stream_and_hands_off_next_sequence(monkeypatch, interaction):
    operations = []

    async def settings(*args, **kwargs):
        operations.append(("finish", kwargs["sequence"]))

    async def add(self, card_id, elements, **kwargs):
        operations.append(("append", kwargs["sequence"], elements))

    monkeypatch.setattr(CardAPI, "update_settings", settings)
    monkeypatch.setattr(CardAPI, "add_elements", add)
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    update = AsyncMock()
    monkeypatch.setattr(CardAPI, "update_element", update)
    card = Card("card-id", sequence=5)

    async def scenario():
        await append_interaction(card, interaction)
        assert operations[0] == ("finish", 6)
        assert operations[1][:2] == ("append", 7)
        assert card.sequence == 7
        form = operations[1][2][1]
        assert form["element_id"] == INTERACTION_ID
        if isinstance(interaction, SingleSelectInteraction):
            assert form["elements"][-2]["element_id"] == INTERACTION_ERROR_ID
            assert form["elements"][-2]["content"] == " "
            assert form["elements"][-1]["element_id"] == SELECT_SUBMIT_ID
        buttons = [element for element in form["elements"] if element["tag"] == "button"]
        for button in buttons:
            value = button["behaviors"][0]["value"]
            assert value["update_sequence"] == 8
            assert value["payload"] == interaction.payload
            if isinstance(interaction, SingleSelectInteraction):
                assert value["allow_custom"] is True
        # 只携带 JSON 穿过进程边界，不依赖原 Card 对象。
        value = json.loads(json.dumps(buttons[0]["behaviors"][0]["value"]))
        await update_card(make_event({
            "context": {"open_message_id": "om_card"},
            "action": {"value": value, "form_value": {"choice": "A"}},
        }))

    asyncio.run(scenario())
    assert update.await_args.kwargs["sequence"] == 8


def test_failed_validation_stops_before_update_and_business(monkeypatch):
    feedback = AsyncMock()
    monkeypatch.setattr(handler_module, "update_error", feedback)
    send = AsyncMock()
    update = AsyncMock()
    business = AsyncMock()
    monkeypatch.setattr(MessageAPI, "send_text", send)
    monkeypatch.setattr(handler_module, "update_card", update)
    monkeypatch.setattr(handler_module, "handle_business", business)
    event = decode_event(json.dumps({
        "schema": "2.0", "header": {"event_type": "card.action.trigger"},
        "event": {
            "operator": {"open_id": "ou_operator"},
            "action": {"value": {"kind": "single_select", "allow_custom": True}},
        },
    }).encode())
    asyncio.run(handler_module.card_handler(event))
    feedback.assert_awaited_once_with(event, "请至少选择一个选项，或填写自定义内容。")
    send.assert_not_awaited()
    update.assert_not_awaited()
    business.assert_not_awaited()


@pytest.mark.parametrize("fail_update", [False, True])
def test_handler_orders_validation_update_and_business(monkeypatch, fail_update):
    operations = []

    async def validate(data):
        assert data is event
        assert data.payload["header"]["tenant_key"] == "test-tenant"
        assert data.payload["extension"] == {"business": "完整信息"}
        operations.append("validate")
        return None

    async def update(data):
        assert data is event
        operations.append("update")
        if fail_update:
            raise RuntimeError("update failed")

    async def business(received):
        assert received is event
        operations.append("business")

    monkeypatch.setattr(handler_module, "validate_callback", validate)
    monkeypatch.setattr(handler_module, "update_card", update)
    monkeypatch.setattr(handler_module, "handle_business", business)
    event = decode_event(json.dumps({
        "schema": "2.0",
        "header": {"event_type": "card.action.trigger", "tenant_key": "test-tenant"},
        "event": {"operator": {"open_id": "ou_operator"}},
        "extension": {"business": "完整信息"},
    }).encode())
    if fail_update:
        with pytest.raises(RuntimeError, match="update failed"):
            asyncio.run(handler_module.card_handler(event))
        assert operations == ["validate", "update"]
    else:
        asyncio.run(handler_module.card_handler(event))
        assert operations == ["validate", "update", "business"]


def test_inline_errors_advance_sequence_until_valid_submission(monkeypatch):
    """两次空提交后再提交有效值；只修改错误区和按钮，不改写输入。"""
    batch = AsyncMock()
    update = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    monkeypatch.setattr(CardAPI, "batch_update", batch)
    monkeypatch.setattr(CardAPI, "update_element", update)
    monkeypatch.setattr(MessageAPI, "send_text", send)
    value = {
        "kind": "single_select", "allow_custom": True, "update_sequence": 8,
        "payload": {"review": "test"}, "extension": "保留",
    }

    async def scenario():
        nonlocal value
        for sequence in (8, 9):
            event = make_event({
                "operator": {"open_id": "ou_operator"},
                "context": {"open_message_id": "om_card"},
                "action": {"value": value, "form_value": {"choice": "", "custom_text": " "}},
            })
            original = json.loads(json.dumps(event.payload))
            await handler_module.card_handler(event)
            assert event.payload == original
            args = batch.await_args
            assert args.args[0] == "card-id"
            assert args.kwargs["sequence"] == sequence
            actions = args.args[1]
            assert len(actions) == 2
            assert all(action["action"] == "partial_update_element" for action in actions)
            error_params, button_params = [action["params"] for action in actions]
            assert error_params["element_id"] == INTERACTION_ERROR_ID
            assert "请至少选择一个选项" in error_params["partial_element"]["content"]
            assert button_params["element_id"] == SELECT_SUBMIT_ID
            assert set(button_params["partial_element"]) == {"behaviors"}
            next_value = button_params["partial_element"]["behaviors"][0]["value"]
            assert next_value == {**value, "update_sequence": sequence + 1}
            value = json.loads(json.dumps(next_value))
            update.assert_not_awaited()
            send.assert_not_awaited()

        event = make_event({
            "operator": {"open_id": "ou_operator"},
            "context": {"open_message_id": "om_card"},
            "action": {"value": value, "form_value": {"custom_text": "新方案"}},
        })
        await handler_module.card_handler(event)
        assert update.await_args.kwargs["sequence"] == 10
        assert update.await_args.args[1] == INTERACTION_ID
        assert update.await_args.args[2]["content"] == "已选择：新方案"
        send.assert_not_awaited()
        assert batch.await_count == 2

    asyncio.run(scenario())


def test_error_update_failure_propagates_without_business(monkeypatch):
    batch = AsyncMock(side_effect=RuntimeError("batch failed"))
    business = AsyncMock()
    update = AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    monkeypatch.setattr(CardAPI, "batch_update", batch)
    monkeypatch.setattr(handler_module, "handle_business", business)
    monkeypatch.setattr(handler_module, "update_card", update)
    event = make_event({
        "operator": {"open_id": "ou_operator"},
        "context": {"open_message_id": "om_card"},
        "action": {"value": {"kind": "single_select", "allow_custom": True, "update_sequence": 8}},
    })
    with pytest.raises(RuntimeError, match="batch failed"):
        asyncio.run(handler_module.card_handler(event))
    update.assert_not_awaited()
    business.assert_not_awaited()


def test_error_sequence_exhaustion_does_not_send(monkeypatch):
    convert = AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", convert)
    event = make_event({
        "context": {"open_message_id": "om_card"},
        "action": {"value": {"kind": "single_select", "update_sequence": 2147483647}},
    })
    with pytest.raises(ValueError, match="update_sequence"):
        asyncio.run(update_error(event, "请补填"))
    convert.assert_not_awaited()


@pytest.fixture
def form_interaction():
    return FormInteraction(
        fields=[
            FormField(name="customer", label="客户名称", type="text", required=True,
                      default="某某科技", placeholder="请输入客户名称"),
            FormField(name="notes", label="补充说明", type="textarea", default="已有说明"),
            FormField(name="product", label="产品", type="single_select", required=True,
                      options=[SelectOption(label="训推一体机", value="training")], default="training"),
        ],
        submit_label="确认需求", payload={"business": {"id": "test"}},
    )


def test_form_renders_fields_defaults_and_submit_metadata(form_interaction):
    snapshot = form_interaction.model_dump()
    form = _create_interaction_form(form_interaction, update_sequence=8)
    elements = form["elements"]
    assert form["tag"] == "form"
    assert elements[0]["content"] == "客户名称（必填）"
    fields = [item for item in elements if item["tag"] in ("input", "select_static")]
    assert [item["name"] for item in fields] == ["customer", "notes", "product"]
    assert fields[0]["input_type"] == "text"
    assert fields[0]["default_value"] == "某某科技"
    assert fields[0]["required"] is True
    assert fields[0]["placeholder"]["content"] == "请输入客户名称"
    assert fields[1]["input_type"] == "multiline_text"
    assert fields[1]["required"] is False
    assert fields[2]["initial_option"] == "training"
    assert fields[2]["options"] == [{"text": {"tag": "plain_text", "content": "训推一体机"}, "value": "training"}]
    assert elements[-2]["element_id"] == INTERACTION_ERROR_ID
    button = elements[-1]
    assert button["element_id"] == FORM_SUBMIT_ID
    assert button["form_action_type"] == "submit"
    assert button["text"]["content"] == "确认需求"
    value = button["behaviors"][0]["value"]
    assert value["kind"] == "form"
    assert value["fields"] == snapshot["fields"]
    assert value["update_sequence"] == 8
    value["payload"]["business"]["id"] = "changed"
    value["fields"][0]["label"] = "changed"
    assert form_interaction.model_dump() == snapshot


@pytest.mark.parametrize("values, error", [
    ({}, "客户名称"),
    ({"customer": "  ", "product": "training"}, "客户名称"),
    ({"customer": "客户", "product": "other"}, "有效选项"),
    ({"customer": "客户", "product": ["training"]}, "文本"),
    ({"customer": "客户", "product": "training", "notes": False}, "文本"),
    ({"customer": "客户", "product": "training", "extra": "不允许"}, "未定义"),
    ({"customer": "客户", "product": "training"}, None),
    ({"customer": "客户", "product": "training", "notes": None}, None),
])
def test_form_submission_validation(form_interaction, values, error):
    value = _create_interaction_form(form_interaction, update_sequence=8)["elements"][-1]["behaviors"][0]["value"]
    event = make_event({"action": {"value": value, "form_value": values}})
    snapshot = deepcopy(event.payload)
    actual = asyncio.run(validate_callback(event))
    assert actual is None if error is None else error in actual
    assert event.payload == snapshot


def test_form_error_retry_then_result_preserves_inputs(monkeypatch, form_interaction):
    batch, update = AsyncMock(), AsyncMock()
    monkeypatch.setattr(CardAPI, "id_from_message", AsyncMock(return_value="card-id"))
    monkeypatch.setattr(CardAPI, "batch_update", batch)
    monkeypatch.setattr(CardAPI, "update_element", update)
    value = _create_interaction_form(form_interaction, update_sequence=8)["elements"][-1]["behaviors"][0]["value"]

    async def run():
        nonlocal value
        for sequence in (8, 9):
            event = make_event({
                "operator": {"open_id": "ou_operator"}, "context": {"open_message_id": "om_card"},
                "action": {"value": value, "form_value": {"customer": "", "notes": "保留内容"}},
            })
            snapshot = deepcopy(event.payload)
            await handler_module.card_handler(event)
            assert event.payload == snapshot
            assert batch.await_args.kwargs["sequence"] == sequence
            changes = batch.await_args.args[1]
            assert [change["params"]["element_id"] for change in changes] == [INTERACTION_ERROR_ID, FORM_SUBMIT_ID]
            next_value = changes[1]["params"]["partial_element"]["behaviors"][0]["value"]
            assert next_value == {**value, "update_sequence": sequence + 1}
            value = next_value
            update.assert_not_awaited()
        event = make_event({
            "operator": {"open_id": "ou_operator"}, "context": {"open_message_id": "om_card"},
            "action": {"value": value, "form_value": {
                "customer": "<at>all</at> [x](url)", "product": "training", "notes": "一行\n第二行",
            }},
        })
        await handler_module.card_handler(event)
        assert update.await_args.kwargs["sequence"] == 10
        content = update.await_args.args[2]["content"]
        assert "产品：训推一体机" in content
        assert "补充说明：一行\n第二行" in content
        assert "&lt;at&gt;all&lt;/at&gt;" in content
        assert "[x](url)" not in content

    asyncio.run(run())


@pytest.mark.parametrize("name", ["submit_form", "interaction_form", " "])
def test_form_rejects_conflicting_or_blank_field_names(name):
    with pytest.raises(ValueError):
        FormField(name=name, label="名称", type="text")
