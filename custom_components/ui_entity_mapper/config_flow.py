"""Config Flow and Options Flow for Entity Mapper.

Each config entry represents one mapping.
- ConfigFlow  : 3-step form to create a new mapping (base -> mode -> transform).
- OptionsFlow : 3-step form to edit an existing mapping.

The mode step is kept separate from the base step so that only mapping modes
compatible with the already-chosen source/target domains are ever offered.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    ALL_SOURCE_DOMAINS,
    ALL_TARGET_DOMAINS,
    DOMAIN,
    LOXONE_WS_COMPATIBLE_MODES,
    LOXONE_WS_TARGET_DOMAINS,
    Direction,
    MappingMode,
    MODE_VALID_SOURCE_DOMAINS,
    MODE_VALID_TARGET_DOMAINS,
)


# ---------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------


def _get_entity_domain(entity_id: str) -> str:
    """Extract the domain part of an entity_id."""
    return entity_id.split(".")[0] if "." in entity_id else ""


def _get_valid_modes(
    source_domain: str,
    target_domain: str,
    *,
    use_loxone_websocket: bool = False,
) -> list[str]:
    """Return mapping modes that are valid for the given source/target domains."""
    if use_loxone_websocket:
        if target_domain not in LOXONE_WS_TARGET_DOMAINS:
            return []
        return [
            mode
            for mode in LOXONE_WS_COMPATIBLE_MODES
            if source_domain in MODE_VALID_SOURCE_DOMAINS.get(mode, [])
        ]
    return [
        mode
        for mode in MappingMode
        if source_domain in MODE_VALID_SOURCE_DOMAINS.get(mode, [])
        and target_domain in MODE_VALID_TARGET_DOMAINS.get(mode, [])
    ]


def _validate_mode_compat(
    source_domain: str,
    target_domain: str,
    mode: str,
    *,
    use_loxone_websocket: bool = False,
) -> str | None:
    """Return an error key if the combo is invalid, else None."""
    if use_loxone_websocket:
        if (
            mode not in LOXONE_WS_COMPATIBLE_MODES
            or source_domain not in MODE_VALID_SOURCE_DOMAINS.get(mode, [])
        ):
            return "invalid_source_for_mode"
        if target_domain not in LOXONE_WS_TARGET_DOMAINS:
            return "invalid_target_for_mode"
        return None
    if source_domain not in MODE_VALID_SOURCE_DOMAINS.get(mode, []):
        return "invalid_source_for_mode"
    if target_domain not in MODE_VALID_TARGET_DOMAINS.get(mode, []):
        return "invalid_target_for_mode"
    return None


def _base_mapping_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Build the voluptuous schema for step 1 (base mapping settings, no mode)."""
    return vol.Schema(
        {
            vol.Required(
                "name", default=defaults.get("name", "")
            ): selector.TextSelector(),
            vol.Required(
                "source_entity", default=defaults.get("source_entity", "")
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=ALL_SOURCE_DOMAINS)
            ),
            vol.Required(
                "target_entity", default=defaults.get("target_entity", "")
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=ALL_TARGET_DOMAINS)
            ),
            vol.Required(
                "direction",
                default=defaults.get("direction", Direction.UNIDIRECTIONAL),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(
                            value=Direction.UNIDIRECTIONAL,
                            label="Unidirectional (source -> target)",
                        ),
                        selector.SelectOptionDict(
                            value=Direction.BIDIRECTIONAL,
                            label="Bidirectional (source <-> target)",
                        ),
                    ],
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                "use_loxone_websocket",
                default=defaults.get("use_loxone_websocket", False),
            ): selector.BooleanSelector(),
            vol.Required(
                "enabled", default=defaults.get("enabled", True)
            ): selector.BooleanSelector(),
            vol.Required(
                "prevent_loop", default=defaults.get("prevent_loop", True)
            ): selector.BooleanSelector(),
            vol.Required(
                "retry_delay_seconds",
                default=defaults.get("retry_delay_seconds", 0),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=3600, step=1,
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                "max_retries",
                default=defaults.get("max_retries", 1),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=20, step=1,
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


def _mode_only_schema(valid_modes: list[str], mode_default: str) -> vol.Schema:
    """Build the schema for step 2 (mode selector, pre-filtered to compatible modes)."""
    mode_options = [
        selector.SelectOptionDict(value=m, label=m.replace("_", " ").title())
        for m in valid_modes
    ]
    return vol.Schema(
        {
            vol.Required("mode", default=mode_default): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=mode_options,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
        }
    )


def _transform_schema_for_mode(mode: str, defaults: dict[str, Any]) -> vol.Schema | None:
    """Return the transform schema for a given mode, or None if no transform is needed."""
    ns = selector.NumberSelectorConfig(
        min=-1000000000, max=1000000000, step=0.001, mode=selector.NumberSelectorMode.BOX
    )
    if mode == MappingMode.NUMERIC_PASSTHROUGH:
        return None
    if mode == MappingMode.BOOLEAN_MIRROR:
        return vol.Schema(
            {
                vol.Optional("invert", default=defaults.get("invert", False)): selector.BooleanSelector(),
            }
        )
    if mode == MappingMode.NUMERIC_THRESHOLD:
        return vol.Schema(
            {
                vol.Required("threshold", default=defaults.get("threshold", 50.0)): selector.NumberSelector(ns),
            }
        )
    if mode == MappingMode.NUMERIC_SCALED:
        return vol.Schema(
            {
                vol.Required("input_min", default=defaults.get("input_min", 0.0)): selector.NumberSelector(ns),
                vol.Required("input_max", default=defaults.get("input_max", 100.0)): selector.NumberSelector(ns),
                vol.Required("output_min", default=defaults.get("output_min", 0.0)): selector.NumberSelector(ns),
                vol.Required("output_max", default=defaults.get("output_max", 100.0)): selector.NumberSelector(ns),
                vol.Optional("invert", default=defaults.get("invert", False)): selector.BooleanSelector(),
                vol.Optional("round", default=defaults.get("round", False)): selector.BooleanSelector(),
            }
        )
    if mode == MappingMode.LIGHT_MIRROR:
        return vol.Schema(
            {
                vol.Optional("mirror_brightness", default=defaults.get("mirror_brightness", True)): selector.BooleanSelector(),
                vol.Optional("mirror_color_temp", default=defaults.get("mirror_color_temp", False)): selector.BooleanSelector(),
            }
        )
    if mode == MappingMode.EVENT_TO_NUMBER:
        code_selector = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0, max=1000, step=1, mode=selector.NumberSelectorMode.BOX
            )
        )
        pulse_selector = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=50, max=5000, step=50, mode=selector.NumberSelectorMode.BOX
            )
        )
        hold_timeout_selector = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1, max=120, step=1, mode=selector.NumberSelectorMode.BOX
            )
        )
        sec_default = str(defaults.get("secondary_source_entity") or "").strip()
        sec_key = (
            vol.Optional("secondary_source_entity", default=sec_default)
            if sec_default
            else vol.Optional("secondary_source_entity")
        )
        return vol.Schema(
            {
                sec_key: selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["event"])
                ),
                vol.Required("single_press_value", default=defaults.get("single_press_value", 2)): code_selector,
                vol.Required("double_press_value", default=defaults.get("double_press_value", 4)): code_selector,
                vol.Required("long_press_value", default=defaults.get("long_press_value", 6)): code_selector,
                vol.Required("secondary_single_press_value", default=defaults.get("secondary_single_press_value", 1)): code_selector,
                vol.Required("secondary_double_press_value", default=defaults.get("secondary_double_press_value", 3)): code_selector,
                vol.Required("secondary_long_press_value", default=defaults.get("secondary_long_press_value", 5)): code_selector,
                vol.Required("reset_value", default=defaults.get("reset_value", 0)): code_selector,
                vol.Required("pulse_duration_ms", default=defaults.get("pulse_duration_ms", 300)): pulse_selector,
                vol.Optional("hold_until_release", default=defaults.get("hold_until_release", True)): selector.BooleanSelector(),
                vol.Required("hold_max_seconds", default=defaults.get("hold_max_seconds", 10)): hold_timeout_selector,
            }
        )
    return None


def _extract_transform(mode: str, user_input: dict[str, Any]) -> dict[str, Any]:
    """Extract only the relevant transform fields for the given mode."""
    if mode == MappingMode.BOOLEAN_MIRROR:
        return {"invert": bool(user_input.get("invert", False))}
    if mode == MappingMode.NUMERIC_PASSTHROUGH:
        return {}
    if mode == MappingMode.NUMERIC_THRESHOLD:
        return {"threshold": float(user_input.get("threshold", 50.0))}
    if mode == MappingMode.NUMERIC_SCALED:
        return {
            "input_min": float(user_input.get("input_min", 0.0)),
            "input_max": float(user_input.get("input_max", 100.0)),
            "output_min": float(user_input.get("output_min", 0.0)),
            "output_max": float(user_input.get("output_max", 100.0)),
            "invert": bool(user_input.get("invert", False)),
            "round": bool(user_input.get("round", False)),
        }
    if mode == MappingMode.LIGHT_MIRROR:
        return {
            "mirror_brightness": bool(user_input.get("mirror_brightness", True)),
            "mirror_color_temp": bool(user_input.get("mirror_color_temp", False)),
        }
    if mode == MappingMode.EVENT_TO_NUMBER:
        return {
            "secondary_source_entity": str(user_input.get("secondary_source_entity") or "").strip(),
            "single_press_value": float(user_input.get("single_press_value", 2)),
            "double_press_value": float(user_input.get("double_press_value", 4)),
            "long_press_value": float(user_input.get("long_press_value", 6)),
            "secondary_single_press_value": float(user_input.get("secondary_single_press_value", 1)),
            "secondary_double_press_value": float(user_input.get("secondary_double_press_value", 3)),
            "secondary_long_press_value": float(user_input.get("secondary_long_press_value", 5)),
            "reset_value": float(user_input.get("reset_value", 0)),
            "pulse_duration_ms": int(user_input.get("pulse_duration_ms", 300)),
            "hold_until_release": bool(user_input.get("hold_until_release", True)),
            "hold_max_seconds": float(user_input.get("hold_max_seconds", 10)),
        }
    return {}



# ---------------------------------------------------------------------------
# Config Flow (one-shot entry creation)
# ---------------------------------------------------------------------------


class UiEntityMapperConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle creation of a new mapping config entry (one entry per mapping)."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        self._form_data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "UiEntityMapperOptionsFlow":
        """Return the options flow handler."""
        return UiEntityMapperOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 1: collect base mapping settings (no mode yet)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            use_loxone_ws = bool(user_input.get("use_loxone_websocket", False))
            self._form_data = {
                "id": str(uuid.uuid4()),
                "name": user_input["name"],
                "source_entity": user_input["source_entity"],
                "target_entity": user_input["target_entity"],
                "direction": (
                    Direction.UNIDIRECTIONAL
                    if use_loxone_ws
                    else user_input.get("direction", Direction.UNIDIRECTIONAL)
                ),
                "use_loxone_websocket": use_loxone_ws,
                "enabled": bool(user_input.get("enabled", True)),
                "prevent_loop": bool(user_input.get("prevent_loop", True)),
                "retry_delay_seconds": float(user_input.get("retry_delay_seconds", 0)),
                "max_retries": int(user_input.get("max_retries", 1)),
                "debounce_ms": 0,
                "throttle_ms": 0,
            }
            return await self.async_step_mode()
        return self.async_show_form(
            step_id="user",
            data_schema=_base_mapping_schema({}),
            errors=errors,
        )

    async def async_step_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 2: select the mapping mode, pre-filtered to compatible options."""
        errors: dict[str, str] = {}
        source_domain = _get_entity_domain(self._form_data.get("source_entity", ""))
        target_domain = _get_entity_domain(self._form_data.get("target_entity", ""))
        use_loxone_ws = bool(self._form_data.get("use_loxone_websocket", False))
        valid_modes = _get_valid_modes(
            source_domain, target_domain, use_loxone_websocket=use_loxone_ws
        )

        if not valid_modes:
            return self.async_show_form(
                step_id="mode",
                data_schema=vol.Schema({}),
                errors={"base": "no_valid_modes"},
            )

        if user_input is not None:
            mode = user_input["mode"]
            err = _validate_mode_compat(
                source_domain, target_domain, mode, use_loxone_websocket=use_loxone_ws
            )
            if err:
                errors["mode"] = err
            else:
                self._form_data["mode"] = mode
                if _transform_schema_for_mode(mode, {}) is None:
                    full_config = {**self._form_data, "transform": {}}
                    return self.async_create_entry(title=full_config["name"], data=full_config)
                return await self.async_step_transform()

        return self.async_show_form(
            step_id="mode",
            data_schema=_mode_only_schema(valid_modes, valid_modes[0]),
            description_placeholders={
                "source_domain": source_domain,
                "target_domain": target_domain,
            },
            errors=errors,
        )

    async def async_step_transform(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 3: configure mode-specific transform parameters."""
        mode = self._form_data.get("mode", MappingMode.BOOLEAN_MIRROR)
        schema = _transform_schema_for_mode(mode, {})

        if user_input is not None:
            full_config = {**self._form_data, "transform": _extract_transform(mode, user_input)}
            return self.async_create_entry(title=full_config["name"], data=full_config)

        return self.async_show_form(
            step_id="transform",
            data_schema=schema,
            description_placeholders={"mode_label": mode.replace("_", " ").title()},
        )

    async def async_step_import(
        self, user_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Create a mapping entry from imported data (import_mappings service)."""
        if "id" not in user_input:
            user_input = {**user_input, "id": str(uuid.uuid4())}
        return self.async_create_entry(
            title=user_input.get("name", "Imported Mapping"), data=user_input
        )


# ---------------------------------------------------------------------------
# Options Flow (edits an existing mapping entry)
# ---------------------------------------------------------------------------


class UiEntityMapperOptionsFlow(OptionsFlow):
    """Three-step options flow to edit a single mapping."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry
        self._form_data: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 1: edit base mapping settings (pre-filled from entry.data, no mode yet)."""
        defaults = dict(self._entry.data)
        errors: dict[str, str] = {}

        if user_input is not None:
            use_loxone_ws = bool(user_input.get("use_loxone_websocket", False))
            self._form_data = {
                "id": self._entry.data.get("id", str(uuid.uuid4())),
                "name": user_input["name"],
                "source_entity": user_input["source_entity"],
                "target_entity": user_input["target_entity"],
                "direction": (
                    Direction.UNIDIRECTIONAL
                    if use_loxone_ws
                    else user_input.get("direction", Direction.UNIDIRECTIONAL)
                ),
                "use_loxone_websocket": use_loxone_ws,
                "enabled": bool(user_input.get("enabled", True)),
                "prevent_loop": bool(user_input.get("prevent_loop", True)),
                "retry_delay_seconds": float(user_input.get("retry_delay_seconds", 0)),
                "max_retries": int(user_input.get("max_retries", 1)),
                "debounce_ms": 0,
                "throttle_ms": 0,
            }
            return await self.async_step_mode()

        return self.async_show_form(
            step_id="init",
            data_schema=_base_mapping_schema(defaults),
            errors=errors,
        )

    async def async_step_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 2: select mapping mode, pre-filtered to compatible options."""
        errors: dict[str, str] = {}
        source_domain = _get_entity_domain(self._form_data.get("source_entity", ""))
        target_domain = _get_entity_domain(self._form_data.get("target_entity", ""))
        use_loxone_ws = bool(self._form_data.get("use_loxone_websocket", False))
        valid_modes = _get_valid_modes(
            source_domain, target_domain, use_loxone_websocket=use_loxone_ws
        )
        mode_default = self._entry.data.get(
            "mode", valid_modes[0] if valid_modes else MappingMode.BOOLEAN_MIRROR
        )
        if mode_default not in valid_modes and valid_modes:
            mode_default = valid_modes[0]

        if not valid_modes:
            return self.async_show_form(
                step_id="mode",
                data_schema=vol.Schema({}),
                errors={"base": "no_valid_modes"},
            )

        if user_input is not None:
            mode = user_input["mode"]
            err = _validate_mode_compat(
                source_domain, target_domain, mode, use_loxone_websocket=use_loxone_ws
            )
            if err:
                errors["mode"] = err
            else:
                self._form_data["mode"] = mode
                if _transform_schema_for_mode(mode, {}) is None:
                    new_config = {**self._form_data, "transform": {}}
                    self.hass.config_entries.async_update_entry(
                        self._entry, title=new_config["name"], data=new_config
                    )
                    return self.async_create_entry(title=new_config["name"], data={"_v": int(time.time())})
                return await self.async_step_transform()

        return self.async_show_form(
            step_id="mode",
            data_schema=_mode_only_schema(valid_modes, mode_default),
            description_placeholders={
                "source_domain": source_domain,
                "target_domain": target_domain,
            },
            errors=errors,
        )

    async def async_step_transform(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Step 3: handle transform form submission."""
        mode = self._form_data.get("mode", MappingMode.BOOLEAN_MIRROR)
        existing_transform = self._entry.data.get("transform", {})

        if user_input is not None:
            new_config = {**self._form_data, "transform": _extract_transform(mode, user_input)}
            self.hass.config_entries.async_update_entry(
                self._entry, title=new_config["name"], data=new_config
            )
            return self.async_create_entry(title=new_config["name"], data={"_v": int(time.time())})

        schema = _transform_schema_for_mode(mode, existing_transform)
        return self.async_show_form(
            step_id="transform",
            data_schema=schema,
            description_placeholders={"mode_label": mode.replace("_", " ").title()},
        )
