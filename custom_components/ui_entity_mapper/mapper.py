"""Pure mapping logic for Entity Mapper.

This module is intentionally free of HA service calls — it only *computes*
what service call should be made, keeping business logic easy to unit-test.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ATTR_RGB_COLOR,
    ATTR_XY_COLOR,
    ColorMode,
)

from .const import (
    LOXONE_WS_COMPATIBLE_MODES,
    LOXONE_WS_TARGET_DOMAINS,
    MappingMode,
)
from .storage import TransformConfig

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, State

_LOGGER = logging.getLogger(__name__)

# (domain, service, data) tuple describing an HA service call
ServiceCall = tuple[str, str, dict[str, Any]]

# Acceptable delta for numeric target verification (absolute units)
NUMERIC_TOLERANCE: float = 1.0


# ---------------------------------------------------------------------------
# Value scaling helper
# ---------------------------------------------------------------------------


def scale_value(
    val: float,
    in_min: float,
    in_max: float,
    out_min: float,
    out_max: float,
    *,
    invert: bool = False,
    clamp: bool = True,
    do_round: bool = False,
) -> float:
    """Linearly map *val* from [in_min, in_max] to [out_min, out_max].

    Supports inversion, clamping, and integer rounding.
    """
    if in_max == in_min:
        return out_min
    ratio = (val - in_min) / (in_max - in_min)
    if invert:
        ratio = 1.0 - ratio
    result = out_min + ratio * (out_max - out_min)
    if clamp:
        lo = min(out_min, out_max)
        hi = max(out_min, out_max)
        result = max(lo, min(hi, result))
    if do_round:
        result = float(round(result))
    return result


# ---------------------------------------------------------------------------
# Mode dispatch
# ---------------------------------------------------------------------------


def is_loxone_entity(hass: "HomeAssistant", entity_id: str) -> bool:
    """Return True if *entity_id* belongs to the ``loxone`` integration."""
    if not entity_id:
        return False
    try:
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        if registry is not None:
            entry = registry.async_get(entity_id)
            if entry is not None:
                return getattr(entry, "platform", None) == "loxone"
    except Exception:  # noqa: BLE001
        pass

    state = hass.states.get(entity_id)
    if state is not None and (state.attributes or {}).get("platform") == "loxone":
        return True
    return False


def should_use_loxone_websocket(
    hass: "HomeAssistant", target_entity_id: str, mode: str
) -> bool:
    """Return True when commands to *target_entity_id* should use Loxone WebSocket."""
    if mode == MappingMode.LOXONE_TEXT_COMMAND:
        return True
    if mode not in LOXONE_WS_COMPATIBLE_MODES:
        return False
    target_domain = target_entity_id.split(".")[0] if "." in target_entity_id else ""
    if target_domain not in LOXONE_WS_TARGET_DOMAINS:
        return False
    return is_loxone_entity(hass, target_entity_id)


def _format_loxone_number(val: float) -> str:
    """Format numeric value for Loxone WebSocket commands without trailing .0."""
    return str(int(val)) if val.is_integer() else str(val)


def build_loxone_ws_call(
    target_entity_id: str, value: str | float | int | bool
) -> ServiceCall:
    """Build a ``loxone.event_websocket_command`` call targeting an entity."""
    if isinstance(value, bool):
        value_str = "1" if value else "0"
    elif isinstance(value, (int, float)):
        value_str = _format_loxone_number(float(value))
    else:
        value_str = str(value)
    return (
        "loxone",
        "event_websocket_command",
        {"device": target_entity_id, "value": value_str},
    )


def compute_service_call(
    mode: str,
    source_state: str,
    source_entity_id: str,
    target_entity_id: str,
    transform: TransformConfig,
    *,
    use_loxone_websocket: bool = False,
) -> ServiceCall | None:
    """Return the HA service call tuple for the given mode and source state.

    Returns None if the state cannot be mapped (e.g., non-numeric string for
    a numeric mode). When ``use_loxone_websocket`` is True, scalar modes emit
    ``loxone.event_websocket_command`` instead of native domain services.
    """
    if use_loxone_websocket:
        return _compute_loxone_ws_service_call(
            mode, source_state, target_entity_id, transform
        )

    target_domain = target_entity_id.split(".")[0]

    if mode == MappingMode.BOOLEAN_MIRROR:
        return _boolean_mirror(source_state, target_domain, target_entity_id, transform)

    if mode == MappingMode.NUMERIC_PASSTHROUGH:
        return _numeric_passthrough(source_state, target_entity_id)

    if mode == MappingMode.NUMERIC_SCALED:
        return _numeric_scaled(source_state, target_domain, target_entity_id, transform)

    if mode == MappingMode.NUMERIC_THRESHOLD:
        return _numeric_threshold(source_state, target_domain, target_entity_id, transform)

    if mode == MappingMode.LIGHT_MIRROR:
        # Simple on/off without attribute context — full version handled by
        # compute_light_mirror_call() when the full State object is available.
        is_on = source_state == "on"
        service = "turn_on" if is_on else "turn_off"
        return ("light", service, {"entity_id": target_entity_id})

    if mode == MappingMode.TEXT_PASSTHROUGH:
        return _text_passthrough(source_state, target_entity_id)

    if mode == MappingMode.LOXONE_TEXT_COMMAND:
        return _loxone_text_command(source_state, target_entity_id)

    _LOGGER.warning("Unknown mapping mode: %s", mode)
    return None


# ---------------------------------------------------------------------------
# Mode implementations
# ---------------------------------------------------------------------------


def _compute_loxone_ws_service_call(
    mode: str,
    source_state: str,
    target_entity_id: str,
    transform: TransformConfig,
) -> ServiceCall | None:
    """Compute a ``loxone.event_websocket_command`` service call for any scalar mode."""
    if mode == MappingMode.BOOLEAN_MIRROR:
        if source_state == "locked":
            is_on = True
        elif source_state == "unlocked":
            is_on = False
        else:
            is_on = source_state == "on"
        if transform.get("invert", False):
            is_on = not is_on
        return build_loxone_ws_call(target_entity_id, is_on)

    if mode == MappingMode.NUMERIC_PASSTHROUGH:
        try:
            value = float(source_state)
        except (ValueError, TypeError):
            _LOGGER.debug("Cannot parse numeric state: %r", source_state)
            return None
        return build_loxone_ws_call(target_entity_id, value)

    if mode == MappingMode.NUMERIC_SCALED:
        try:
            val = float(source_state)
        except (ValueError, TypeError):
            _LOGGER.debug("Cannot parse numeric state for scaling: %r", source_state)
            return None
        scaled = scale_value(
            val,
            float(transform.get("input_min", 0)),
            float(transform.get("input_max", 100)),
            float(transform.get("output_min", 0)),
            float(transform.get("output_max", 100)),
            invert=bool(transform.get("invert", False)),
            clamp=True,
            do_round=bool(transform.get("round", False)),
        )
        return build_loxone_ws_call(target_entity_id, scaled)

    if mode == MappingMode.NUMERIC_THRESHOLD:
        try:
            val = float(source_state)
        except (ValueError, TypeError):
            _LOGGER.debug("Cannot parse numeric state for threshold: %r", source_state)
            return None
        threshold = float(transform.get("threshold", 50))
        return build_loxone_ws_call(target_entity_id, val >= threshold)

    if mode in (MappingMode.TEXT_PASSTHROUGH, MappingMode.LOXONE_TEXT_COMMAND):
        return build_loxone_ws_call(target_entity_id, source_state)

    _LOGGER.warning("Mode %s is not supported with Loxone WebSocket transport", mode)
    return None


def _boolean_mirror(
    source_state: str, target_domain: str, target_entity_id: str, transform: TransformConfig
) -> ServiceCall | None:
    """Map source ON/OFF (or locked/unlocked) to target turn_on/turn_off or lock/unlock."""
    # Normalise lock source states to boolean
    if source_state == "locked":
        is_on = True
    elif source_state == "unlocked":
        is_on = False
    else:
        is_on = source_state == "on"
    if transform.get("invert", False):
        is_on = not is_on
    if target_domain in ("switch", "light"):
        service = "turn_on" if is_on else "turn_off"
        return (target_domain, service, {"entity_id": target_entity_id})
    if target_domain == "lock":
        service = "lock" if is_on else "unlock"
        return ("lock", service, {"entity_id": target_entity_id})
    return None


def _text_passthrough(
    source_state: str,
    target_entity_id: str,
) -> ServiceCall | None:
    """Forward the source state string as-is to a text or input_text entity."""
    target_domain = target_entity_id.split(".")[0]
    return (target_domain, "set_value", {"entity_id": target_entity_id, "value": source_state})


def _loxone_text_command(
    source_state: str,
    target_entity_id: str,
) -> ServiceCall | None:
    """Send source state to a Loxone Virtual Text Input via event_websocket_command.

    Uses 'device' (entity_id) so no manual UUID entry is required.
    PyLoxone resolves the UUID internally from the entity registry.
    """
    return ("loxone", "event_websocket_command", {"device": target_entity_id, "value": source_state})


def _numeric_passthrough(
    source_state: str, target_entity_id: str
) -> ServiceCall | None:
    """Parse numeric state and forward directly to number.set_value."""
    try:
        value = float(source_state)
    except (ValueError, TypeError):
        _LOGGER.debug("Cannot parse numeric state: %r", source_state)
        return None
    return ("number", "set_value", {"entity_id": target_entity_id, "value": value})


def _numeric_scaled(
    source_state: str,
    target_domain: str,
    target_entity_id: str,
    transform: TransformConfig,
) -> ServiceCall | None:
    """Scale a numeric source value to the target range."""
    try:
        val = float(source_state)
    except (ValueError, TypeError):
        _LOGGER.debug("Cannot parse numeric state for scaling: %r", source_state)
        return None

    scaled = scale_value(
        val,
        float(transform.get("input_min", 0)),
        float(transform.get("input_max", 100)),
        float(transform.get("output_min", 0)),
        float(transform.get("output_max", 100)),
        invert=bool(transform.get("invert", False)),
        clamp=True,
        do_round=bool(transform.get("round", False)),
    )

    if target_domain == "number":
        return ("number", "set_value", {"entity_id": target_entity_id, "value": scaled})
    if target_domain == "light":
        return (
            "light",
            "turn_on",
            {"entity_id": target_entity_id, ATTR_BRIGHTNESS: int(round(scaled))},
        )
    return None


def _numeric_threshold(
    source_state: str,
    target_domain: str,
    target_entity_id: str,
    transform: TransformConfig,
) -> ServiceCall | None:
    """Turn target on when source >= threshold, off otherwise."""
    try:
        val = float(source_state)
    except (ValueError, TypeError):
        _LOGGER.debug("Cannot parse numeric state for threshold: %r", source_state)
        return None

    threshold = float(transform.get("threshold", 50))
    is_on = val >= threshold

    if target_domain in ("switch", "light"):
        service = "turn_on" if is_on else "turn_off"
        return (target_domain, service, {"entity_id": target_entity_id})
    if target_domain == "lock":
        service = "lock" if is_on else "unlock"
        return ("lock", service, {"entity_id": target_entity_id})
    return None


# ---------------------------------------------------------------------------
# Light mirror (uses full State object for attribute access)
# ---------------------------------------------------------------------------


def compute_light_mirror_call(
    source_state_obj: "State",
    target_entity_id: str,
    transform: TransformConfig,
) -> ServiceCall | None:
    """Compute a light-mirror service call using the full HA State object.

    Mirrors on/off and, optionally, brightness and colour temperature.
    """
    if source_state_obj is None:
        return None
    if source_state_obj.state not in ("on", "off"):
        return None
    if source_state_obj.state == "off":
        return ("light", "turn_off", {"entity_id": target_entity_id})

    data: dict[str, Any] = {"entity_id": target_entity_id}
    attrs = source_state_obj.attributes

    if transform.get("mirror_brightness", True):
        brightness = attrs.get(ATTR_BRIGHTNESS)
        if brightness is not None:
            data[ATTR_BRIGHTNESS] = int(brightness)

    if transform.get("mirror_color_temp", False):
        color_mode = attrs.get(ATTR_COLOR_MODE)
        if color_mode == ColorMode.COLOR_TEMP:
            color_temp = attrs.get(ATTR_COLOR_TEMP_KELVIN)
            if color_temp is not None:
                data[ATTR_COLOR_TEMP_KELVIN] = int(color_temp)
        elif color_mode in (ColorMode.RGB, ColorMode.RGBW, ColorMode.RGBWW):
            rgb = attrs.get(ATTR_RGB_COLOR)
            if rgb is not None:
                data[ATTR_RGB_COLOR] = rgb
        elif color_mode == ColorMode.XY:
            xy = attrs.get(ATTR_XY_COLOR)
            if xy is not None:
                data[ATTR_XY_COLOR] = xy
        else:
            # HS and other modes
            hs = attrs.get(ATTR_HS_COLOR)
            if hs is not None:
                data[ATTR_HS_COLOR] = hs

    return ("light", "turn_on", data)


# ---------------------------------------------------------------------------
# Event to number (stateless button/remote event entities)
# ---------------------------------------------------------------------------

_SINGLE_EVENT_TYPES = frozenset(
    {"multi_press_1", "single_press", "single", "short_release", "press_end"}
)
_DOUBLE_EVENT_TYPES = frozenset(
    {"multi_press_2", "double_press", "double", "double_push"}
)
_LONG_PRESS_EVENT_TYPES = frozenset(
    {"long_press", "long_press_start", "hold", "long_push"}
)
_LONG_RELEASE_EVENT_TYPES = frozenset(
    {"long_release", "long_press_end", "release"}
)
_EXPLICIT_SINGLE_ALTERNATIVES = frozenset(
    {"single_press", "press_end", "multi_press_1", "short_release"}
)


def classify_button_event(state_obj: "State") -> str | None:
    """Classify an HA ``event.*`` button state into a canonical action kind.

    Returns one of ``"single"``, ``"double"``, ``"long_press"``,
    ``"long_release"``, or ``None`` when the event type is missing or not
    recognised.
    """
    if state_obj is None:
        return None
    attrs = state_obj.attributes or {}
    event_type = attrs.get("event_type")
    if not isinstance(event_type, str) or not event_type:
        return None

    if event_type in _SINGLE_EVENT_TYPES:
        return "single"
    if event_type in _DOUBLE_EVENT_TYPES:
        return "double"
    if event_type in _LONG_PRESS_EVENT_TYPES:
        return "long_press"
    if event_type in _LONG_RELEASE_EVENT_TYPES:
        return "long_release"

    if event_type == "multi_press":
        raw_count = attrs.get("press_count")
        if raw_count is None:
            raw_count = attrs.get("totalNumberOfPressesCounted")
        try:
            count = int(raw_count)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        if count == 1:
            return "single"
        if count == 2:
            return "double"
        return None

    if event_type == "press_start":
        event_types = attrs.get("event_types") or ()
        if not any(t in _EXPLICIT_SINGLE_ALTERNATIVES for t in event_types):
            return "single"
        return None

    return None


def compute_event_to_number_action(
    source_state_obj: "State",
    target_entity_id: str,
    transform: TransformConfig,
    *,
    is_secondary: bool = False,
    use_loxone_websocket: bool = False,
) -> tuple[ServiceCall, str] | None:
    """Compute a ``(service_call, behavior)`` tuple for an ``event_to_number`` event.

    ``behavior`` is one of:
      - ``"pulse"``   : write the mapped code, then reset after ``pulse_duration_ms``.
      - ``"hold"``    : write the mapped code and hold until ``long_release`` (or watchdog).
      - ``"release"`` : write ``reset_value`` immediately to end an active hold.

    Returns ``None`` if the event should be ignored (unrecognised, disabled by
    setting its value equal to ``reset_value``, or ``long_release`` when
    ``hold_until_release`` is disabled).
    """
    kind = classify_button_event(source_state_obj)
    if kind is None:
        return None

    reset_val = float(transform.get("reset_value", 0))
    hold_until_release = bool(transform.get("hold_until_release", True))

    if kind == "long_release":
        if not hold_until_release:
            return None
        release_call = (
            build_loxone_ws_call(target_entity_id, reset_val)
            if use_loxone_websocket
            else ("number", "set_value", {"entity_id": target_entity_id, "value": reset_val})
        )
        return (release_call, "release")

    prefix = "secondary_" if is_secondary else ""
    if is_secondary:
        defaults = {"single": 1.0, "double": 3.0, "long_press": 5.0}
    else:
        defaults = {"single": 2.0, "double": 4.0, "long_press": 6.0}

    key_map = {
        "single": f"{prefix}single_press_value",
        "double": f"{prefix}double_press_value",
        "long_press": f"{prefix}long_press_value",
    }
    raw_val = transform.get(key_map[kind], defaults[kind])  # type: ignore[arg-type]
    value = float(raw_val)
    if value == reset_val:
        return None

    behavior = "hold" if (kind == "long_press" and hold_until_release) else "pulse"
    press_call = (
        build_loxone_ws_call(target_entity_id, value)
        if use_loxone_websocket
        else ("number", "set_value", {"entity_id": target_entity_id, "value": value})
    )
    return (press_call, behavior)


# ---------------------------------------------------------------------------
# Target-reached verification helpers
# ---------------------------------------------------------------------------


def check_boolean_target_reached(
    hass: "HomeAssistant", entity_id: str, expected_on: bool
) -> bool:
    """Return True if the target entity currently matches the expected on/off state."""
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable", "jammed"):
        return False
    domain = entity_id.split(".")[0]
    if domain == "lock":
        return (state.state == "locked") == expected_on
    return (state.state == "on") == expected_on


def check_numeric_target_reached(
    hass: "HomeAssistant",
    entity_id: str,
    expected: float,
    tolerance: float = NUMERIC_TOLERANCE,
) -> bool:
    """Return True if the target numeric entity is within *tolerance* of *expected*."""
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable"):
        return False
    try:
        current = float(state.state)
    except (ValueError, TypeError):
        return False
    return abs(current - expected) <= tolerance


def check_text_target_reached(
    hass: "HomeAssistant", entity_id: str, expected: str
) -> bool:
    """Return True if the target text entity's state equals expected."""
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable"):
        return False
    return state.state == expected
