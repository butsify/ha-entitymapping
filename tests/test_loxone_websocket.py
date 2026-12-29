"""Tests for automatic Loxone WebSocket transport detection."""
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
    is_loxone_entity,
    should_use_loxone_websocket,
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
        "name": f"Auto WS {mode}",
        "enabled": True,
        "direction": direction,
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
# Auto-detection helpers
# ---------------------------------------------------------------------------


def test_is_loxone_entity_and_should_use_ws() -> None:
    hass = MockHass()
    hass.set_state("sensor.ha_motion", "0", {"platform": "loxone"})
    hass.set_state("switch.loxone_sw", "off", {"platform": "loxone"})
    hass.set_state("light.loxone_lamp", "off", {"platform": "loxone"})
    hass.set_state("switch.shelly", "off", {"platform": "shelly"})
    hass.set_state("number.dreo", "1", {"platform": "dreo"})

    assert is_loxone_entity(hass, "sensor.ha_motion") is True  # type: ignore[arg-type]
    assert is_loxone_entity(hass, "switch.shelly") is False  # type: ignore[arg-type]
    assert is_loxone_entity(hass, "sensor.missing") is False  # type: ignore[arg-type]

    assert should_use_loxone_websocket(hass, "sensor.ha_motion", MappingMode.BOOLEAN_MIRROR) is True  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "switch.loxone_sw", MappingMode.BOOLEAN_MIRROR) is True  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "sensor.ha_motion", MappingMode.EVENT_TO_NUMBER) is True  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "light.loxone_lamp", MappingMode.LIGHT_MIRROR) is False  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "switch.shelly", MappingMode.BOOLEAN_MIRROR) is False  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "number.dreo", MappingMode.NUMERIC_PASSTHROUGH) is False  # type: ignore[arg-type]
    assert should_use_loxone_websocket(hass, "sensor.anything", MappingMode.LOXONE_TEXT_COMMAND) is True  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Config flow mode compatibility (auto-detected target_is_loxone)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source_domain", "target_domain", "target_is_loxone", "expected"),
    [
        ("event", "sensor", True, [MappingMode.EVENT_TO_NUMBER]),
        ("event", "binary_sensor", True, [MappingMode.EVENT_TO_NUMBER]),
        ("event", "sensor", False, []),
        ("binary_sensor", "sensor", True, [MappingMode.BOOLEAN_MIRROR]),
        (
            "sensor",
            "sensor",
            True,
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
            True,
            [
                MappingMode.NUMERIC_PASSTHROUGH,
                MappingMode.NUMERIC_SCALED,
                MappingMode.NUMERIC_THRESHOLD,
                MappingMode.TEXT_PASSTHROUGH,
            ],
        ),
        ("light", "light", True, [MappingMode.BOOLEAN_MIRROR, MappingMode.LIGHT_MIRROR]),
        ("sensor", "light", True, [MappingMode.NUMERIC_SCALED, MappingMode.NUMERIC_THRESHOLD]),
    ],
)
def test_auto_loxone_get_valid_modes(
    source_domain: str,
    target_domain: str,
    target_is_loxone: bool,
    expected: list[str],
) -> None:
    assert (
        _get_valid_modes(source_domain, target_domain, target_is_loxone=target_is_loxone)
        == expected
    )


@pytest.mark.parametrize(
    ("source_domain", "target_domain", "mode", "target_is_loxone", "expected_err"),
    [
        ("event", "sensor", MappingMode.EVENT_TO_NUMBER, True, None),
        ("event", "sensor", MappingMode.EVENT_TO_NUMBER, False, "invalid_target_for_mode"),
        ("binary_sensor", "sensor", MappingMode.BOOLEAN_MIRROR, True, None),
        ("sensor", "sensor", MappingMode.NUMERIC_SCALED, True, None),
        ("sensor", "binary_sensor", MappingMode.NUMERIC_THRESHOLD, True, None),
        ("light", "light", MappingMode.LIGHT_MIRROR, True, None),
        ("light", "sensor", MappingMode.LIGHT_MIRROR, True, "invalid_target_for_mode"),
        ("number", "sensor", MappingMode.BOOLEAN_MIRROR, True, "invalid_source_for_mode"),
    ],
)
def test_auto_loxone_validate_mode_compat(
    source_domain: str,
    target_domain: str,
    mode: str,
    target_is_loxone: bool,
    expected_err: str | None,
) -> None:
    assert (
        _validate_mode_compat(
            source_domain, target_domain, mode, target_is_loxone=target_is_loxone
        )
        == expected_err
    )


# ---------------------------------------------------------------------------
# Service call generation with use_loxone_websocket=True
# ---------------------------------------------------------------------------


def test_ws_compute_service_calls() -> None:
    tgt = "sensor.loxone_target"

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
    assert compute_service_call(
        MappingMode.NUMERIC_PASSTHROUGH, "12.0", "sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "12"})
    assert compute_service_call(
        MappingMode.NUMERIC_PASSTHROUGH, "12.5", "sensor.s", tgt, {}, use_loxone_websocket=True
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "12.5"})
    assert compute_service_call(
        MappingMode.NUMERIC_SCALED,
        "5000000",
        "sensor.s",
        tgt,
        {"input_min": 0, "input_max": 10000000, "output_min": 0, "output_max": 10000, "round": True},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "5000"})
    assert compute_service_call(
        MappingMode.NUMERIC_THRESHOLD,
        "800",
        "sensor.s",
        tgt,
        {"threshold": 800},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "1"})
    assert compute_service_call(
        MappingMode.TEXT_PASSTHROUGH,
        "charging",
        "sensor.s",
        tgt,
        {},
        use_loxone_websocket=True,
    ) == ("loxone", "event_websocket_command", {"device": tgt, "value": "charging"})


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
# Manager runtime tests (ZERO manual flag required!)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auto_ws_for_loxone_sensor_and_native_for_non_loxone() -> None:
    hass = MockHass()
    hass.set_state("sensor.ha_motion", "0", {"platform": "loxone"})
    hass.set_state("switch.shelly", "off", {"platform": "shelly"})

    # 1. Loxone read-only sensor target -> auto WebSocket, NO retry!
    m_lox = _make_mapping(
        MappingMode.BOOLEAN_MIRROR,
        "binary_sensor.motion",
        "sensor.ha_motion",
        retry_delay_seconds=5.0,
        max_retries=3,
    )
    mgr_lox = _make_manager(hass, m_lox)
    called_later: list[Any] = []
    with (
        patch("custom_components.ui_entity_mapper.manager.async_call_later", side_effect=lambda _h, d, _cb: called_later.append(d)),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await mgr_lox._do_process_mapping(
            m_lox, make_state("binary_sensor.motion", "on"), reverse=False, force=True
        )
    assert hass.services.calls == [
        ("loxone", "event_websocket_command", {"device": "sensor.ha_motion", "value": "1"})
    ]
    assert called_later == []

    # 2. Non-Loxone target -> native switch.turn_on!
    hass.services.reset()
    m_sh = _make_mapping(MappingMode.BOOLEAN_MIRROR, "binary_sensor.motion", "switch.shelly")
    mgr_sh = _make_manager(hass, m_sh)
    with patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"):
        await mgr_sh._do_process_mapping(
            m_sh, make_state("binary_sensor.motion", "on"), reverse=False, force=True
        )
    assert hass.services.calls == [("switch", "turn_on", {"entity_id": "switch.shelly"})]


@pytest.mark.asyncio
async def test_bidirectional_loxone_switch_keeps_listener_and_uses_ws() -> None:
    hass = MockHass()
    hass.set_state("switch.loxone_carport", "off", {"platform": "loxone"})
    hass.set_state("lock.nuki", "unlocked", {"platform": "nuki"})

    mapping = _make_mapping(
        MappingMode.BOOLEAN_MIRROR,
        "switch.loxone_carport",
        "lock.nuki",
        direction=Direction.BIDIRECTIONAL,
        retry_delay_seconds=10.0,
        max_retries=1,
        transform={"invert": True},
    )
    mgr = _make_manager(hass, mapping)
    tracked: list[list[str]] = []

    def fake_track(_h: Any, entities: list[str], _cb: Any) -> Any:
        tracked.append(list(entities))
        return lambda: None

    scheduled: list[float] = []
    with (
        patch("custom_components.ui_entity_mapper.manager.async_track_state_change_event", side_effect=fake_track),
        patch("custom_components.ui_entity_mapper.manager.async_call_later", side_effect=lambda _h, d, _cb: (scheduled.append(d), MagicMock())[1]),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        mgr._register_listeners()
        assert tracked == [["switch.loxone_carport"], ["lock.nuki"]]

        # Forward: Loxone -> Nuki uses native lock.lock
        await mgr._do_process_mapping(
            mapping, make_state("switch.loxone_carport", "off"), reverse=False, force=True
        )
        assert hass.services.calls[-1] == ("lock", "lock", {"entity_id": "lock.nuki"})

        # Reverse: Nuki -> Loxone uses WebSocket AND checks switch state for retry!
        hass.services.reset()
        scheduled.clear()
        await mgr._do_process_mapping(
            mapping, make_state("lock.nuki", "locked"), reverse=True, force=True
        )
        assert hass.services.calls[-1] == (
            "loxone",
            "event_websocket_command",
            {"device": "switch.loxone_carport", "value": "0"},
        )
        assert scheduled == []  # switch.loxone_carport is already "off"


@pytest.mark.asyncio
async def test_auto_ws_event_to_number_pulse_and_hold() -> None:
    hass = MockHass()
    hass.set_state("sensor.ha_ikea_schalter_wz", "0", {"platform": "loxone"})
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
    mgr = _make_manager(hass, mapping)
    scheduled: list[tuple[float, Any]] = []

    with (
        patch(
            "custom_components.ui_entity_mapper.manager.async_call_later",
            side_effect=lambda _h, d, cb: (scheduled.append((d, cb)), MagicMock())[1],
        ),
        patch("custom_components.ui_entity_mapper.manager.async_dispatcher_send"),
    ):
        await mgr._do_process_mapping(
            mapping,
            make_state("event.bilresa_gross", "t1", {"event_type": "multi_press_1"}),
            reverse=False,
            force=False,
        )
        assert scheduled[0][0] == pytest.approx(0.3)
        scheduled[0][1](None)
        await asyncio.sleep(0)

        await mgr._do_process_mapping(
            mapping,
            make_state("event.bilresa_klein", "t2", {"event_type": "long_press"}),
            reverse=False,
            force=False,
        )
        await mgr._do_process_mapping(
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
