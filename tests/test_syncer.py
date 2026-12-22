"""Unit tests for the bidirectional synchronization logic."""

import logging
from itertools import permutations
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components.todo import TodoListEntityFeature
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.todo_sync.const import (
    CONF_LIST_A,
    CONF_LIST_B,
    CONF_SPLIT_TITLE,
    CONF_TITLE_SPLIT_MODE,
    TITLE_SPLIT_MODE_COLON,
    TITLE_SPLIT_MODE_HYPHEN,
    TITLE_SPLIT_MODE_LEGACY,
    TITLE_SPLIT_MODE_NONE,
)
from custom_components.todo_sync.policy import MAX_RETRY_SECONDS, RETRY_SECONDS
from custom_components.todo_sync.storage import TodoSyncStorage
from custom_components.todo_sync.syncer import (
    TodoSyncer,
    _DuplicateCleanupError,
    _InvalidItemIdentityError,
    _TodoListReadError,
    _TitleNormalizationError,
    _TodoServiceCallError,
    _UnsupportedTodoOperationError,
    _identity,
)


@pytest.fixture
def syncer(hass):
    entry = MockConfigEntry(
        domain="todo_sync",
        data={CONF_LIST_A: "todo.a", CONF_LIST_B: "todo.b"},
    )
    instance = TodoSyncer(hass, entry)
    instance._store._store.async_save = AsyncMock()
    instance._store._store.async_delay_save = Mock()
    return instance


@pytest.mark.asyncio
async def test_fetch_requests_open_items_only(syncer):
    response = {
        "todo.a": {
            "items": [
                {"summary": "Milk", "status": "needs_action", "uid": "open"}
            ]
        }
    }
    with patch.object(
        type(syncer.hass.services), "async_call", autospec=True
    ) as async_call:
        async_call.return_value = response

        items = await syncer._fetch("todo.a")

    assert items == response["todo.a"]["items"]
    async_call.assert_awaited_once_with(
        syncer.hass.services,
        "todo",
        "get_items",
        {"entity_id": "todo.a"},
        blocking=True,
        return_response=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_items", [None, {}, "not-a-list"])
async def test_fetch_rejects_invalid_items_response(syncer, invalid_items):
    response = {"todo.a": {"items": invalid_items}}
    with patch.object(
        type(syncer.hass.services), "async_call", autospec=True
    ) as async_call:
        async_call.return_value = response

        with pytest.raises(ValueError, match="items"):
            await syncer._fetch("todo.a")


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_entity", ["todo.a", "todo.b"])
async def test_invalid_list_response_keeps_snapshot_and_does_not_apply_changes(
    syncer, failed_entity
):
    old = item("Milk")
    syncer._snapshot = {_identity("Milk", ""): old}

    async def get_items(_services, _domain, _service, data, **_kwargs):
        entity_id = data["entity_id"]
        items = None if entity_id == failed_entity else [
            {"summary": "Milk", "status": "needs_action", "description": ""}
        ]
        return {entity_id: {"items": items}}

    syncer._apply = AsyncMock()
    with patch.object(
        type(syncer.hass.services), "async_call", autospec=True,
        side_effect=get_items,
    ):
        with pytest.raises(_TodoListReadError, match=failed_entity):
            await syncer._sync("todo.a")

    assert syncer._snapshot == {_identity("Milk", ""): old}
    syncer._apply.assert_not_awaited()
    syncer._store._store.async_save.assert_not_awaited()


def item(name, status="needs_action", description="", title=None):
    return {
        "title": name if title is None else title,
        "name": name,
        "status": status,
        "description": description,
    }



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service", "feature", "data"),
    [
        (
            "add_item",
            TodoListEntityFeature.CREATE_TODO_ITEM,
            {"entity_id": "todo.a", "item": "Milk"},
        ),
        (
            "update_item",
            TodoListEntityFeature.UPDATE_TODO_ITEM,
            {"entity_id": "todo.a", "item": "milk-uid", "status": "completed"},
        ),
        (
            "remove_item",
            TodoListEntityFeature.DELETE_TODO_ITEM,
            {"entity_id": "todo.a", "item": "milk-uid"},
        ),
    ],
)
@pytest.mark.parametrize("supported", [True, False])
async def test_call_checks_explicit_write_capabilities(
    syncer, hass, service, feature, data, supported
):
    hass.states.async_set(
        "todo.a",
        "0",
        attributes={"supported_features": int(feature) if supported else 0},
    )
    with patch.object(type(syncer.hass.services), "async_call", autospec=True) as call:
        if supported:
            await syncer._call(service, data)
            call.assert_awaited_once_with(
                syncer.hass.services, "todo", service, data, blocking=True
            )
        else:
            with pytest.raises(_UnsupportedTodoOperationError) as err:
                await syncer._call(service, data)
            assert err.value.service == service
            assert err.value.feature == feature
            call.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "attributes",
    [
        {},
        {"supported_features": None},
        {"supported_features": "unknown"},
    ],
)
@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("add_item", {"entity_id": "todo.a", "item": "Milk"}),
        ("update_item", {"entity_id": "todo.a", "item": "milk-uid", "status": "completed"}),
        ("remove_item", {"entity_id": "todo.a", "item": "milk-uid"}),
    ],
)
async def test_call_does_not_assume_missing_or_invalid_capabilities_are_unsupported(
    syncer, hass, attributes, service, data
):
    hass.states.async_set("todo.a", "0", attributes=attributes)
    with patch.object(type(syncer.hass.services), "async_call", autospec=True) as call:
        await syncer._call(service, data)
    call.assert_awaited_once_with(
        syncer.hass.services, "todo", service, data, blocking=True
    )


@pytest.mark.asyncio
async def test_call_checks_description_feature_when_description_is_sent(syncer, hass):
    hass.states.async_set(
        "todo.a",
        "0",
        attributes={
            "supported_features": int(TodoListEntityFeature.CREATE_TODO_ITEM)
        },
    )
    data = {"entity_id": "todo.a", "item": "Milk", "description": "1 litre"}

    with patch.object(type(syncer.hass.services), "async_call", autospec=True) as call:
        with pytest.raises(_UnsupportedTodoOperationError) as err:
            await syncer._call("add_item", data)

    assert err.value.feature == TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    call.assert_not_awaited()


def test_missing_capability_metadata_preserves_native_descriptions(syncer, hass):
    hass.states.async_set("todo.a", "0", attributes={})

    assert syncer._supports_description("todo.a") is None
    assert syncer._title("todo.a", "Milk", "1 litre") == "Milk"
    assert syncer._parse(
        "todo.a",
        [{"summary": "Milk", "description": "1 litre", "status": "needs_action"}],
    ) == {
        _identity("Milk", "1 litre"): {
            "title": "Milk",
            "name": "Milk",
            "status": "needs_action",
            "description": "1 litre",
        }
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current", "service", "expected_data"),
    [
        (
            {},
            "add_item",
            {"entity_id": "todo.a", "item": "Milk", "description": "1 litre"},
        ),
        (
            {_identity("Milk", "1 litre"): item("Milk")},
            "update_item",
            {"entity_id": "todo.a", "item": "Milk", "description": "1 litre"},
        ),
    ],
)
async def test_apply_sends_native_description_when_capability_metadata_is_missing(
    syncer, hass, current, service, expected_data
):
    hass.states.async_set("todo.a", "0", attributes={})
    target = item("Milk", description="1 litre")

    with patch.object(
        type(syncer.hass.services), "async_call", autospec=True
    ) as call:
        await syncer._apply("todo.a", current, _identity("Milk", "1 litre"), target)

    call.assert_awaited_once_with(
        syncer.hass.services, "todo", service, expected_data, blocking=True
    )


@pytest.mark.asyncio
async def test_apply_surfaces_native_description_write_failure_when_metadata_is_missing(
    syncer, hass
):
    hass.states.async_set("todo.a", "0", attributes={})

    with patch.object(
        type(syncer.hass.services),
        "async_call",
        autospec=True,
        side_effect=RuntimeError("description write failed"),
    ) as call:
        with pytest.raises(RuntimeError, match="description write failed"):
            await syncer._apply(
                "todo.a",
                {},
                _identity("Milk", "1 litre"),
                item("Milk", description="1 litre"),
            )

    call.assert_awaited_once_with(
        syncer.hass.services,
        "todo",
        "add_item",
        {"entity_id": "todo.a", "item": "Milk", "description": "1 litre"},
        blocking=True,
    )


def test_pending_write_masks_stale_destination_read_until_provider_catches_up(syncer):
    key = _identity("Milk", "")
    before = item("Milk")
    expected = None
    syncer._track_pending_write("todo.b", key, before, expected)
    items_a = {}
    items_b = {key: before}

    syncer._resolve_pending_writes(items_a, items_b)

    assert key not in items_b
    assert syncer._pending_key("todo.b", key) in syncer._pending_writes

    # Once the provider reflects the removal, the expectation is acknowledged.
    syncer._resolve_pending_writes(items_a, items_b)
    assert syncer._pending_writes == {}


def test_pending_write_does_not_hide_a_genuine_conflicting_edit(syncer):
    key = _identity("Milk", "")
    before = item("Milk")
    expected = None
    genuine_edit = item("Milk", description="oat")
    syncer._track_pending_write("todo.b", key, before, expected)
    items_a = {}
    items_b = {key: genuine_edit}

    syncer._resolve_pending_writes(items_a, items_b)

    assert items_b[key] == genuine_edit
    assert syncer._pending_writes == {}


def test_pending_write_expires(syncer):
    key = _identity("Milk", "")
    syncer._track_pending_write("todo.b", key, item("Milk"), None)
    pending_id = syncer._pending_key("todo.b", key)
    syncer._pending_writes[pending_id]["expires"] = 0

    syncer._resolve_pending_writes({}, {key: item("Milk")})

    assert syncer._pending_writes == {}


@pytest.mark.asyncio
async def test_unchanged_store_payload_is_not_written(syncer):
    syncer._store.set_loaded_data(syncer._store_data())

    await syncer._save_store()

    syncer._store._store.async_save.assert_not_awaited()


def test_split_title_uses_first_word_as_identity(syncer):
    assert syncer._split_title("Milch 0,5 l") == ("Milch", "0,5 l")
    assert syncer._split_title("Eier 10") == ("Eier", "10")
    assert syncer._split_title("gelbe Tomaten") == ("gelbe", "Tomaten")
    assert syncer._split_title("rote Zwiebeln") == ("rote", "Zwiebeln")
    assert syncer._split_title("Buttermilch") == ("Buttermilch", "")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Pizza 4 Käse", ("Pizza", "4 Käse")),
        ("Pizza 4 Stagioni", ("Pizza", "4 Stagioni")),
        ("Formel 1", ("Formel", "1")),
        ("Windows 11 Pro", ("Windows", "11 Pro")),
        ("gelbe Tomaten", ("gelbe", "Tomaten")),
        ("rote Zwiebeln", ("rote", "Zwiebeln")),
    ],
)
def test_split_title_uses_first_word_for_numbered_and_text_details(syncer, title, expected):
    assert syncer._split_title(title) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Milch 3", ("Milch", "3")),
        ("Käse 200 g", ("Käse", "200 g")),
        ("Milch 0,5l", ("Milch", "0,5l")),
        ("Wasser 1,5 l", ("Wasser", "1,5 l")),
    ],
)
def test_split_title_extracts_numeric_quantities(syncer, title, expected):
    assert syncer._split_title(title) == expected


@pytest.mark.parametrize(
    ("mode", "title", "expected"),
    [
        (TITLE_SPLIT_MODE_LEGACY, "Red Peppers 5", ("Red", "Peppers 5")),
        (TITLE_SPLIT_MODE_NONE, "Red Peppers 5", ("Red Peppers 5", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers - 5 - organic", ("Red Peppers", "5 - organic")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers-5", ("Red Peppers-5", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers -5", ("Red Peppers -5", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers- 5", ("Red Peppers- 5", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk", ("Low-fat milk", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk - 2L", ("Low-fat milk", "2L")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk  -  2L", ("Low-fat milk", "2L")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk -2L", ("Low-fat milk -2L", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk- 2L", ("Low-fat milk- 2L", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Low-fat milk-2L", ("Low-fat milk-2L", "")),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers : 5 : organic", ("Red Peppers", "5 : organic")),
        (TITLE_SPLIT_MODE_COLON, "AC:DC", ("AC:DC", "")),
        (TITLE_SPLIT_MODE_COLON, "AC:DC : Back in Black", ("AC:DC", "Back in Black")),
        (TITLE_SPLIT_MODE_COLON, "AC:DC  :  Back in Black", ("AC:DC", "Back in Black")),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers: 5", ("Red Peppers: 5", "")),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers:5", ("Red Peppers:5", "")),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers : 5", ("Red Peppers", "5")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers", ("Red Peppers", "")),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers", ("Red Peppers", "")),
        (TITLE_SPLIT_MODE_HYPHEN, " - 5", ("- 5", "")),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers - ", ("Red Peppers -", "")),
    ],
)
def test_split_title_supports_configured_modes(syncer, mode, title, expected):
    syncer.title_split_mode = mode
    assert syncer._split_title(title) == expected


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (TITLE_SPLIT_MODE_LEGACY, "Red Peppers 5"),
        (TITLE_SPLIT_MODE_NONE, "Red Peppers 5"),
        (TITLE_SPLIT_MODE_HYPHEN, "Red Peppers - 5"),
        (TITLE_SPLIT_MODE_COLON, "Red Peppers : 5"),
    ],
)
def test_title_formats_details_with_configured_mode(syncer, mode, expected):
    syncer.title_split_mode = mode
    syncer._supports_description = lambda _entity_id: False
    assert syncer._title("todo.a", "Red Peppers", "5") == expected


def test_parse_preserves_description_when_supported(syncer, hass):
    syncer._supports_description = lambda _entity_id: True

    parsed = syncer._parse(
        "todo.a",
        [{"summary": "Milch", "status": "needs_action", "description": "3"}],
    )

    assert parsed == {
        _identity("Milch", "3"): {
            "title": "Milch",
            "name": "Milch",
            "status": "needs_action",
            "description": "3",
        }
    }


def test_parse_keeps_same_name_with_different_descriptions(syncer):
    syncer._supports_description = lambda _entity_id: True

    parsed = syncer._parse(
        "todo.a",
        [
            {"summary": "Pizza", "status": "needs_action", "description": "4 Käse", "uid": "uid-1"},
            {"summary": "Pizza", "status": "needs_action", "description": "4 Stagioni", "uid": "uid-2"},
        ],
    )

    assert set(parsed) == {
        _identity("Pizza", "4 Käse"),
        _identity("Pizza", "4 Stagioni"),
    }
    assert parsed[_identity("Pizza", "4 Käse")]["uid"] == "uid-1"
    assert parsed[_identity("Pizza", "4 Stagioni")]["uid"] == "uid-2"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Pizza mit viel Liebe", ("Pizza", "mit viel Liebe")),
        ("Buttermilch", ("Buttermilch", "")),
    ],
)
def test_split_title_handles_text_details(syncer, title, expected):
    assert syncer._split_title(title) == expected


def test_parse_title_only_list_keeps_complete_titles(syncer):
    syncer._supports_description = lambda _entity_id: False

    parsed = syncer._parse(
        "todo.b",
        [
            {"summary": "Pizza 4 Käse", "status": "needs_action", "uid": "item-1"},
            {"summary": "Pizza 4 Stagioni", "status": "needs_action", "uid": "item-2"},
        ],
    )

    assert set(parsed) == {
        _identity("Pizza 4 Käse", ""),
        _identity("Pizza 4 Stagioni", ""),
    }


def test_parse_title_only_list_splits_when_other_list_supports_descriptions(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Test - 1", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Test", "1")}


def test_parse_title_only_list_does_not_use_legacy_whitespace_split(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_LEGACY
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Pizza 4 Käse", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Pizza 4 Käse", "")}


def test_parse_title_only_list_splits_colon_when_other_list_supports_descriptions(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_COLON
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Test : 1", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Test", "1")}


def test_parse_title_only_list_does_not_split_in_no_split_mode(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_NONE
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Test - 1", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Test - 1", "")}


def test_parse_title_only_list_keeps_title_when_other_list_has_unknown_capabilities(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: None

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Test - 1", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Test - 1", "")}


def test_parse_title_only_list_keeps_names_without_configured_separator(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    parsed = syncer._parse(
        "todo.b",
        [{"summary": "Pizza 4 Käse", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Pizza 4 Käse", "")}


def test_title_only_and_details_capable_lists_share_parsed_identity(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"

    title_only = syncer._parse(
        "todo.b",
        [{"summary": "Test - 1", "description": "", "status": "needs_action"}],
    )
    details_capable = syncer._parse(
        "todo.a",
        [{"summary": "Test", "description": "1", "status": "needs_action"}],
    )

    assert set(title_only) == set(details_capable) == {_identity("Test", "1")}


def test_snapshot_keeps_reverse_parsed_title_identity(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"
    key = _identity("Test", "1")
    syncer._snapshot = {key: item("Test", description="1")}

    aligned = syncer._align_items_to_snapshot(
        "todo.b",
        syncer._parse(
            "todo.b",
            [{"summary": "Test - 1", "description": "", "status": "needs_action"}],
        ),
    )

    assert set(aligned) == {key}
    assert aligned[key]["name"] == "Test"
    assert aligned[key]["description"] == "1"
def test_parse_details_capable_list_splits_title_when_native_description_is_empty(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True

    parsed = syncer._parse(
        "todo.a",
        [{"summary": "Eier - 6", "description": "", "status": "needs_action"}],
    )

    assert set(parsed) == {_identity("Eier", "6")}





def test_snapshot_does_not_override_configured_parser_on_details_capable_list(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    old_key = _identity("Eier - 6", "")
    parsed_key = _identity("Eier", "6")
    syncer._snapshot = {old_key: item("Eier - 6")}

    aligned = syncer._align_items_to_snapshot(
        "todo.a",
        syncer._parse(
            "todo.a",
            [{"summary": "Eier - 6", "description": "", "status": "needs_action"}],
        ),
    )

    assert set(aligned) == {parsed_key}
    assert aligned[parsed_key]["name"] == "Eier"
    assert aligned[parsed_key]["description"] == "6"


def test_native_description_takes_precedence_over_title_parsing_and_snapshot(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    syncer._snapshot = {
        _identity("Eier - 6", ""): item("Eier - 6"),
    }

    parsed = syncer._parse(
        "todo.a",
        [{"summary": "Eier - 6", "description": "dozen", "status": "needs_action"}],
    )
    aligned = syncer._align_items_to_snapshot("todo.a", parsed)

    assert set(aligned) == {_identity("Eier - 6", "dozen")}
    assert aligned[_identity("Eier - 6", "dozen")]["description"] == "dozen"


def test_snapshot_restores_details_after_title_serialization(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"
    key = _identity("Eier", "6")
    syncer._snapshot = {key: item("Eier", description="6")}

    aligned = syncer._align_items_to_snapshot(
        "todo.b",
        syncer._parse(
            "todo.b",
            [{"summary": "Eier - 6", "status": "needs_action"}],
        ),
    )

    assert set(aligned) == {key}
    assert aligned[key]["name"] == "Eier"
    assert aligned[key]["description"] == "6"

def test_title_splitting_defaults_to_legacy_mode(syncer):
    assert syncer.title_split_mode == TITLE_SPLIT_MODE_LEGACY


def test_title_splitting_can_be_disabled_per_config_entry(hass, syncer):
    entry = MockConfigEntry(
        domain="todo_sync",
        data={CONF_LIST_A: "todo.c", CONF_LIST_B: "todo.d"},
        options={CONF_SPLIT_TITLE: False},
    )
    other_syncer = TodoSyncer(hass, entry)

    assert syncer.title_split_mode == TITLE_SPLIT_MODE_LEGACY
    assert other_syncer.title_split_mode == TITLE_SPLIT_MODE_NONE


def test_parse_keeps_full_title_when_splitting_is_disabled(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_NONE
    syncer._supports_description = lambda _entity_id: False

    parsed = syncer._parse(
        "todo.a",
        [{"summary": "500 g chicken breast", "status": "needs_action", "uid": "chicken"}],
    )

    assert parsed == {
        _identity("500 g chicken breast", ""): {
            "title": "500 g chicken breast",
            "name": "500 g chicken breast",
            "status": "needs_action",
            "description": "",
            "uid": "chicken",
        }
    }


@pytest.mark.asyncio
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "stored_split_title", "keep_pending"),
    [
        (TITLE_SPLIT_MODE_LEGACY, True, True),
        (TITLE_SPLIT_MODE_NONE, False, True),
        (TITLE_SPLIT_MODE_LEGACY, False, False),
        (TITLE_SPLIT_MODE_NONE, True, False),
        (TITLE_SPLIT_MODE_HYPHEN, True, False),
        (TITLE_SPLIT_MODE_COLON, False, False),
    ],
)
async def test_start_migrates_pending_writes_from_legacy_title_mode(
    syncer, mode, stored_split_title, keep_pending
):
    syncer.title_split_mode = mode
    stored_data = {
        "snapshot": {},
        "status": {},
        "pending_writes": {"legacy-key": {"expires": 9999999999}},
        "split_title": stored_split_title,
    }
    syncer._store._store.async_load = AsyncMock(return_value=stored_data)
    syncer._store._store.async_save = AsyncMock()
    syncer._schedule = Mock()

    with (
        patch(
            "custom_components.todo_sync.syncer.async_track_state_change_event",
            return_value=lambda: None,
        ),
        patch(
            "custom_components.todo_sync.syncer.async_track_time_interval",
            return_value=lambda: None,
        ),
    ):
        await syncer.async_start()

    assert bool(syncer._pending_writes) is keep_pending
    saved_data = syncer._store._store.async_save.await_args.args[0]
    assert "split_title" not in saved_data


@pytest.mark.parametrize(
    ("mode", "serialized_title"),
    [
        (TITLE_SPLIT_MODE_LEGACY, "Milk 3"),
        (TITLE_SPLIT_MODE_NONE, "Milk 3"),
        (TITLE_SPLIT_MODE_HYPHEN, "Milk - 3"),
        (TITLE_SPLIT_MODE_COLON, "Milk : 3"),
    ],
)
async def test_title_modes_preserve_snapshot_identity_across_syncs_and_restart(
    syncer, hass, mode, serialized_title
):
    syncer.title_split_mode = mode
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"
    key = _identity("Milk", "3")
    baseline = item("Milk", description="3")
    syncer._snapshot = {key: dict(baseline)}
    raw_a = [
        {
            "summary": "Milk",
            "description": "3",
            "status": "needs_action",
            "uid": "bring-milk",
        }
    ]
    raw_b = [
        {
            "summary": serialized_title,
            "status": "needs_action",
            "uid": "alexa-milk",
        }
    ]
    syncer._fetch = AsyncMock(side_effect=[raw_a, raw_b, raw_a, raw_b])
    syncer._apply = AsyncMock()

    # Repeated syncs must keep the original logical identity and must not
    # recreate or delete the title-only representation.
    await syncer._sync("todo.a")
    await syncer._sync("todo.b")

    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == {key: baseline}
    stored_data = syncer._store_data()

    # Restore the persisted snapshot in a fresh syncer, as Home Assistant would
    # after a restart, then verify the next read is still identity-stable.
    entry = MockConfigEntry(
        domain="todo_sync",
        data={CONF_LIST_A: "todo.a", CONF_LIST_B: "todo.b"},
        options={CONF_TITLE_SPLIT_MODE: mode},
    )
    restarted = TodoSyncer(hass, entry)
    restarted._store._store.async_load = AsyncMock(return_value=stored_data)
    restarted._store._store.async_save = AsyncMock()
    restarted._store._store.async_delay_save = Mock()
    restarted._schedule = Mock()
    restarted._supports_description = lambda entity_id: entity_id == "todo.a"
    restarted._fetch = AsyncMock(side_effect=[raw_a, raw_b])
    restarted._apply = AsyncMock()

    with (
        patch(
            "custom_components.todo_sync.syncer.async_track_state_change_event",
            return_value=lambda: None,
        ),
        patch(
            "custom_components.todo_sync.syncer.async_track_time_interval",
            return_value=lambda: None,
        ),
    ):
        await restarted.async_start()

    await restarted._sync("todo.a")

    restarted._apply.assert_not_awaited()
    assert restarted._snapshot == {key: baseline}


@pytest.mark.parametrize(
    ("mode", "name", "description", "serialized_title"),
    [
        (
            TITLE_SPLIT_MODE_HYPHEN,
            "Low-fat milk",
            "2L",
            "Low-fat milk - 2L",
        ),
        (
            TITLE_SPLIT_MODE_COLON,
            "AC:DC",
            "Back in Black",
            "AC:DC : Back in Black",
        ),
    ],
)
def test_preferred_whitespace_separator_preserves_delimiters_in_item_name(
    syncer, mode, name, description, serialized_title
):
    syncer.title_split_mode = mode
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"
    key = _identity(name, description)
    syncer._snapshot = {key: item(name, description=description)}

    items_a, items_b = syncer._prepare_items(
        [
            {
                "summary": name,
                "description": description,
                "status": "needs_action",
                "uid": "native-item",
            }
        ],
        [
            {
                "summary": serialized_title,
                "status": "needs_action",
                "uid": "title-only-item",
            }
        ],
    )

    assert set(items_a) == {key}
    assert set(items_b) == {key}


def test_duplicate_cleanup_keeps_full_titles_when_splitting_is_disabled(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_NONE
    syncer._supports_description = lambda _entity_id: False
    raw = [
        {"summary": "500 g chicken breast", "status": "needs_action", "uid": "one"},
        {"summary": "1 kg potatoes", "status": "needs_action", "uid": "two"},
    ]

    assert syncer._duplicate_cleanup_plan("todo.a", raw) == []


def test_migrate_preserves_name_and_numeric_detail_pair(syncer):
    old = {
        "pizza": {
            "title": "Pizza 4 Käse",
            "name": "Pizza",
            "status": "needs_action",
            "description": "4 Käse",
        }
    }

    assert TodoSyncStorage.migrate_snapshot(old) == {
        _identity("Pizza", "4 Käse"): old["pizza"]
    }


def test_migrate_snapshot_drops_provider_local_uid(syncer):
    old = {
        "milk": {
            "title": "Milk 3",
            "name": "Milk",
            "status": "needs_action",
            "description": "3",
            "uid": "bring-local-123",
        }
    }

    migrated = TodoSyncStorage.migrate_snapshot(old)

    assert migrated == {
        _identity("Milk", "3"): {
            "title": "Milk 3",
            "name": "Milk",
            "status": "needs_action",
            "description": "3",
        }
    }


def test_migrate_name_keyed_snapshot(syncer):
    old = {"pizza": item("Pizza", description="4 Käse")}

    assert TodoSyncStorage.migrate_snapshot(old) == {
        _identity("Pizza", "4 Käse"): item("Pizza", description="4 Käse")
    }


def test_parse_title_only_list_keeps_pizza_titles_as_single_names(syncer):
    syncer._supports_description = lambda _entity_id: False

    parsed = syncer._parse(
        "todo.a",
        [
            {"summary": "Pizza 4 Käse", "status": "needs_action", "uid": "pizza-cheese"},
            {"summary": "Pizza 4 Stagioni", "status": "needs_action", "uid": "pizza-stagioni"},
        ],
    )

    assert set(parsed) == {
        _identity("Pizza 4 Käse", ""),
        _identity("Pizza 4 Stagioni", ""),
    }


@pytest.mark.asyncio
async def test_sync_keeps_numbered_names_distinct_across_provider_types(syncer):
    syncer._fetch = AsyncMock(
        side_effect=[
            [
                {"summary": "Pizza 4 Käse", "status": "needs_action", "uid": "a1"},
                {"summary": "Pizza 4 Stagioni", "status": "needs_action", "uid": "a2"},
            ],
            [],
        ]
    )
    syncer._supports_description = lambda entity_id: entity_id == "todo.b"
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    assert syncer._apply.await_count == 2
    assert set(syncer._snapshot) == {
        _identity("Pizza 4 Käse", ""),
        _identity("Pizza 4 Stagioni", ""),
    }


@pytest.mark.asyncio
async def test_sync_preserves_two_items_with_same_name(syncer):
    syncer._fetch = AsyncMock(
        side_effect=[
            [
                {"summary": "Pizza", "status": "needs_action", "description": "4 Käse", "uid": "a1"},
                {"summary": "Pizza", "status": "needs_action", "description": "4 Stagioni", "uid": "a2"},
            ],
            [],
        ]
    )
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    assert syncer._apply.await_count == 2
    assert set(syncer._snapshot) == {
        _identity("Pizza", "4 Käse"),
        _identity("Pizza", "4 Stagioni"),
    }


@pytest.mark.asyncio
async def test_delete_uses_uid_for_duplicate_summary(syncer):
    syncer._call = AsyncMock()
    current = {
        _identity("Pizza", "4 Käse"): item("Pizza", description="4 Käse"),
        _identity("Pizza", "4 Stagioni"): item("Pizza", description="4 Stagioni"),
    }
    current[_identity("Pizza", "4 Käse")]["uid"] = "bring-1"
    current[_identity("Pizza", "4 Stagioni")]["uid"] = "bring-2"

    await syncer._apply("todo.a", current, _identity("Pizza", "4 Käse"), None)

    syncer._call.assert_awaited_once_with(
        "remove_item", {"entity_id": "todo.a", "item": "bring-1"}
    )




@pytest.mark.asyncio
@pytest.mark.parametrize("trigger", ["todo.a", "todo.b", None])
async def test_delete_vs_completion_preserves_history_without_writes(syncer, trigger):
    milk_key = _identity("Milk", "")
    bread_key = _identity("Bread", "")
    syncer._snapshot = {
        milk_key: item("Milk"),
        bread_key: item("Bread"),
    }
    syncer._fetch = AsyncMock(side_effect=[
        [{"summary": "Bread", "status": "needs_action", "description": ""}],
        [
            {"summary": "Milk", "status": "completed", "description": ""},
            {"summary": "Bread", "status": "needs_action", "description": ""},
        ],
    ])
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()

    await syncer._sync(trigger)

    # Deletion and completion are both changes from the open baseline. Completed
    # provider history is deliberately not recreated or removed on the other side.
    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == {bread_key: item("Bread")}


@pytest.mark.asyncio
async def test_different_renames_on_both_lists_are_treated_as_separate_items(syncer):
    old_key = _identity("Milk", "whole")
    skim_key = _identity("Milk", "skim")
    oat_key = _identity("Milk", "oat")
    syncer._snapshot = {old_key: item("Milk", description="whole")}
    syncer._fetch = AsyncMock(side_effect=[
        [{"summary": "Milk", "description": "skim", "status": "needs_action"}],
        [{"summary": "Milk", "description": "oat", "status": "needs_action"}],
    ])
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock(return_value=True)

    await syncer._sync("todo.a")

    actual_writes = {
        (call.args[0], call.args[2], call.args[3]["description"])
        for call in syncer._apply.await_args_list
    }
    assert actual_writes == {
        ("todo.b", skim_key, "skim"),
        ("todo.a", oat_key, "oat"),
    }
    assert syncer._snapshot == {
        skim_key: item("Milk", description="skim"),
        oat_key: item("Milk", description="oat"),
    }


@pytest.mark.asyncio
async def test_stale_provider_read_after_create_does_not_delete_source_item(syncer):
    key = _identity("Milk", "")
    source_raw = [{"summary": "Milk", "description": "", "status": "needs_action"}]
    syncer._supports_description = lambda _entity_id: True
    syncer._fetch = AsyncMock(side_effect=[
        source_raw, [],       # First run: create on B.
        source_raw, [],       # Second run: B still reports the stale empty list.
    ])
    syncer._apply = AsyncMock(return_value=True)

    await syncer._sync("todo.a")
    pending_id = syncer._pending_key("todo.b", key)
    assert pending_id in syncer._pending_writes

    await syncer._sync("todo.b")

    syncer._apply.assert_awaited_once_with("todo.b", {}, key, item("Milk"))
    assert syncer._snapshot == {key: item("Milk")}
    assert pending_id in syncer._pending_writes


@pytest.mark.asyncio
async def test_ambiguous_title_without_uid_is_not_used_for_deletion(syncer):
    key = _identity("Pizza", "4 Käse")
    current = {
        key: item("Pizza", description="4 Käse"),
        _identity("Pizza", "4 Stagioni"): item("Pizza", description="4 Stagioni"),
    }
    syncer._call = AsyncMock()

    with pytest.raises(RuntimeError, match="duplicate to-do summaries without item UIDs"):
        await syncer._apply("todo.a", current, key, None)

    syncer._call.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_item_on_a_is_applied_to_b(syncer):
    source = item("Milch", description="3")
    syncer._fetch = AsyncMock(
        side_effect=[[
            {"summary": "Milch", "status": "needs_action", "description": "3"}
        ], []]
    )
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    syncer._apply.assert_awaited_once_with("todo.b", {}, _identity("Milch", "3"), source)
    assert syncer._snapshot == {_identity("Milch", "3"): source}
    syncer._store._store.async_save.assert_awaited_once_with({
        "snapshot": {_identity("Milch", "3").storage_key: source},
        "status": syncer._persisted_status.to_dict(),
        "pending_writes": {
            syncer._pending_key("todo.b", _identity("Milch", "3")): {
                "entity_id": "todo.b", "key": _identity("Milch", "3").storage_key,
                "before": None, "expected": ["needs_action", "3"],
                "item": {"title": "Milch", "name": "Milch", "status": "needs_action", "description": "3"},
                "expires": syncer._pending_writes[syncer._pending_key("todo.b", _identity("Milch", "3"))]["expires"],
            }
        },
    })


def test_last_list_change_event_wins_debounce_window(syncer):
    scheduled = []

    def fake_async_call_later(_hass, delay, callback):
        handle = Mock()
        scheduled.append((delay, callback, handle))
        return handle

    with patch("custom_components.todo_sync.syncer.async_call_later", side_effect=fake_async_call_later):
        syncer._schedule("todo.a", 3)
        first_handle = syncer._debounce
        syncer._schedule("todo.b", 3)

    assert first_handle.called
    assert syncer._pending_trigger == "todo.b"
    assert [delay for delay, _, _ in scheduled] == [3, 3]


@pytest.mark.asyncio
async def test_failed_apply_keeps_previous_snapshot_for_retry(syncer):
    old = item("Milch", description="3")
    bread = item("Brot")
    syncer._snapshot = {
        _identity("Milch", "3"): old,
        _identity("Brot", ""): bread,
    }
    syncer._fetch = AsyncMock(
        side_effect=[
            [{"summary": "Brot", "status": "needs_action", "description": ""}],
            [
                {"summary": "Milch", "status": "needs_action", "description": "3"},
                {"summary": "Brot", "status": "needs_action", "description": ""},
            ],
        ]
    )
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock(side_effect=RuntimeError("temporary service error"))

    write_failed = await syncer._sync("todo.a")

    syncer._apply.assert_awaited_once()
    assert write_failed is True
    assert syncer._snapshot == {
        _identity("Milch", "3"): old,
        _identity("Brot", ""): bread,
    }
    assert syncer._pending_writes == {}


@pytest.mark.asyncio
async def test_sync_continues_after_write_failure_and_preserves_only_failed_snapshot(
    syncer,
):
    old_items = {
        _identity("Milch", ""): item("Milch"),
        _identity("Brot", ""): item("Brot"),
        _identity("Wasser", ""): item("Wasser"),
    }
    syncer._snapshot = dict(old_items)
    syncer._fetch = AsyncMock(
        side_effect=[
            [{"summary": "Wasser", "status": "needs_action", "description": ""}],            [
                {"summary": name, "status": "needs_action", "description": ""}                for name in ("Milch", "Brot", "Wasser")
            ],
        ]
    )
    syncer._supports_description = lambda _entity_id: True
    attempted_keys = []

    async def apply_with_one_failure(_entity_id, _current, key, _target):
        attempted_keys.append(key)
        if len(attempted_keys) == 1:
            raise RuntimeError("temporary service error")
        return True

    syncer._apply = AsyncMock(side_effect=apply_with_one_failure)

    write_failed = await syncer._sync("todo.a")

    assert write_failed is True
    expected_write_keys = {
        _identity("Milch", ""),
        _identity("Brot", ""),
    }
    assert set(attempted_keys) == expected_write_keys
    assert syncer._apply.await_count == 2

    failed_key = attempted_keys[0]
    successful_key = attempted_keys[1]
    assert syncer._snapshot == {
        failed_key: old_items[failed_key],
        _identity("Wasser", ""): old_items[_identity("Wasser", "")],
    }
    assert syncer._last_synced_items == 1
    assert syncer._pending_key("todo.b", successful_key) in syncer._pending_writes
    assert syncer._pending_key("todo.b", failed_key) not in syncer._pending_writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("trigger", "fetch_results", "destination"),
    [
        (
            "todo.a",
            [
                [{"summary": "Brot", "status": "needs_action", "description": ""}],
                [
                    {"summary": "Milch", "status": "needs_action", "description": ""},
                    {"summary": "Brot", "status": "needs_action", "description": ""},
                ],
            ],
            "todo.b",
        ),
        (
            "todo.b",
            [
                [
                    {"summary": "Milch", "status": "needs_action", "description": ""},
                    {"summary": "Brot", "status": "needs_action", "description": ""},
                ],
                [{"summary": "Brot", "status": "needs_action", "description": ""}],
            ],
            "todo.a",
        ),
    ],
)
async def test_deleting_open_item_is_synced(syncer, trigger, fetch_results, destination):
    milk = item("Milch")
    bread = item("Brot")
    milk_key = _identity("Milch", "")
    bread_key = _identity("Brot", "")
    syncer._snapshot = {milk_key: milk, bread_key: bread}
    syncer._fetch = AsyncMock(side_effect=fetch_results)
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()

    await syncer._sync(trigger)

    syncer._apply.assert_awaited_once_with(
        destination, {milk_key: milk, bread_key: bread}, milk_key, None
    )
    assert syncer._snapshot == {bread_key: bread}

def test_empty_list_suspects_only_when_a_list_is_completely_empty(syncer):
    syncer._snapshot = {
        _identity("Milk", ""): item("Milk"),
        _identity("Bread", ""): item("Bread"),
    }
    partial_a = {_identity("Bread", ""): item("Bread")}

    assert syncer._empty_list_suspects(partial_a, dict(syncer._snapshot)) == frozenset()
    assert syncer._empty_list_suspects({}, dict(syncer._snapshot)) == frozenset({"todo.a"})


def test_empty_list_suspects_ignore_snapshots_without_open_items(syncer):
    syncer._snapshot = {_identity("Milk", ""): item("Milk", status="completed")}

    assert syncer._empty_list_suspects({}, {}) == frozenset()


def test_empty_list_hold_requires_confirmation_window(syncer):
    suspects = frozenset({"todo.a"})
    with patch("custom_components.todo_sync.syncer.time.monotonic", side_effect=[100.0, 459.0, 460.0]):
        assert syncer._hold_back(suspects) is True
        assert syncer._hold_back(suspects) is True
        assert syncer._hold_back(suspects) is False


def test_changed_empty_list_result_restarts_confirmation(syncer):
    first = frozenset({"todo.a"})
    second = frozenset({"todo.a", "todo.b"})
    with patch("custom_components.todo_sync.syncer.time.monotonic", side_effect=[100.0, 200.0]):
        assert syncer._hold_back(first) is True
        assert syncer._hold_back(second) is True

    assert syncer._empty_list_guard.suspect == (second, 200.0)


def test_empty_list_suspect_clearing_resets_confirmation(syncer):
    suspects = frozenset({"todo.a"})
    with patch("custom_components.todo_sync.syncer.time.monotonic", side_effect=[100.0, 200.0]):
        assert syncer._hold_back(suspects) is True
        assert syncer._hold_back(frozenset()) is False

    assert syncer._empty_list_guard.suspect is None


@pytest.mark.asyncio
async def test_sync_holds_back_when_provider_list_loses_all_three_open_items(syncer):
    items = {
        _identity(name, ""): item(name)
        for name in ("Apfel", "Brot", "Milch")
    }
    syncer._snapshot = dict(items)
    syncer._fetch = AsyncMock(
        side_effect=[
            [],
            [
                {"summary": name, "status": "needs_action"}
                for name in ("Apfel", "Brot", "Milch")
            ],
        ]
    )
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()
    scheduled = []
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))

    await syncer._sync("todo.a")

    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == items
    assert syncer._sync_deferred is True
    assert scheduled == [("todo.a", 370)]


@pytest.mark.asyncio
async def test_sync_holds_back_when_list_is_empty(syncer):
    old = item("Milk")
    syncer._snapshot = {_identity("Milk", ""): old}
    syncer._fetch = AsyncMock(
        side_effect=[[], [{"summary": "Milk", "status": "needs_action"}]]
    )
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()
    scheduled = []
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))

    await syncer._sync("todo.a")

    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == {_identity("Milk", ""): old}
    assert syncer._sync_deferred is True
    assert scheduled == [("todo.a", 370)]

@pytest.mark.asyncio
@pytest.mark.parametrize("failed_entity", ["todo.a", "todo.b"])
async def test_failed_list_read_keeps_snapshot_and_does_not_apply_changes(
    syncer, failed_entity
):
    old = item("Milch")
    syncer._snapshot = {_identity("Milch", ""): old}
    async def fetch(entity_id):
        if entity_id == failed_entity:
            raise RuntimeError("temporary provider error")
        return [
            {"summary": "Milch", "status": "needs_action", "description": ""}
        ]

    syncer._fetch = AsyncMock(side_effect=fetch)
    syncer._apply = AsyncMock()

    with pytest.raises(_TodoListReadError, match=failed_entity):
        await syncer._sync("todo.a")

    assert syncer._snapshot == {_identity("Milch", ""): old}
    syncer._apply.assert_not_awaited()
    syncer._store._store.async_save.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_read_schedules_bounded_exponential_retry(syncer):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(side_effect=_TodoListReadError("todo.b"))
    syncer._schedule = lambda _trigger, delay: scheduled.append(delay)
    scheduled = []

    await syncer._run(None)
    await syncer._run(None)
    await syncer._run(None)

    assert scheduled == [RETRY_SECONDS, RETRY_SECONDS * 2, RETRY_SECONDS * 4]
    assert syncer._retry_attempt == 3


@pytest.mark.asyncio
async def test_successful_sync_resets_read_retry_backoff(syncer):
    syncer._ready = lambda: True
    syncer._retry_attempt = 4
    syncer._sync = AsyncMock(return_value=False)

    await syncer._run(None)

    assert syncer._retry_attempt == 0


@pytest.mark.asyncio
async def test_failed_read_does_not_schedule_retry_after_stop(syncer):
    syncer._stopped = True
    syncer._sync = AsyncMock(side_effect=_TodoListReadError("todo.a"))
    syncer._schedule = AsyncMock()

    await syncer._run(None)

    syncer._schedule.assert_not_called()



@pytest.mark.asyncio
async def test_unsupported_write_error_is_exposed_in_sync_status(syncer):
    syncer._ready = lambda: True

    async def fail_with_unsupported_operation(_trigger):
        syncer._last_write_error_type = "UnsupportedTodoOperationError"
        return True

    syncer._sync = AsyncMock(side_effect=fail_with_unsupported_operation)
    syncer._schedule = Mock()

    await syncer._run(None)

    assert syncer.status == "error"
    assert (
        syncer.status_attributes["last_error_type"]
        == "UnsupportedTodoOperationError"
    )


@pytest.mark.asyncio
async def test_failed_write_schedules_bounded_exponential_retry(syncer):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(return_value=True)
    scheduled = []
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))

    for _ in range(7):
        await syncer._run(None)

    assert [delay for _, delay in scheduled] == [
        30, 60, 120, 240, MAX_RETRY_SECONDS, MAX_RETRY_SECONDS,
        MAX_RETRY_SECONDS,
    ]
    assert syncer._retry_attempt == 7


@pytest.mark.asyncio
async def test_failed_write_retry_preserves_newer_trigger(syncer):
    syncer._ready = lambda: True
    syncer._pending_trigger = "todo.a"
    scheduled = []

    async def fail_write(_trigger):
        syncer._pending_trigger = "todo.b"
        return True

    syncer._sync = AsyncMock(side_effect=fail_write)
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))

    await syncer._run(None)

    assert scheduled == [("todo.b", RETRY_SECONDS)]


@pytest.mark.asyncio
async def test_successful_sync_resets_write_retry_backoff(syncer):
    syncer._ready = lambda: True
    syncer._retry_attempt = 5
    syncer._sync = AsyncMock(return_value=False)

    await syncer._run(None)

    assert syncer._retry_attempt == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "expected_state"),
    [(None, "missing"), ("unavailable", "unavailable"), ("unknown", "unknown")],
)
async def test_unready_list_is_exposed_in_status(hass, syncer, state, expected_state):
    hass.states.async_set("todo.a", "ready")
    if state is not None:
        hass.states.async_set("todo.b", state)
    scheduled = []
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))
    syncer._fetch = AsyncMock()

    await syncer._run(None)

    assert syncer.status == "waiting"
    assert syncer.status_attributes["waiting_entity"] == "todo.b"
    assert syncer.status_attributes["waiting_state"] == expected_state
    assert scheduled == [(None, RETRY_SECONDS)]
    # Missing/unavailable entity checks use the local HA state machine only.
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_unready_list_status_clears_when_list_returns(hass, syncer):
    hass.states.async_set("todo.a", "ready")
    hass.states.async_set("todo.b", "unavailable")
    syncer._schedule = Mock()
    await syncer._run(None)

    assert syncer.status == "waiting"

    hass.states.async_set("todo.b", "0")
    syncer._sync = AsyncMock(return_value=False)
    await syncer._run(None)

    assert syncer.status == "success"
    assert syncer.status_attributes["waiting_entity"] is None
    assert syncer.status_attributes["waiting_state"] is None


@pytest.mark.parametrize(
    ("first", "second", "expected_count"),
    [
        (
            {"summary": " Milk ", "description": " 3 ", "status": "needs_action"},
            {"summary": "milk", "description": "3", "status": "needs_action"},
            1,
        ),
        (
            {"summary": "Milk", "description": "3", "status": "needs_action"},
            {"summary": "Milk", "description": "oat", "status": "needs_action"},
            2,
        ),
        (
            {"summary": "Milk", "description": "3", "status": "needs_action"},
            {"summary": "Bread", "description": "3", "status": "needs_action"},
            2,
        ),
    ],
)
def test_parse_matches_items_by_normalized_name_and_description(
    syncer, first, second, expected_count
):
    syncer._supports_description = lambda _entity_id: True

    parsed = syncer._parse("todo.a", [first, second])

    assert len(parsed) == expected_count


_ORDERING_ITEMS = (
    {
        "summary": "Pizza",
        "description": "4 Käse",
        "status": "needs_action",
        "uid": "pizza-cheese",
    },
    {
        "summary": "Pizza",
        "description": "4 Stagioni",
        "status": "needs_action",
        "uid": "pizza-stagioni",
    },
    {
        "summary": "Milch",
        "description": "1 l",
        "status": "needs_action",
        "uid": "milk",
    },
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("items_a", "items_b"),
    [
        (list(order_a), list(order_b))
        for order_a in permutations(_ORDERING_ITEMS)
        for order_b in permutations(_ORDERING_ITEMS)
    ],
)
async def test_sync_does_not_depend_on_provider_item_order(syncer, items_a, items_b):
    expected_snapshot = {
        _identity("Pizza", "4 Käse"): item("Pizza", description="4 Käse"),
        _identity("Pizza", "4 Stagioni"): item("Pizza", description="4 Stagioni"),
        _identity("Milch", "1 l"): item("Milch", description="1 l"),
    }
    syncer._snapshot = dict(expected_snapshot)
    syncer._fetch = AsyncMock(side_effect=[items_a, items_b])
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == expected_snapshot


def test_parse_rejects_invalid_identity_without_exposing_summary(syncer):
    syncer._supports_description = lambda _entity_id: True

    with pytest.raises(_InvalidItemIdentityError, match="missing_or_empty_summary"):
        syncer._parse(
            "todo.a",
            [{"summary": "  ", "status": "needs_action"}],
        )


@pytest.mark.parametrize(
    "item",
    [
        {"status": "completed"},
        {"summary": None, "status": "completed"},
        {"summary": "", "status": "completed"},
        {"summary": "  ", "status": "completed"},
    ],
)
def test_parse_ignores_completed_items_without_summary(syncer, item):
    syncer._supports_description = lambda _entity_id: True

    assert syncer._parse("todo.a", [item]) == {}


def test_parse_ignores_nameless_completed_item_without_dropping_other_items(syncer):
    syncer._supports_description = lambda _entity_id: True

    parsed = syncer._parse(
        "todo.a",
        [
            {"summary": "Milk", "status": "needs_action", "uid": "open"},
            {"summary": "  ", "status": "completed", "uid": "nameless"},
            {"summary": "Bread", "status": "completed", "uid": "done"},
        ],
    )

    assert set(parsed) == {_identity("Milk", ""), _identity("Bread", "")}
    assert parsed[_identity("Milk", "")]["uid"] == "open"
    assert parsed[_identity("Bread", "")]["uid"] == "done"


@pytest.mark.parametrize(
    "item",
    [
        {"status": "needs_action"},
        {"summary": None, "status": "needs_action"},
        {"summary": "", "status": "needs_action"},
        {"summary": "  ", "status": "needs_action"},
    ],
)
def test_parse_still_rejects_open_items_without_summary(syncer, item):
    syncer._supports_description = lambda _entity_id: True

    with pytest.raises(_InvalidItemIdentityError, match="missing_or_empty_summary"):
        syncer._parse("todo.a", [item])


@pytest.mark.asyncio
async def test_invalid_identity_is_classified_and_logged_without_item_content(
    syncer, caplog
):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(
        side_effect=_InvalidItemIdentityError("todo.a", "missing_or_empty_summary")
    )
    syncer._schedule = lambda _trigger, _delay: None

    with caplog.at_level(logging.ERROR, logger="custom_components.todo_sync"):
        await syncer._run(None)

    assert syncer.status == "error"
    assert syncer.status_attributes["last_error_type"] == "InvalidItemIdentityError"
    assert "sync_event=invalid_identity" in caplog.text
    assert "category=invalid_identity" in caplog.text
    assert "todo.a" not in caplog.text
    assert "todo.b" not in caplog.text


@pytest.mark.asyncio
async def test_read_failure_logs_category_and_retry_delay_without_entity_id(
    syncer, caplog
):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(
        side_effect=_TodoListReadError("todo.a")
    )
    syncer._schedule = lambda _trigger, _delay: None

    with caplog.at_level(logging.WARNING, logger="custom_components.todo_sync"):
        await syncer._run(None)

    assert "sync_event=read_failed" in caplog.text
    assert "category=read_failure" in caplog.text
    assert "sync_event=retry_scheduled" in caplog.text
    assert "delay_seconds=30" in caplog.text
    assert "todo.a" not in caplog.text


def test_empty_list_guard_emits_structured_activation_log(syncer, caplog):
    syncer._snapshot = {_identity("Secret item", ""): item("Secret item")}
    with patch(
        "custom_components.todo_sync.syncer.time.monotonic", return_value=100.0
    ):
        with caplog.at_level(logging.WARNING, logger="custom_components.todo_sync"):
            assert syncer._hold_back(frozenset({"todo.a"})) is True

    assert "sync_event=empty_list_guard" in caplog.text
    assert "category=empty_list_guard" in caplog.text
    assert "action=hold" in caplog.text
    assert "Secret item" not in caplog.text
    assert "todo.a" not in caplog.text


@pytest.mark.asyncio
async def test_write_failure_log_has_category_without_item_content(syncer, caplog):
    key = _identity("Secret item", "")
    destination = item("Secret item")
    syncer._supports_description = lambda _entity_id: True
    syncer._apply = AsyncMock(side_effect=RuntimeError("Secret item provider failure"))

    with caplog.at_level(logging.ERROR, logger="custom_components.todo_sync"):
        failed = await syncer._sync_item(
            key,
            {},
            {key: destination},
            {key: destination},
            "todo.a",
            {},
        )

    assert failed is True
    assert "sync_event=write_failed" in caplog.text
    assert "category=write_failure" in caplog.text
    assert "destination=B" in caplog.text
    assert "operation=apply" in caplog.text
    assert "error_type=RuntimeError" in caplog.text
    assert "error_message=[redacted] provider failure" in caplog.text
    assert "Secret item" not in caplog.text


@pytest.mark.parametrize(
    ("destination_item", "expected_outcome"),
    [
        (None, "acknowledged"),
        (item("Secret item"), "stale_read_masked"),
        (item("Secret item", description="changed"), "conflict"),
    ],
)
def test_pending_write_resolution_logs_outcome_without_item_content(
    syncer, caplog, destination_item, expected_outcome
):
    key = _identity("Secret item", "")
    before = item("Secret item")
    expected = None
    syncer._track_pending_write("todo.b", key, before, expected)
    items_a = {}
    items_b = {} if destination_item is None else {key: destination_item}

    with caplog.at_level(logging.DEBUG, logger="custom_components.todo_sync"):
        syncer._resolve_pending_writes(items_a, items_b)

    assert f"outcome={expected_outcome}" in caplog.text
    assert "sync_event=pending_write_resolved" in caplog.text
    assert "Secret item" not in caplog.text



@pytest.mark.asyncio
async def test_duplicate_cleanup_completes_extra_exact_matches_by_uid(syncer):
    syncer._supports_description = lambda _entity_id: True
    raw = [
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "keep"},
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "complete"},
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "complete-2"},
        {"summary": "Pizza", "description": "4 Käse", "status": "needs_action", "uid": "pizza-a"},
        {"summary": "Pizza", "description": "4 Stagioni", "status": "needs_action", "uid": "pizza-b"},
    ]
    refreshed = [raw[0], *raw[3:]]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(return_value=refreshed)

    plan = syncer._duplicate_cleanup_plan("todo.a", raw)
    result = await syncer._cleanup_duplicate_uids("todo.a", raw, plan)

    assert plan == ["complete", "complete-2"]
    assert [call.args for call in syncer._call.await_args_list] == [
        ("update_item", {"entity_id": "todo.a", "item": "complete", "status": "completed"}),
        ("update_item", {"entity_id": "todo.a", "item": "complete-2", "status": "completed"}),
    ]
    assert result == refreshed
    syncer._fetch.assert_awaited_once_with("todo.a")


def test_duplicate_cleanup_uses_name_and_description(syncer):
    syncer._supports_description = lambda _entity_id: True
    raw = [
        {"summary": "Pizza", "description": "4 Käse", "status": "needs_action", "uid": "a"},
        {"summary": "Pizza", "description": "4 Stagioni", "status": "needs_action", "uid": "b"},
        {"summary": "Milch", "description": "1 Liter", "status": "needs_action", "uid": "c"},
        {"summary": "Milch", "description": "2 Liter", "status": "needs_action", "uid": "d"},
    ]

    assert syncer._duplicate_cleanup_plan("todo.a", raw) == []


def test_duplicate_cleanup_requires_unique_uid_for_extra_entry(syncer):
    syncer._supports_description = lambda _entity_id: True
    raw = [
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "same"},
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "same"},
    ]

    with pytest.raises(_DuplicateCleanupError, match="duplicate_without_unique_uid"):
        syncer._duplicate_cleanup_plan("todo.a", raw)


@pytest.mark.asyncio
async def test_duplicate_cleanup_verification_failure_aborts(syncer):
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(return_value=[
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "duplicate"}
    ])

    with pytest.raises(_DuplicateCleanupError, match="duplicate_update_not_reflected"):
        await syncer._cleanup_duplicate_uids("todo.a", [], ["duplicate"])


@pytest.mark.asyncio
async def test_sync_runs_duplicate_cleanup_before_three_way_diff(syncer):
    syncer.remove_duplicates = True
    syncer._supports_description = lambda _entity_id: True
    first_a = [
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "keep"},
        {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "duplicate"},
    ]
    first_b = []
    refreshed_a = [first_a[0]]
    syncer._fetch = AsyncMock(side_effect=[first_a, first_b, refreshed_a])
    syncer._call = AsyncMock()
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    syncer._call.assert_awaited_once_with(
        "update_item",
        {"entity_id": "todo.a", "item": "duplicate", "status": "completed"},
    )
    assert [call.args for call in syncer._fetch.await_args_list] == [
        ("todo.a",),
        ("todo.b",),
        ("todo.a",),
    ]
    syncer._apply.assert_awaited_once()
    applied_item = syncer._apply.await_args.args[3]
    assert applied_item["status"] == "needs_action"
    assert applied_item["uid"] == "keep"


def test_duplicate_cleanup_stays_disabled_for_legacy_entries(syncer):
    assert syncer.remove_duplicates is False


def test_duplicate_cleanup_keeps_title_only_titles_as_single_names(syncer):
    syncer._supports_description = lambda _entity_id: False
    raw = [
        {"summary": "Milch 4 Stück", "status": "needs_action", "uid": "one"},
        {"summary": "Milch 4 Stück", "status": "needs_action", "uid": "two"},
        {"summary": "Pizza 4 Käse", "status": "needs_action", "uid": "pizza-a"},
        {"summary": "Pizza 4 Stagioni", "status": "needs_action", "uid": "pizza-b"},
    ]

    assert syncer._duplicate_cleanup_plan("todo.a", raw) == ["two"]





def test_duplicate_cleanup_parses_title_only_titles_when_counterpart_supports_details(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda entity_id: entity_id == "todo.a"
    raw = [
        {"summary": "Test - 1", "description": "", "status": "needs_action", "uid": "one"},
        {"summary": "Test - 1", "description": "", "status": "needs_action", "uid": "two"},
    ]

    assert syncer._duplicate_cleanup_plan("todo.b", raw) == ["two"]


def test_duplicate_cleanup_uses_configured_parser_despite_whole_title_snapshot(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    syncer._snapshot = {
        _identity("Pizza - Four Cheese", ""): item("Pizza - Four Cheese"),
    }
    raw = [
        {"summary": "Pizza - Four Cheese", "description": "", "status": "needs_action", "uid": "whole-title"},
        {"summary": "Pizza", "description": "Four Cheese", "status": "needs_action", "uid": "separate-details"},
    ]

    assert syncer._duplicate_cleanup_plan("todo.a", raw) == ["separate-details"]


@pytest.mark.asyncio
async def test_duplicate_cleanup_without_duplicates_makes_no_extra_calls(syncer):
    raw = [{"summary": "Milch", "status": "needs_action", "uid": "one"}]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock()

    result = await syncer._cleanup_duplicate_uids("todo.a", raw, [])

    assert result is raw
    syncer._call.assert_not_awaited()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_cleanup_preflights_both_lists_before_writing(syncer):
    syncer.remove_duplicates = True
    syncer._supports_description = lambda _entity_id: True
    syncer._fetch = AsyncMock(side_effect=[
        [
            {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "keep"},
            {"summary": "Milch", "description": "4 Stück", "status": "needs_action", "uid": "extra"},
        ],
        [
            {"summary": "Brot", "description": "", "status": "needs_action"},
            {"summary": "Brot", "description": "", "status": "needs_action"},
        ],
    ])
    syncer._call = AsyncMock()

    with pytest.raises(_DuplicateCleanupError):
        await syncer._sync("todo.a")

    syncer._call.assert_not_awaited()



@pytest.mark.asyncio
async def test_duplicate_cleanup_does_not_propagate_removal_but_later_removal_does(syncer):
    syncer.remove_duplicates = True
    syncer._supports_description = lambda _entity_id: True
    duplicate_a = [
        {"summary": "Salz", "description": "", "status": "needs_action", "uid": "keep"},
        {"summary": "Salz", "description": "", "status": "needs_action", "uid": "duplicate"},
        {"summary": "Brot", "description": "", "status": "needs_action", "uid": "bread-a"},
    ]
    cleaned_a = [duplicate_a[0], duplicate_a[2]]
    open_b = [
        {"summary": "Salz", "description": "", "status": "needs_action", "uid": "bring"},
        {"summary": "Brot", "description": "", "status": "needs_action", "uid": "bread-b"},
    ]
    syncer._fetch = AsyncMock(side_effect=[
        duplicate_a, open_b, cleaned_a,  # First run: cleanup only.
        cleaned_a, open_b,               # Second run: stable, no sync write.
        [duplicate_a[2]], open_b,        # Third run: Salz is no longer open.
    ])
    syncer._call = AsyncMock()
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    syncer._call.assert_awaited_once_with(
        "update_item",
        {"entity_id": "todo.a", "item": "duplicate", "status": "completed"},
    )
    syncer._apply.assert_not_awaited()
    assert syncer._snapshot[_identity("Salz", "")]["status"] == "needs_action"

    await syncer._sync("todo.a")

    syncer._apply.assert_not_awaited()
    assert syncer._snapshot[_identity("Salz", "")]["status"] == "needs_action"

    await syncer._sync("todo.a")

    syncer._apply.assert_awaited_once_with(
        "todo.b",
        {
            _identity("Salz", ""): {**item("Salz"), "uid": "bring"},
            _identity("Brot", ""): {**item("Brot"), "uid": "bread-b"},
        },
        _identity("Salz", ""),
        None,
    )
    assert _identity("Salz", "") not in syncer._snapshot
    assert _identity("Brot", "") in syncer._snapshot


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "title", "expected_name", "expected_description", "normalizes"),
    [
        (TITLE_SPLIT_MODE_LEGACY, "Pizza - Salami", "Pizza", "- Salami", True),
        (TITLE_SPLIT_MODE_HYPHEN, "Pizza - Salami", "Pizza", "Salami", True),
        (TITLE_SPLIT_MODE_COLON, "Pizza : Salami", "Pizza", "Salami", True),
        (TITLE_SPLIT_MODE_NONE, "Pizza - Salami", "Pizza - Salami", "", False),
    ],
)
async def test_normalize_split_titles_uses_configured_parser(
    syncer, mode, title, expected_name, expected_description, normalizes
):
    syncer.title_split_mode = mode
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": title,
        "description": "",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    refreshed = [{
        "summary": expected_name,
        "description": expected_description,
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(return_value=refreshed)

    result = await syncer._normalize_split_titles("todo.a", raw)

    if normalizes:
        assert result == refreshed
        syncer._call.assert_awaited_once_with(
            "update_item",
            {
                "entity_id": "todo.a",
                "item": "provider-item",
                "rename": expected_name,
                "description": expected_description,
            },
        )
        syncer._fetch.assert_awaited_once_with("todo.a")
    else:
        assert result is raw
        syncer._call.assert_not_awaited()
        syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalize_split_titles_never_overwrites_native_description(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": "Pizza - Salami",
        "description": "Extra Käse",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock()

    result = await syncer._normalize_split_titles("todo.a", raw)

    assert result is raw
    syncer._call.assert_not_awaited()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalize_split_titles_skips_missing_uid_when_new_title_collides(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [
        {
            "summary": "Pizza - Salami",
            "description": "",
            "status": "needs_action",
        },
        {
            "summary": "Pizza",
            "description": "4 Käse",
            "status": "needs_action",
        },
    ]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock()

    result = await syncer._normalize_split_titles("todo.a", raw)

    assert result is raw
    syncer._call.assert_not_awaited()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalize_split_titles_skips_duplicate_identity_without_unique_uid(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [
        {
            "summary": "Pizza - Salami",
            "description": "",
            "status": "needs_action",
        },
        {
            "summary": "Pizza - Salami",
            "description": "",
            "status": "needs_action",
        },
    ]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock()

    result = await syncer._normalize_split_titles("todo.a", raw)

    assert result is raw
    syncer._call.assert_not_awaited()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalize_split_titles_can_use_unique_summary_without_uid(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
    }]
    refreshed = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(return_value=refreshed)

    result = await syncer._normalize_split_titles("todo.a", raw)

    assert result == refreshed
    syncer._call.assert_awaited_once_with(
        "update_item",
        {
            "entity_id": "todo.a",
            "item": "Pizza - Salami",
            "rename": "Pizza",
            "description": "Salami",
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("split_entity", ["todo.a", "todo.b"])
async def test_sync_normalizes_split_titles_on_either_list_without_recreating_items(
    syncer, split_entity
):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    split_uid = f"{split_entity}-uid"
    split_raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": split_uid,
    }]
    normalized_raw = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": split_uid,
    }]
    other_raw = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": "other-list-uid",
    }]
    if split_entity == "todo.a":
        raw_a, raw_b = split_raw, other_raw
        normalized_a, normalized_b = normalized_raw, other_raw
    else:
        raw_a, raw_b = other_raw, split_raw
        normalized_a, normalized_b = other_raw, normalized_raw

    syncer._fetch = AsyncMock(
        side_effect=[raw_a, raw_b, normalized_raw, normalized_a, normalized_b]
    )
    syncer._call = AsyncMock()
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    syncer._call.assert_awaited_once_with(
        "update_item",
        {
            "entity_id": split_entity,
            "item": split_uid,
            "rename": "Pizza",
            "description": "Salami",
        },
    )
    key = _identity("Pizza", "Salami")
    assert syncer._snapshot == {key: item("Pizza", description="Salami")}
    syncer._apply.assert_not_awaited()

    # A second run sees the normalized provider record and performs no extra write.
    await syncer._sync("todo.b")

    syncer._call.assert_awaited_once()
    syncer._apply.assert_not_awaited()
    assert syncer._snapshot == {key: item("Pizza", description="Salami")}


@pytest.mark.asyncio
async def test_normalize_split_titles_retries_stale_readback(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    stale = raw
    refreshed = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(side_effect=[stale, refreshed])

    with patch(
        "custom_components.todo_sync.syncer.asyncio.sleep",
        new_callable=AsyncMock,
    ) as sleep:
        result = await syncer._normalize_split_titles("todo.a", raw)

    assert result == refreshed
    syncer._call.assert_awaited_once()
    assert [entry.args for entry in syncer._fetch.await_args_list] == [
        ("todo.a",),
        ("todo.a",),
    ]
    sleep.assert_awaited_once_with(0.25)


@pytest.mark.asyncio
async def test_normalize_split_titles_stops_after_bounded_readback_retries(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock(return_value=raw)

    with patch(
        "custom_components.todo_sync.syncer.asyncio.sleep",
        new_callable=AsyncMock,
    ) as sleep:
        with pytest.raises(
            _TitleNormalizationError, match="normalization_not_reflected"
        ):
            await syncer._normalize_split_titles("todo.a", raw)

    syncer._call.assert_awaited_once()
    syncer._fetch.assert_awaited()
    assert syncer._fetch.await_count == 4
    assert [call.args[0] for call in sleep.await_args_list] == [0.25, 0.5, 1.0]


@pytest.mark.asyncio
async def test_normalize_split_titles_wraps_provider_write_failure(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock(side_effect=RuntimeError("provider write failed"))
    syncer._fetch = AsyncMock()

    with pytest.raises(_TitleNormalizationError, match="normalization_write_failed"):
        await syncer._normalize_split_titles("todo.a", raw)

    syncer._call.assert_awaited_once()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalize_split_titles_does_not_change_title_only_list(syncer):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: False
    raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "provider-item",
    }]
    syncer._call = AsyncMock()
    syncer._fetch = AsyncMock()

    result = await syncer._normalize_split_titles("todo.a", raw)

    assert result is raw
    syncer._call.assert_not_awaited()
    syncer._fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_normalized_identity_snapshot_survives_restart(syncer, hass):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    syncer._supports_description = lambda _entity_id: True
    split_raw = [{
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "list-a-uid",
    }]
    normalized_a = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": "list-a-uid",
    }]
    normalized_b = [{
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": "list-b-uid",
    }]
    syncer._fetch = AsyncMock(side_effect=[split_raw, normalized_b, normalized_a])
    syncer._call = AsyncMock()
    syncer._apply = AsyncMock()

    await syncer._sync("todo.a")

    key = _identity("Pizza", "Salami")
    expected_snapshot = {key: item("Pizza", description="Salami")}
    assert syncer._snapshot == expected_snapshot
    stored_data = syncer._store_data()

    entry = MockConfigEntry(
        domain="todo_sync",
        data={CONF_LIST_A: "todo.a", CONF_LIST_B: "todo.b"},
        options={CONF_TITLE_SPLIT_MODE: TITLE_SPLIT_MODE_HYPHEN},
    )
    restarted = TodoSyncer(hass, entry)
    restarted._store._store.async_load = AsyncMock(return_value=stored_data)
    restarted._store._store.async_save = AsyncMock()
    restarted._store._store.async_delay_save = Mock()
    restarted._schedule = Mock()
    restarted._supports_description = lambda _entity_id: True
    restarted._fetch = AsyncMock(side_effect=[normalized_a, normalized_b])
    restarted._call = AsyncMock()
    restarted._apply = AsyncMock()

    with (
        patch(
            "custom_components.todo_sync.syncer.async_track_state_change_event",
            return_value=lambda: None,
        ),
        patch(
            "custom_components.todo_sync.syncer.async_track_time_interval",
            return_value=lambda: None,
        ),
    ):
        await restarted.async_start()

    await restarted._sync("todo.a")

    assert restarted._snapshot == expected_snapshot
    restarted._call.assert_not_awaited()
    restarted._apply.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("details_entity", ["todo.a", "todo.b"])
async def test_mixed_capability_pair_keeps_one_identity_across_syncs_and_restart(
    syncer, hass, details_entity
):
    """A title-only serialization and native details are the same logical item."""
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    title_only_entity = "todo.b" if details_entity == "todo.a" else "todo.a"
    syncer._supports_description = lambda entity_id: entity_id == details_entity

    combined = {
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": f"{title_only_entity}-uid",
    }
    split_before = {
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": f"{details_entity}-uid",
    }
    split_after = {
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": f"{details_entity}-uid",
    }
    raw_a = [split_before] if details_entity == "todo.a" else [combined]
    raw_b = [split_before] if details_entity == "todo.b" else [combined]
    normalized_a = [split_after] if details_entity == "todo.a" else [combined]
    normalized_b = [split_after] if details_entity == "todo.b" else [combined]

    # Simulate an existing snapshot that stored this item as one opaque title.
    old_key = _identity("Pizza - Salami", "")
    syncer._snapshot = {old_key: item("Pizza - Salami")}
    syncer._fetch = AsyncMock(
        side_effect=[
            raw_a,
            raw_b,
            [split_after],
            normalized_a,
            normalized_b,
        ]
    )
    syncer._call = AsyncMock()
    syncer._apply = AsyncMock()

    await syncer._sync(details_entity)

    key = _identity("Pizza", "Salami")
    expected_title = "Pizza" if details_entity == "todo.a" else "Pizza - Salami"
    expected_snapshot = {
        key: item("Pizza", description="Salami", title=expected_title)
    }
    assert syncer._snapshot == expected_snapshot
    syncer._call.assert_awaited_once_with(
        "update_item",
        {
            "entity_id": details_entity,
            "item": f"{details_entity}-uid",
            "rename": "Pizza",
            "description": "Salami",
        },
    )
    syncer._apply.assert_not_awaited()

    # Repeated sync must keep the title-only serialization paired with the
    # native description without rewriting either provider item.
    await syncer._sync(title_only_entity)
    assert syncer._snapshot == expected_snapshot
    syncer._call.assert_awaited_once()
    syncer._apply.assert_not_awaited()

    # The normalized identity must also survive loading the persisted snapshot.
    stored_data = syncer._store_data()
    entry = MockConfigEntry(
        domain="todo_sync",
        data={CONF_LIST_A: "todo.a", CONF_LIST_B: "todo.b"},
        options={CONF_TITLE_SPLIT_MODE: TITLE_SPLIT_MODE_HYPHEN},
    )
    restarted = TodoSyncer(hass, entry)
    restarted._store._store.async_load = AsyncMock(return_value=stored_data)
    restarted._store._store.async_save = AsyncMock()
    restarted._store._store.async_delay_save = Mock()
    restarted._schedule = Mock()
    restarted._supports_description = lambda entity_id: entity_id == details_entity
    restarted._fetch = AsyncMock(side_effect=[normalized_a, normalized_b])
    restarted._call = AsyncMock()
    restarted._apply = AsyncMock()

    with (
        patch(
            "custom_components.todo_sync.syncer.async_track_state_change_event",
            return_value=lambda: None,
        ),
        patch(
            "custom_components.todo_sync.syncer.async_track_time_interval",
            return_value=lambda: None,
        ),
    ):
        await restarted.async_start()

    await restarted._sync(details_entity)

    assert restarted._snapshot == expected_snapshot
    restarted._call.assert_not_awaited()
    restarted._apply.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("details_entity", "source_entity"),
    [
        ("todo.a", "todo.a"),
        ("todo.a", "todo.b"),
        ("todo.b", "todo.a"),
        ("todo.b", "todo.b"),
    ],
)
async def test_mixed_capability_pair_copies_new_items_in_both_directions(
    syncer, details_entity, source_entity
):
    syncer.title_split_mode = TITLE_SPLIT_MODE_HYPHEN
    destination = "todo.b" if source_entity == "todo.a" else "todo.a"
    syncer._supports_description = lambda entity_id: entity_id == details_entity

    detail_item = {
        "summary": "Pizza",
        "description": "Salami",
        "status": "needs_action",
        "uid": "details-source-uid",
    }
    title_item = {
        "summary": "Pizza - Salami",
        "description": "",
        "status": "needs_action",
        "uid": "title-source-uid",
    }
    source_item = detail_item if source_entity == details_entity else title_item
    raw_a = [source_item] if source_entity == "todo.a" else []
    raw_b = [source_item] if source_entity == "todo.b" else []

    syncer._fetch = AsyncMock(side_effect=[raw_a, raw_b])
    syncer._call = AsyncMock()

    await syncer._sync(source_entity)

    expected_title = "Pizza" if destination == details_entity else "Pizza - Salami"
    expected_data = {"entity_id": destination, "item": expected_title}
    if destination == details_entity:
        expected_data["description"] = "Salami"
    syncer._call.assert_awaited_once_with("add_item", expected_data)
    expected_source_title = "Pizza" if source_entity == details_entity else "Pizza - Salami"
    assert syncer._snapshot == {
        _identity("Pizza", "Salami"): item(
            "Pizza", description="Salami", title=expected_source_title
        )
    }

@pytest.mark.asyncio
async def test_call_wraps_provider_failure_with_service_operation(syncer):
    with patch.object(
        type(syncer.hass.services),
        "async_call",
        autospec=True,
        side_effect=RuntimeError("provider rejected update"),
    ):
        with pytest.raises(_TodoServiceCallError) as exc_info:
            await syncer._call(
                "update_item",
                {"entity_id": "todo.a", "item": "milk-uid"},
            )

    assert exc_info.value.service == "update_item"
    assert isinstance(exc_info.value.cause, RuntimeError)
    assert str(exc_info.value) == "provider rejected update"
