"""Tests for persisted synchronization status and diagnostics."""

import logging
from unittest.mock import AsyncMock, Mock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.todo_sync.const import CONF_LIST_A, CONF_LIST_B
from custom_components.todo_sync.status import SyncState, SyncStatus
from custom_components.todo_sync.syncer import (
    TodoSyncer,
    _TitleNormalizationError,
    _TodoListReadError,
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


def test_sync_status_round_trips_legacy_storage_and_exposes_compatible_attributes():
    stored = {
        "state": "success",
        "last_success": "2026-11-14T20:00:00+00:00",
        "last_error": None,
        "synced_items": 3,
        "last_error_type": None,
        "waiting_entity": None,
        "waiting_state": None,
    }

    status = SyncStatus.from_dict(stored)

    assert status == SyncStatus(
        state=SyncState.SUCCESS,
        last_success="2026-11-14T20:00:00+00:00",
        synced_items=3,
    )
    assert status.to_dict() == stored
    assert status.attributes == {
        key: value for key, value in stored.items() if key != "state"
    }


@pytest.mark.parametrize(
    "field",
    [
        "last_success",
        "last_error",
        "last_error_type",
        "waiting_entity",
        "waiting_state",
    ],
)
def test_sync_status_ignores_non_string_optional_fields(field):
    status = SyncStatus.from_dict({field: {"unexpected": "value"}})

    assert getattr(status, field) is None


def test_sync_status_restores_retrying_state():
    status = SyncStatus.from_dict({"state": "retrying"})

    assert status.state is SyncState.RETRYING


@pytest.mark.parametrize("value", [-1, True, "3", 1.5, None])
def test_sync_status_rejects_invalid_synced_item_counts(value):
    status = SyncStatus.from_dict({"synced_items": value})

    assert status.synced_items == 0


def test_sync_status_preserves_nonnegative_integer_synced_item_count():
    status = SyncStatus.from_dict({"synced_items": 3})

    assert status.synced_items == 3


def test_sync_status_defaults_unknown_legacy_state_to_idle():
    status = SyncStatus.from_dict({"state": "unknown_future_state", "synced_items": "bad"})

    assert status.state is SyncState.IDLE
    assert status.synced_items == 0


@pytest.mark.asyncio
async def test_status_is_persisted_and_notifies_listeners(syncer):
    notified = []
    syncer.async_add_status_listener(lambda: notified.append(True))

    await syncer._set_status(
        "success", last_success="2026-11-12T12:00:00+00:00", synced_items=2
    )

    assert syncer.status == "success"
    assert syncer.status_attributes == {
        "last_success": "2026-11-12T12:00:00+00:00",
        "last_error": None,
        "synced_items": 2,
        "last_error_type": None,
        "waiting_entity": None,
        "waiting_state": None,
    }
    assert notified == [True]
    syncer._store._store.async_delay_save.assert_called_once()
    data_factory, delay = syncer._store._store.async_delay_save.call_args.args
    assert delay == 5
    assert data_factory() == {
        "snapshot": {}, "status": syncer._status.to_dict(), "pending_writes": {},
    }
    syncer._store._store.async_save.assert_not_awaited()


@pytest.mark.asyncio
async def test_restart_restores_history_but_not_syncing_state(syncer, hass):
    syncer._store.async_load = AsyncMock(
        return_value={
            "snapshot": {"milk": {"name": "Milk"}},
            "status": {
                "state": "syncing",
                "last_success": "2026-11-12T12:00:00+00:00",
                "last_error": None,
                "synced_items": 3,
                "last_error_type": None,
            },
        }
    )
    syncer._schedule = lambda _trigger, _delay: None

    await syncer.async_start()

    assert syncer.status == "idle"
    assert syncer.status_attributes["last_success"] == "2026-11-12T12:00:00+00:00"
    assert syncer.status_attributes["synced_items"] == 3
    assert syncer._snapshot == {_identity("Milk", ""): {"name": "Milk"}}


@pytest.mark.asyncio
async def test_restart_restores_held_back_state(syncer):
    syncer._store.async_load = AsyncMock(
        return_value={
            "snapshot": {},
            "status": {
                "state": "held_back",
                "last_success": "2026-11-12T12:00:00+00:00",
                "last_error": None,
                "synced_items": 0,
                "last_error_type": None,
            },
        }
    )
    syncer._schedule = lambda _trigger, _delay: None

    await syncer.async_start()

    assert syncer.status == "held_back"
    assert syncer.status_attributes["last_success"] == "2026-11-12T12:00:00+00:00"
    assert syncer._empty_list_guard.suspect is None


@pytest.mark.asyncio
async def test_held_back_status_clears_when_mass_delete_is_confirmed(syncer):
    syncer._ready = lambda: True
    previous_success = "2026-11-12T12:00:00+00:00"
    await syncer._set_status("success", last_success=previous_success)
    syncer._store._store.async_delay_save.reset_mock()

    deferred = True

    async def sync_with_confirmation(_trigger):
        nonlocal deferred
        syncer._sync_deferred = deferred
        deferred = False
        return False

    syncer._sync = AsyncMock(side_effect=sync_with_confirmation)
    syncer._schedule = lambda _trigger, _delay: None

    await syncer._run(None)

    assert syncer.status == "held_back"
    assert syncer.status_attributes["last_success"] == previous_success
    assert syncer.status_attributes["synced_items"] == 0

    await syncer._run(None)

    assert syncer.status == "success"
    assert syncer.status_attributes["last_success"] != previous_success


@pytest.mark.asyncio
async def test_restart_restores_pending_write_expectations(syncer):
    pending = {
        syncer._pending_key("todo.b", _identity("Milk", "")): {
            "entity_id": "todo.b",
            "key": _identity("Milk", "").storage_key,
            "before": ["needs_action", ""],
            "expected": ["completed", ""],
            "item": {
                "title": "Milk", "name": "Milk",
                "status": "completed", "description": "",
            },
            "expires": 9999999999,
        }
    }
    syncer._store.async_load = AsyncMock(
        return_value={
            "snapshot": {},
            "status": {"state": "success"},
            "pending_writes": pending,
        }
    )
    syncer._schedule = lambda _trigger, _delay: None

    await syncer.async_start()

    assert syncer._pending_writes == pending


@pytest.mark.asyncio
async def test_stop_flushes_latest_snapshot(syncer):
    # Model a running syncer whose persisted state was loaded successfully.
    syncer._storage_loaded = True
    syncer._snapshot = {_identity("Milk", ""): {
        "title": "Milk", "name": "Milk",
        "status": "needs_action", "description": "",
    }}

    await syncer.async_stop()

    syncer._store._store.async_save.assert_awaited_once_with(syncer._store_data())


@pytest.mark.asyncio
async def test_read_failure_sets_non_sensitive_error_status(syncer):
    await syncer._set_status(
        "held_back", last_success="2026-11-12T12:00:00+00:00"
    )
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(side_effect=_TodoListReadError("todo.private_list"))
    syncer._schedule = lambda _trigger, _delay: None

    await syncer._run(None)

    assert syncer.status == "error"
    assert syncer.status_attributes["last_error"] is not None
    assert syncer.status_attributes["last_error_type"] == "TodoListReadError"
    assert syncer.status_attributes["last_success"] == "2026-11-12T12:00:00+00:00"
    assert syncer.status_attributes["synced_items"] == 0
    assert "todo.private_list" not in str(syncer.status_attributes)


@pytest.mark.asyncio
async def test_transient_title_normalization_failure_is_reported_as_retrying(
    syncer, caplog
):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(
        side_effect=_TitleNormalizationError(
            "todo.a", "normalization_not_reflected"
        )
    )
    scheduled = []
    syncer._schedule = lambda trigger, delay: scheduled.append((trigger, delay))

    with caplog.at_level(
        logging.WARNING, logger="custom_components.todo_sync.syncer"
    ):
        await syncer._run(None)

    assert syncer.status == "retrying"
    assert syncer.status_attributes["last_error"] is None
    assert syncer.status_attributes["last_error_type"] is None
    assert "sync_event=title_normalization_retrying" in caplog.text
    assert "sync_event=title_normalization_failed" not in caplog.text
    assert scheduled == [(None, 30)]

    # A later successful retry clears the transient state.
    syncer._sync = AsyncMock(return_value=False)
    await syncer._run(None)

    assert syncer.status == "success"


@pytest.mark.asyncio
async def test_title_normalization_write_failure_remains_an_error(syncer, caplog):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(
        side_effect=_TitleNormalizationError(
            "todo.a", "normalization_write_failed"
        )
    )
    syncer._schedule = lambda _trigger, _delay: None

    with caplog.at_level(
        logging.ERROR, logger="custom_components.todo_sync.syncer"
    ):
        await syncer._run(None)

    assert syncer.status == "error"
    assert syncer.status_attributes["last_error_type"] == "TitleNormalizationError"
    assert "sync_event=title_normalization_failed" in caplog.text


@pytest.mark.asyncio
async def test_partial_write_failure_is_reported_as_error(syncer):
    syncer._ready = lambda: True

    async def partial_failure(_trigger):
        syncer._last_synced_items = 2
        return True

    syncer._sync = AsyncMock(side_effect=partial_failure)
    syncer._schedule = lambda _trigger, _delay: None

    await syncer._run(None)

    assert syncer.status == "error"
    assert syncer.status_attributes["last_error_type"] == "WriteError"
    assert syncer.status_attributes["synced_items"] == 2


@pytest.mark.asyncio
async def test_successful_run_updates_last_success_and_count(syncer):
    syncer._ready = lambda: True

    async def successful_run(_trigger):
        syncer._last_synced_items = 4
        return False

    syncer._sync = AsyncMock(side_effect=successful_run)

    await syncer._run(None)

    assert syncer.status == "success"
    assert syncer.status_attributes["last_success"] is not None
    assert syncer.status_attributes["synced_items"] == 4


@pytest.mark.asyncio
async def test_apply_counts_create_update_and_delete_only(syncer):
    syncer._supports_description = lambda _entity_id: True
    syncer._call = AsyncMock()
    target = {
        "title": "Milk",
        "name": "Milk",
        "status": "needs_action",
        "description": "",
    }

    key = _identity("Milk", "")
    assert await syncer._apply("todo.b", {}, key, target) is True
    assert await syncer._apply("todo.b", {key: target}, key, target) is False
    assert await syncer._apply("todo.b", {key: target}, key, None) is True
    assert syncer._call.await_count == 2


@pytest.mark.asyncio
async def test_error_logs_do_not_expose_exception_messages_or_entity_ids(syncer, caplog):
    syncer._ready = lambda: True
    syncer._sync = AsyncMock(side_effect=RuntimeError("private shopping item: secret product"))
    syncer._schedule = lambda _trigger, _delay: None

    with caplog.at_level(logging.ERROR, logger="custom_components.todo_sync"):
        await syncer._run(None)

    assert "RuntimeError" in caplog.text
    assert "secret product" not in caplog.text
    assert "todo.a" not in caplog.text
    assert "todo.b" not in caplog.text
    assert "Traceback" not in caplog.text
