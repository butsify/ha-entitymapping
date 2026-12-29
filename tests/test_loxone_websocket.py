"""Tests for use_loxone_websocket transport across all unidirectional modes."""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from custom_components.ui_entity_mapper.config_flow import (
    _get_valid_modes,
    _validate_mode_compat,
)
from custom_components.ui_entity_mapper.const import Direction, MappingMode
from custom_components.ui_entity_mapper.manager import MappingManager
from custom_components.ui_entity_mapper.mapper import (
    compute_event_to_number_action,
    compute_service_call,
)
from tests.conftest import MockHass, make_state


class _FakeEntry:
    def __init__(self, data: dict[str, Any], entry_id: str = "entry-ws-1") -> None:
        self.entry_id = entry_id
        self.data = data


def _make_mapping(
    mode: str,
    source: str,
    target: str,
    *,
    direction: str = Direction.UNIDIRECTIONAL,
    retry_delay_seconds: float = 0.0,
    max_retries: int = 0,
    transform: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": f"map-{mode}",
        "name": f"WS {mode}",
        "enabled": True,
        "direction": direction,
        "use_loxone_websocket": True,
        "source_entity": source,
        "target_entity": target,
        "mode": mode,
        "retry_delay_seconds": retry_delay_seconds,
        "max_retries": max_retries,
        "prevent_loop": True,
        "debounce_ms": 0,
        "throttle_ms": 0,
        "transform": transform or {},
    }


def _make_manager(hass: MockHass, mapping: dict[str, Any]) -> MappingManager:
    hass.async_create_task = lambda coro: asyncio.get_running_loop().create_task(coro)  # type: ignore[attr-defined]
    return MappingManager(hass, _FakeEntry(mapping))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Config flow mode compatibility
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source_domain", "target_domain", "expected"),
    [
        ("event", "sensor", [MappingMode.EVENT_TO_NUMBER]),
        ("event", "binary_sensor", [MappingMode.EVENT_TO_NUMBER]),
        ("binary_sensor", "sensor", [MappingMode.BOOLEAN_MIRROR]),
        (
            "sensor",
            "sensor",
            [
                MappingMode.NUMERIC_PASSTHROUGH,
                MappingMode.NUMERIC_SCALED,
                MappingMode.NUMERIC_THRESHOLD,
                MappingMode.TEXT_PASSTHROUGH,
            ],
        ),
        (
            "sensor",
            "binary_sensor",
            [
                MappingMode.NUMERIC_PASSTHROUGH,
                MappingMode.NUMERIC_SCALED,
                MappingMode.NUMERIC_THRESHOLD,
                MappingMode.TEXT_PASSTHROUGH,
            ],
        ),
        ("light", "sensor", [MappingMode.BOOLEAN_MIRROR]),
        ("sensor", "light", []),
        ("light", "light", []),
    ],
)
def test_ws_get_valid_modes(
    source_domain: str, target_domain: str, expected: list[str]
) -> None:
    assert _get_valid_modes(
        source_domain, target_domain, use_loxone_websocket=True
    ) == expected


@pytest.mark.parametrize(
    ("source_domain", "target_domain", "mode", "expected_err"),
    [
        ("event", "sensor", MappingMode.EVENT_TO_NUMBER, None),
        ("binary_sensor", "sensor", MappingMode.BOOLEAN_MIRROR, None),
        ("sensor", "sensor", MappingMode.NUMERIC_SCALED, None),
        ("sensor", "binary_sensor", MappingMode.NUMERIC_THRESHOLD, None),
        ("light", "sensor", MappingMode.LIGHT_MIRROR, "invalid_source_for_mode"),
        ("event", "light", MappingMode.EVENT_TO_NUMBER, "invalid_target_for_mode"),
        ("number", "sensor", MappingMode.BOOLEAN_MIRROR, "invalid_source_for_mode"),
    ],
)
def test_ws_validate_mode_compat(
    source_domain: str, target_domain: str, mode: str, expected_err: str | None
) -> None:
    assert (
        _validate_mode_compat(
            source_domain, target_domain, mode, use_loxone_websocket=True
        )
        == expected_err
    )


# ---------------------------------------------------------------------------
# Service call generation with use_loxone_websocket=True
# ---------------------------------------------------------------------------


def test_ws_compute_service_calls() -> None:
    tgt = "sensor.loxone_target"

    # Boolean mirror (including lock & invert)
    assert compute_service_call(
        MappingMode.BOOLEAN_MIRROR, "on", "binary_sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "1"})
    assert compute_service_call(
        MappingMode.BOOLEAN_MIRROR, "off", "binary_sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "0"})
    assert compute_service_call(
        MappingMode.BOOLEAN_MIRROR,
        "locked",
        "lock.s",
        tgt,
        {"invert": True},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "0"})

    # Numeric passthrough (strips trailing .0)
    assert compute_service_call(
        MappingMode.NUMERIC_PASSTHROUGH, "12.0", "sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "12"})
    assert compute_service_call(
        MappingMode.NUMERIC_PASSTHROUGH, "12.5", "sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "12.5"})
    assert compute_service_call(
        MappingMode.NUMERIC_PASSTHROUGH, "unavailable", "sensor.s", tgt, {}, use_loxone_websocket=True
    ) is None

    # Numeric scaled
    assert compute_service_call(
        MappingMode.NUMERIC_SCALED,
        "5000000",
        "sensor.s",
        tgt,
        {"input_min": 0, "input_max": 10000000, "output_min": 0, "output_max": 10000, "round": True},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "5000"})

    # Numeric threshold
    assert compute_service_call(
        MappingMode.NUMERIC_THRESHOLD,
        "800",
        "sensor.s",
        tgt,
        {"threshold": 800},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "1"})
    assert compute_service_call(
        MappingMode.NUMERIC_THRESHOLD,
        "799.9",
        "sensor.s",
        tgt,
        {"threshold": 800},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "0"})

    # Text passthrough
    assert compute_service_call(
        MappingMode.TEXT_PASSTHROUGH,
        "charging",
        "sensor.s",
        tgt,
        {},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "charging"})

    # Unsupported non-scalar mode
    assert compute_service_call(
        MappingMode.LIGHT_MIRROR, "on", "light.s", tgt, {}, use_loxone_websocket=True
    ) is None


def test_ws_event_to_number_action() -> None:
    tgt = "sensor.ha_ikea_schalter_wz"
    assert compute_event_to_number_action(
        make_state("event.g", "t1", {"event_type": "multi_press_1"}),
        tgt,
        {},
        use_loxone_websocket=True,
    ) == (("loxone", "event_websocket_command", {"device": tgt, "value": "2"}), "pulse")
    assert compute_event_to_number_action(
        make_state("event.k", "t2", {"event_type": "long_press"}),
        tgt,
        {"hold_until_release": True},
        is_secondary=True,
        use_loxone_websocket=True,
    ) == (("loxone", "event_websocket_command", {"device": tgt, "value": "5"}), "hold")
    assert compute_event_to_number_action(
        make_state("event.k", "t3", {"event_type": "long_release"}),
        tgt,
        {"hold_until_release": True},
        is_secondary=True,
        use_loxone_websocket=True,
    ) == (("loxone", "event_websocket_command", {"device": tgt, "value": "0"}), "release")


# ---------------------------------------------------------------------------
# Manager runtime tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ws_boolean_mirror_skips_retry_and_bidir_listener() -> None:
    hass = MockHass()
    mapping = _make_mapping(
        MappingMode.BOOLEAN_MIRROR,
        "binary_sensor.motion",
        "sensor.ha_motion",
        direction=Direction.BIDIRECTIONAL,
        retry_delay_seconds=5.0,
        max_retries=3,
    )
    manager = _make_manager(hass, mapping)
    tracked_entities: list[list[str]] = []

    def fake_track(_h: Any, entities: list[str], _cb: Any) -> Any:
        tracked_entities.append(list(entities))
        return lambda: None

    called_later: list[Any] = []
    with (
        patch("custom_components.ui_entity_mapper.manager.async_track_state_change_event", side_effect=fake_track),
        patch("custom_components.ui_entity_mapper.manager.async_call_later", side_effect=lambda _h, d, _cb: called_later.append(d)),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        manager._register_listeners()
        assert tracked_entities == [["binary_sensor.motion"]]

        await manager._do_process_mapping(
            mapping,
            make_state("binary_sensor.motion", "on"),
            reverse=False,
            force=True,
        )

    assert hass.services.calls == [
        ("loxone", "event_websocket_command", {"device": "sensor.ha_motion", "value": "1"})
    ]
    assert called_later == []


@pytest.mark.asyncio
async def test_ws_event_to_number_pulse_and_hold_runtime() -> None:
    hass = MockHass()
    mapping = _make_mapping(
        MappingMode.EVENT_TO_NUMBER,
        "event.bilresa_gross",
        "sensor.ha_ikea_schalter_wz",
        transform={
            "secondary_source_entity": "event.bilresa_klein",
            "pulse_duration_ms": 300,
            "hold_until_release": True,
            "hold_max_seconds": 10,
        },
    )
    manager = _make_manager(hass, mapping)
    scheduled: list[tuple[float, Any]] = []

    with (
        patch(
            "custom_components.ui_entity_mapper.manager.async_call_later",
            side_effect=lambda _h, d, cb: (scheduled.append((d, cb)), MagicMock())[1],
        ),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        # Single press -> "2", then reset -> "0" after 0.3s
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
        assert scheduled[0][0] == pytest.approx(0.3)
        scheduled[0][1](None)
        await asyncio.sleep(0)

        # Secondary long_press -> "5", then long_release -> "0"
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t2", {"event_type": "long_press"}),
            reverse=False,
            force=False,
        )
        await manager._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t3", {"event_type": "long_release"}),
            reverse=False,
            force=False,
        )

    assert hass.services.calls == [
        ("loxone", "event_websocket_command", {"device": "sensor.ha_ikea_schalter_wz", "value": "2"}),
        ("loxone", "event_websocket_command", {"device": "sensor.ha_ikea_schalter_wz", "value": "0"}),
        ("loxone", "event_websocket_command", {"device": "sensor.ha_ikea_schalter_wz", "value": "5"}),
        ("loxone", "event_websocket_command", {"device": "sensor.ha_ikea_schalter_wz", "value": "0"}),
    ]
