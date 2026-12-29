"""Constants for Entity Mapper."""
from __future__ import annotations

from enum import StrEnum

DOMAIN = "ui_entity_mapper"

# Loop prevention: state changes on a target within this window after our
# own write are treated as echoes and suppressed.
LOOP_GUARD_WINDOW: float = 2.0  # seconds

# Dispatcher signal format string - use .format(mapping_id=id)
SIGNAL_MAPPING_UPDATED = f"{DOMAIN}_mapping_updated_{{mapping_id}}"


class MappingMode(StrEnum):
    """Supported mapping modes."""

    BOOLEAN_MIRROR = "boolean_mirror"
    NUMERIC_PASSTHROUGH = "numeric_passthrough"
    NUMERIC_SCALED = "numeric_scaled"
    NUMERIC_THRESHOLD = "numeric_threshold"
    LIGHT_MIRROR = "light_mirror"
    TEXT_PASSTHROUGH = "text_passthrough"
    LOXONE_TEXT_COMMAND = "loxone_text_command"
    EVENT_TO_NUMBER = "event_to_number"


class Direction(StrEnum):
    """Mapping direction."""

    UNIDIRECTIONAL = "unidirectional"
    BIDIRECTIONAL = "bidirectional"


# Valid source entity domains per mapping mode
MODE_VALID_SOURCE_DOMAINS: dict[str, list[str]] = {
    MappingMode.BOOLEAN_MIRROR: ["binary_sensor", "switch", "light", "lock"],
    MappingMode.NUMERIC_PASSTHROUGH: ["sensor", "number"],
    MappingMode.NUMERIC_SCALED: ["sensor", "number"],
    MappingMode.NUMERIC_THRESHOLD: ["sensor", "number"],
    MappingMode.LIGHT_MIRROR: ["light"],
    MappingMode.TEXT_PASSTHROUGH: ["sensor", "text", "input_text"],
    MappingMode.LOXONE_TEXT_COMMAND: ["sensor", "text", "input_text"],
    MappingMode.EVENT_TO_NUMBER: ["event"],
}

# Valid target entity domains per mapping mode
MODE_VALID_TARGET_DOMAINS: dict[str, list[str]] = {
    MappingMode.BOOLEAN_MIRROR: ["switch", "light", "lock"],
    MappingMode.NUMERIC_PASSTHROUGH: ["number"],
    MappingMode.NUMERIC_SCALED: ["number", "light"],
    MappingMode.NUMERIC_THRESHOLD: ["switch", "light", "lock"],
    MappingMode.LIGHT_MIRROR: ["light"],
    MappingMode.TEXT_PASSTHROUGH: ["text", "input_text"],
    MappingMode.LOXONE_TEXT_COMMAND: ["sensor"],
    MappingMode.EVENT_TO_NUMBER: ["number"],
}

# All source domains that can appear in the entity selector
ALL_SOURCE_DOMAINS = ["binary_sensor", "switch", "sensor", "number", "light", "lock", "text", "input_text", "event"]

# All target domains that can appear in the entity selector
ALL_TARGET_DOMAINS = ["switch", "number", "light", "lock", "text", "input_text", "sensor", "binary_sensor"]

# Loxone WebSocket transport: sends via loxone.event_websocket_command(device=..., value=...)
# so any Loxone entity (including read-only sensor/binary_sensor) can be selected from the dropdown.
LOXONE_WS_TARGET_DOMAINS: list[str] = [
    "sensor",
    "binary_sensor",
    "switch",
    "number",
    "text",
    "input_text",
]
LOXONE_WS_COMPATIBLE_MODES: list[str] = [
    MappingMode.BOOLEAN_MIRROR,
    MappingMode.NUMERIC_PASSTHROUGH,
    MappingMode.NUMERIC_SCALED,
    MappingMode.NUMERIC_THRESHOLD,
    MappingMode.TEXT_PASSTHROUGH,
    MappingMode.EVENT_TO_NUMBER,
]
