"""Tests for event_to_number mode (classification, dual-button, pulse & hold)."""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from custom_components.ui_entity_mapper.const import MappingMode
from custom_components.ui_entity_mapper.manager import MappingManager
from custom_components.ui_entity_mapper.mapper import (
    classify_button_event,
    compute_event_to_number_action,
)
from tests.conftest import MockHass, make_state


class _FakeEntry:
    def __init__(self, data: dict[str, Any], entry_id: str = "entry-ev-1") -> None:
        self.entry_id = entry_id
        self.data = data


class _FakeEvent:
    def __init__(self, entity_id: str, old_state: Any, new_state: Any) -> None:
        self.data = {
            "entity_id": entity_id,
            "old_state": old_state,
            "new_state": new_state,
        }


def _make_mapping(transform: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": "map-ev-1",
        "name": "BILRESA Wohnküche",
        "enabled": True,
        "direction": "unidirectional",
        "source_entity": "event.bilresa_gross",
        "target_entity": "number.ikea_taster_wz",
        "mode": MappingMode.EVENT_TO_NUMBER,
        "retry_delay_seconds": 0,
        "max_retries": 0,
        "prevent_loop": True,
        "debounce_ms": 0,
        "throttle_ms": 0,
        "transform": {
            "secondary_source_entity": "event.bilresa_klein",
            "single_press_value": 2,
            "double_press_value": 4,
            "long_press_value": 6,
            "secondary_single_press_value": 1,
            "secondary_double_press_value": 3,
            "secondary_long_press_value": 5,
            "reset_value": 0,
            "pulse_duration_ms": 300,
            "hold_until_release": True,
            "hold_max_seconds": 10,
            **(transform or {}),
        },
    }


def _make_manager(hass: MockHass, mapping: dict[str, Any]) -> MappingManager:
    hass.async_create_task = lambda coro: asyncio.get_running_loop().create_task(coro)  # type: ignore[attr-defined]
    return MappingManager(hass, _FakeEntry(mapping))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Event classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("attrs", "expected"),
    [
        # Matter (e.g. IKEA BILRESA)
        ({"event_type": "multi_press_1"}, "single"),
        ({"event_type": "multi_press_2"}, "double"),
        ({"event_type": "long_press"}, "long_press"),
        ({"event_type": "long_release"}, "long_release"),
        # ZHA 2026.12 standard
        ({"event_type": "single_press"}, "single"),
        ({"event_type": "multi_press", "press_count": 1}, "single"),
        ({"event_type": "multi_press", "press_count": 2}, "double"),
        ({"event_type": "multi_press", "press_count": 3}, None),
        ({"event_type": "multi_press", "totalNumberOfPressesCounted": 2}, "double"),
        ({"event_type": "long_press_start"}, "long_press"),
        ({"event_type": "long_press_end"}, "long_release"),
        # Hue / generic
        ({"event_type": "short_release"}, "single"),
        ({"event_type": "release"}, "long_release"),
        ({"event_type": "press_start", "event_types": ["press_start"]}, "single"),
        (
            {"event_type": "press_start", "event_types": ["press_start", "single_press"]},
            None,
        ),
        # Invalid / empty
        ({}, None),
        ({"event_type": "unknown_evt"}, None),
    ],
)
def test_classify_button_event(attrs: dict[str, Any], expected: str | None) -> None:
    st = make_state("event.btn", "2026-12-29T10:00:00+00:00", attrs)
    assert classify_button_event(st) == expected


# ---------------------------------------------------------------------------
# Mapping computation (dual-button, disabled value, hold vs pulse)
# ---------------------------------------------------------------------------


def test_compute_primary_and_secondary_defaults() -> None:
    t: dict[str, Any] = {}
    target = "number.ikea_taster_wz"

    assert compute_event_to_number_action(
        make_state("event.g", "t1", {"event_type": "multi_press_1"}), target, t
    ) == (("number", "set_value", {"entity_id": target, "value": 2.0}), "pulse")

    assert compute_event_to_number_action(
        make_state("event.g", "t2", {"event_type": "multi_press_2"}), target, t
    ) == (("number", "set_value", {"entity_id": target, "value": 4.0}), "pulse")

    assert compute_event_to_number_action(
        make_state("event.g", "t3", {"event_type": "long_press"}), target, t
    ) == (("number", "set_value", {"entity_id": target, "value": 6.0}), "hold")

    assert compute_event_to_number_action(
        make_state("event.k", "t4", {"event_type": "multi_press_1"}),
        target,
        t,
        is_secondary=True,
    ) == (("number", "set_value", {"entity_id": target, "value": 1.0}), "pulse")

    assert compute_event_to_number_action(
        make_state("event.k", "t5", {"event_type": "multi_press_2"}),
        target,
        t,
        is_secondary=True,
    ) == (("number", "set_value", {"entity_id": target, "value": 3.0}), "pulse")

    assert compute_event_to_number_action(
        make_state("event.k", "t6", {"event_type": "long_press"}),
        target,
        t,
        is_secondary=True,
    ) == (("number", "set_value", {"entity_id": target, "value": 5.0}), "hold")

    assert compute_event_to_number_action(
        make_state("event.k", "t7", {"event_type": "long_release"}),
        target,
        t,
        is_secondary=True,
    ) == (("number", "set_value", {"entity_id": target, "value": 0.0}), "release")


def test_disabled_code_and_pulse_only_long_press() -> None:
    target = "number.ikea_taster_wz"
    # Value == reset_value disables that press
    assert (
        compute_event_to_number_action(
            make_state("event.g", "t1", {"event_type": "multi_press_2"}),
            target,
            {"double_press_value": 0, "reset_value": 0},
        )
        is None
    )
    # hold_until_release=False turns long_press into pulse and ignores long_release
    assert compute_event_to_number_action(
        make_state("event.g", "t2", {"event_type": "long_press"}),
        target,
        {"hold_until_release": False},
    ) == (("number", "set_value", {"entity_id": target, "value": 6.0}), "pulse")
    assert (
        compute_event_to_number_action(
            make_state("event.g", "t3", {"event_type": "long_release"}),
            target,
            {"hold_until_release": False},
        )
        is None
    )


# ---------------------------------------------------------------------------
# Manager runtime tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_single_press_pulses_and_resets() -> None:
    hass = MockHass()
    mapping = _make_mapping()
    manager = _make_manager(hass, mapping)
    scheduled: list[tuple[float, Any]] = []

    def fake_call_later(_h: Any, delay: float, cb: Any) -> Any:
        cancel = MagicMock()
        scheduled.append((delay, cb))
        return cancel

    with (
        patch("custom_components.ui_entity_mapper.manager.async_call_later", side_effect=fake_call_later),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
        assert hass.services.calls == [
            ("number", "set_value", {"entity_id": "number.ikea_taster_wz", "value": 2.0})
        ]
        assert len(scheduled) == 1
        assert scheduled[0][0] == pytest.approx(0.3)

        # Fire pulse-end timer
        scheduled[0][1](None)
        await asyncio.sleep(0)

    assert hass.services.calls[-1] == (
        "number",
        "set_value",
        {"entity_id": "number.ikea_taster_wz", "value": 0.0},
    )


@pytest.mark.asyncio
async def test_hold_until_release_and_watchdog_cancel() -> None:
    hass = MockHass()
    mapping = _make_mapping({"hold_until_release": True, "hold_max_seconds": 12})
    manager = _make_manager(hass, mapping)
    cancels: list[MagicMock] = []
    scheduled: list[tuple[float, Any]] = []

    def fake_call_later(_h: Any, delay: float, cb: Any) -> MagicMock:
        cancel = MagicMock()
        cancels.append(cancel)
        scheduled.append((delay, cb))
        return cancel

    with (
        patch("custom_components.ui_entity_mapper.manager.async_call_later", side_effect=fake_call_later),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        # Secondary button long press starts hold with 12 s watchdog
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t1", {"event_type": "long_press"}),
            reverse=False,
            force=False,
        )
        assert hass.services.calls == [
            ("number", "set_value", {"entity_id": "number.ikea_taster_wz", "value": 5.0})
        ]
        assert scheduled[0][0] == pytest.approx(12.0)

        # Stray release from primary button must NOT cancel secondary hold
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t2", {"event_type": "long_release"}),
            reverse=False,
            force=False,
        )
        assert len(hass.services.calls) == 1
        cancels[0].assert_not_called()

        # Real release from secondary button cancels watchdog and resets immediately
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t3", {"event_type": "long_release"}),
            reverse=False,
            force=False,
        )
        cancels[0].assert_called_once()
        assert hass.services.calls[-1] == (
            "number",
            "set_value",
            {"entity_id": "number.ikea_taster_wz", "value": 0.0},
        )


@pytest.mark.asyncio
async def test_watchdog_resets_if_release_lost() -> None:
    hass = MockHass()
    mapping = _make_mapping({"hold_until_release": True, "hold_max_seconds": 8})
    manager = _make_manager(hass, mapping)
    scheduled: list[tuple[float, Any]] = []

    with (
        patch(
            "custom_components.ui_entity_mapper.manager.async_call_later",
            side_effect=lambda _h, d, cb: (scheduled.append((d, cb)), MagicMock())[1],
        ),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "long_press"}),
            reverse=False,
            force=False,
        )
        assert len(scheduled) == 1 and scheduled[0][0] == pytest.approx(8.0)
        # Simulate watchdog firing (release packet lost)
        scheduled[0][1](None)
        await asyncio.sleep(0)

    assert hass.services.calls == [
        ("number", "set_value", {"entity_id": "number.ikea_taster_wz", "value": 6.0}),
        ("number", "set_value", {"entity_id": "number.ikea_taster_wz", "value": 0.0}),
    ]


@pytest.mark.asyncio
async def test_stale_reset_timer_ignored_after_new_press() -> None:
    hass = MockHass()
    mapping = _make_mapping()
    manager = _make_manager(hass, mapping)
    scheduled: list[tuple[float, Any]] = []

    with (
        patch(
            "custom_components.ui_entity_mapper.manager.async_call_later",
            side_effect=lambda _h, d, cb: (scheduled.append((d, cb)), MagicMock())[1],
        ),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
        # Second press supersedes first timer
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t2", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
        # Even if first callback somehow executes late, it MUST be ignored
        scheduled[0][1](None)
        await asyncio.sleep(0)
        assert len(hass.services.calls) == 2

        # Second timer resets cleanly
        scheduled[1][1](None)
        await asyncio.sleep(0)
        assert hass.services.calls[-1] == (
            "number",
            "set_value",
            {"entity_id": "number.ikea_taster_wz", "value": 0.0},
        )


@pytest.mark.asyncio
async def test_startup_and_reconnect_events_ignored() -> None:
    hass = MockHass()
    mapping = _make_mapping()
    manager = _make_manager(hass, mapping)

    new_st = make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"})
    for old_st in (
        None,
        make_state("event.bilresa_gross", "unknown", {}),
        make_state("event.bilresa_gross", "unavailable", {}),
        make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
    ):
        manager._on_source_state_changed(_FakeEvent("event.bilresa_gross", old_st, new_st))  # type: ignore[arg-type]
    await asyncio.sleep(0)
    assert hass.services.calls == []

    # Real transition from an earlier timestamp fires!
    with (
        patch("custom_components.ui_entity_mapper.manager.async_call_later", return_value=MagicMock()),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        old_ok = make_state("event.bilresa_gross", "t0", {"event_type": "multi_press_1"})
        manager._on_source_state_changed(_FakeEvent("event.bilresa_gross", old_ok, new_st))  # type: ignore[arg-type]
        await asyncio.sleep(0)
    assert hass.services.calls == [
        ("number", "set_value", {"entity_id": "number.ikea_taster_wz", "value": 2.0})
    ]


@pytest.mark.asyncio
async def test_teardown_cancels_pending_reset() -> None:
    hass = MockHass()
    mapping = _make_mapping()
    manager = _make_manager(hass, mapping)
    cancel_mock = MagicMock()

    with (
        patch("custom_components.ui_entity_mapper.manager.async_call_later", return_value=cancel_mock),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
    await manager.async_teardown()
    cancel_mock.assert_called_once()
