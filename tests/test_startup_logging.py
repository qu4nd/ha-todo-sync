"""Tests for startup-related log behavior."""

import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.todo_sync.const import CONF_LIST_A, CONF_LIST_B
from custom_components.todo_sync.syncer import (
    MISSING_ENTITY_WARNING_SECONDS,
    TodoSyncer,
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
async def test_missing_entity_during_startup_does_not_warn(syncer, hass, caplog):
    hass.states.async_set("todo.a", "ready")
    syncer._schedule = Mock()

    with caplog.at_level(logging.WARNING, logger="custom_components.todo_sync"):
        with patch(
            "custom_components.todo_sync.syncer.time.monotonic", return_value=100
        ):
            await syncer._run(None)

    assert syncer.status == "waiting"
    assert "sync_event=list_unavailable" not in caplog.text


@pytest.mark.asyncio
async def test_persistently_missing_entity_warns_after_five_minutes_once(
    syncer, hass, caplog
):
    hass.states.async_set("todo.a", "ready")
    syncer._schedule = Mock()

    with caplog.at_level(logging.WARNING, logger="custom_components.todo_sync"):
        with patch(
            "custom_components.todo_sync.syncer.time.monotonic",
            side_effect=[100, 100 + MISSING_ENTITY_WARNING_SECONDS, 500],
        ):
            await syncer._run(None)
            assert "sync_event=list_unavailable" not in caplog.text

            await syncer._run(None)
            assert "sync_event=list_unavailable" in caplog.text
            assert "duration_seconds=300" in caplog.text

            await syncer._run(None)

    assert caplog.text.count("sync_event=list_unavailable") == 1


@pytest.mark.asyncio
async def test_unavailable_entity_still_warns_immediately(syncer, hass, caplog):
    hass.states.async_set("todo.a", "ready")
    hass.states.async_set("todo.b", "unavailable")
    syncer._schedule = Mock()

    with caplog.at_level(logging.WARNING, logger="custom_components.todo_sync"):
        await syncer._run(None)

    assert "sync_event=list_unavailable" in caplog.text
    assert "state=unavailable" in caplog.text
