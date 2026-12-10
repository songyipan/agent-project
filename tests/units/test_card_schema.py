import asyncio

import pytest
from pydantic import ValidationError

from deal_pilot.event.message.card_schema import (
    CONTENT_ID,
    INTERACTION_ERROR_ID,
    INTERACTION_ID,
    SELECT_SUBMIT_ID,
    ApprovalInteraction,
    SelectOption,
    SingleSelectInteraction,
    append_interaction,
    create_card_json,
)


class FakeCard:
    def __init__(self, sequence: int = 3):
        self.sequence = sequence
        self.calls: list[str] = []
        self.elements = None

    async def finish(self):
        self.calls.append("finish")
        self.sequence += 1

    async def add_elements(self, elements, *, placement, target_element_id):
        self.calls.append("add")
        self.elements = elements
        assert placement == "insert_after"
        assert target_element_id == CONTENT_ID
        self.sequence += 1


def test_default_card_has_no_interaction_area():
    body = create_card_json()["body"]
    assert isinstance(body, dict)
    elements = body["elements"]
    assert isinstance(elements, list)
    assert [item.get("tag") for item in elements] == ["markdown", "hr", "markdown"]
    assert [item.get("element_id") for item in elements] == ["status", None, "answer"]
    assert "form" not in [item.get("tag") for item in elements]
    assert elements[-1]["content"] == " "


def test_append_reserves_the_sequence_after_finish_and_insert():
    card = FakeCard()
    payload = {"ticket": 1}
    interaction = ApprovalInteraction(payload=payload)

    asyncio.run(append_interaction(card, interaction))

    assert card.calls == ["finish", "add"]
    divider, form = card.elements
    assert divider == {"tag": "hr"}
    assert form["element_id"] == INTERACTION_ID
    assert form["direction"] == "horizontal"
    approve, reject = form["elements"]
    assert approve["name"] == "approve"
    assert reject["type"] == "danger"
    assert approve["behaviors"][0]["value"]["update_sequence"] == 6
    assert approve["behaviors"][0]["value"]["payload"] == {"ticket": 1}
    payload["ticket"] = 2
    assert approve["behaviors"][0]["value"]["payload"] == {"ticket": 1}


def test_custom_select_keeps_choice_optional_and_reserves_error_slot():
    card = FakeCard(sequence=0)
    asyncio.run(append_interaction(card, SingleSelectInteraction(
        options=[SelectOption(label="方案A", value="A"), SelectOption(label="方案B", value="B")],
        placeholder="请选择一个方案",
        allow_custom=True,
        payload={"a": "1"},
    )))
    form = card.elements[1]
    choice, note, custom, error, submit = form["elements"]
    assert choice["name"] == "choice"
    assert choice["required"] is False
    assert choice["placeholder"]["content"] == "请选择一个方案"
    assert [item["value"] for item in choice["options"]] == ["A", "B"]
    assert custom["name"] == "custom_text"
    assert custom["required"] is False
    assert error["element_id"] == INTERACTION_ERROR_ID
    assert submit["element_id"] == SELECT_SUBMIT_ID
    value = submit["behaviors"][0]["value"]
    assert value == {
        "kind": "single_select", "allow_custom": True, "update_sequence": 3, "payload": {"a": "1"},
    }


def test_required_select_rejects_duplicate_values():
    with pytest.raises(ValidationError):
        SingleSelectInteraction(options=[
            SelectOption(label="甲", value="A"),
            SelectOption(label="乙", value="A"),
        ])
    card = FakeCard(sequence=2147483645)
    with pytest.raises(ValueError, match="sequence"):
        asyncio.run(append_interaction(card, ApprovalInteraction()))
    assert card.calls == []
