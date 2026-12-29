# Entity Mapper

<img src="https://raw.githubusercontent.com/butsify/ha-entitymapping/main/custom_components/ui_entity_mapper/brand/logo.svg" alt="Entity Mapper logo" width="96" height="96" />

A HACS-installable Home Assistant custom integration that lets you create
rule-based mappings between entities entirely through the UI — no YAML
automations required.

---

## Features

- **Full UI management** — create, edit, and delete mappings directly from Settings → Devices & Services.
- **Mapping modes** — boolean mirror, numeric pass-through, numeric scaled, numeric threshold, light mirror, text pass-through, Loxone text command, and **event to number** (dual-button remotes with pulse & true hold-until-release).
- **Lock entity support** — boolean mirror and numeric threshold modes support `lock` as source and target.
- **Bidirectional support** — propagate state changes in both directions with built-in ping-pong loop prevention.
- **Configurable retry** — retry a failed command up to *N* times after a configurable delay.
- **Per-mapping dashboard device** — each mapping appears as its own device with enabled-switch, last-result sensor, success/failure counters, last-error text, and a run-once button.
- **Services** — reload, enable, disable, run-once, export, and import mappings programmatically.

---

## Installation via HACS

1. Open HACS in your Home Assistant instance.
2. Click the **⋮ menu** → **Custom repositories**.
3. Add `https://github.com/butsify/ha-entitymapping` as type **Integration**.
4. Search for **Entity Mapper** and click **Download**.
5. Restart Home Assistant.

---

## Creating a Mapping

1. Go to **Settings → Devices & Services**.
2. Find the **Entity Mapper** integration card and click **+ Add service**.
3. Fill in the three-step form:

**Step 1 — Basic settings**

| Field | Description |
|---|---|
| Mapping name | Human-readable label shown on the device card |
| Source entity | The entity whose state changes drive the mapping |
| Target entity | The entity that receives commands |
| Direction | `Unidirectional (source -> target)` or `Bidirectional (source <-> target)` |
| Enabled | Toggle the mapping on/off without deleting it |

> **Automatic Loxone WebSocket transport:** Whenever the target entity belongs to the `loxone` integration (`sensor`, `binary_sensor`, `switch`, `number`, `text`, `input_text`), commands are **automatically** sent via `loxone.event_websocket_command` — no extra toggle required. This works seamlessly with read-only `sensor.*` / `binary_sensor.*` Loxone targets (`Visu = off`, `Status display only`) across all scalar modes and `event_to_number`, while non-Loxone targets continue using standard Home Assistant services.
| Prevent feedback loops | Suppresses echo events after our own writes (recommended `on`) |
| Retry delay (s) | Seconds to wait before retrying if the target did not reach the desired state (`0` = no retry) |
| Max retries | Number of retry attempts (`0` disables retries even if a delay is set) |

**Step 2 — Select Mode**

Select a mapping mode from the filtered list (only modes compatible with your chosen source/target domains are shown).

**Step 3 — Transform Settings**

Fill in the mode-specific transform parameters (e.g. threshold, scale range, invert, mirror options). This step is skipped for `Numeric passthrough` which has no parameters.

---

## Managing Existing Mappings

Each mapping appears as a service under the **Entity Mapper** integration card:

- **Edit** (pencil icon) — opens the three-step form pre-filled with current values.
- **Delete** (three-dot menu → Delete) — permanently removes the mapping and all its entities.
- **Enable/Disable** — use the `Enabled` switch on the mapping's device card, or the `enabled` field when editing.

---

## Mapping Modes

### A. Boolean Mirror

Mirrors the on/off (or locked/unlocked) state of the source to the target.

- **Source domains:** `binary_sensor`, `switch`, `light`, `lock`
- **Target domains:** `switch`, `light`, `lock`
- **Transform:** `Invert output` — reverses the state before writing

```
source ON     →  target turn_on  (or lock)
source OFF    →  target turn_off (or unlock)
source locked →  target lock
```

---

### B. Numeric Pass-through

Parses the source's numeric state and writes it directly to a `number` entity.

- **Source domains:** `sensor`, `number`
- **Target domains:** `number`

---

### C. Numeric Scaled

Linearly maps the source value from `[input_min, input_max]` to `[output_min, output_max]`.

- **Source domains:** `sensor`, `number`
- **Target domains:** `number`, `light`
- **Transform options:** `Invert output`, `Round to nearest integer`

**Example:** `sensor.brightness_x → light.terrace` (0–1000 lux → 0–255 brightness)

---

### D. Numeric Threshold

Turns the target **on** when `source >= threshold`, **off** otherwise.

- **Source domains:** `sensor`, `number`
- **Target domains:** `switch`, `light`, `lock`

**Example:** `sensor.co2_ppm → switch.ventilation` (threshold 800)

---

### E. Light Mirror

Mirrors on/off and optionally brightness and colour temperature from one light to another.

- **Source domains:** `light`
- **Target domains:** `light`
- **Transform options:** `Mirror brightness`, `Mirror colour temperature`

---

### F. Event to Number (Buttons & Remotes)

Maps stateless button/remote `event.*` entities (Matter, ZHA 2026.12+, Hue, etc.) to a numeric target (e.g. a Loxone Virtual Analog Input feeding a `Stufenauswahl` / Step Selector).

- **Source domains:** `event` (optional second `event` entity for dual-button remotes)
- **Target domains:** `number`
- **Default codes:** Primary button `2` (single), `4` (double), `6` (long); Secondary button `1` (single), `3` (double), `5` (long); Idle/reset `0`
- **Supported event types:**
  - Single press: `multi_press_1`, `single_press`, `single`, `short_release`, `press_end`, `multi_press` (`press_count == 1`)
  - Double press: `multi_press_2`, `double_press`, `double`, `double_push`, `multi_press` (`press_count == 2`)
  - Long press start: `long_press`, `long_press_start`, `hold`, `long_push`
  - Long press release: `long_release`, `long_press_end`, `release`
- **Pulse & true hold-until-release:**
  - Single and double presses send their code, wait `pulse_duration_ms` (default `300 ms`), then reset to `reset_value` (`0`).
  - With `hold_until_release` enabled (default), `long_press` holds its value until `long_release` arrives (forwarding the real hold duration for dimming or blinds), backed by a configurable `hold_max_seconds` safety timeout (default `10 s`).
  - Cached event timestamps restored on HA restart or reconnect (`old_state` is `None`/`unknown`/`unavailable`) are ignored so buttons never false-fire.
  - Rapid button sequences are queued per mapping, and a generation token guarantees stale reset timers can never overwrite newer presses.

---

## Direction

### Unidirectional

State changes flow **source → target** only.

### Bidirectional

State changes flow in **both directions**. The integration listens to both entities and propagates changes on either side to the other.

**Loop prevention** (enabled by default): after writing to an entity, any state-change events from that entity within 2 seconds are treated as echoes and suppressed.

---

## Retry

| retry_delay_seconds | max_retries | Behaviour |
|---|---|---|
| 0 | any | No retry |
| any | 0 | No retry |
| 5 | 1 | Retry once after 5 s |
| 10 | 3 | Up to 3 retries, 10 s apart |

---

## Per-mapping Device Entities

Every mapping creates a device with these entities:

| Entity | Type | Description |
|---|---|---|
| `switch.<name>_enabled` | Switch (Config) | Enable / disable the mapping |
| `sensor.<name>_last_result` | Sensor | `success` / `failure` / `pending` |
| `sensor.<name>_success_count` | Sensor | Cumulative successes |
| `sensor.<name>_failure_count` | Sensor | Cumulative failures |
| `text.<name>_last_error` | Text (Diagnostic) | Last error message (read-only) |
| `button.<name>_run_once` | Button (Config) | Manually trigger the mapping |

---

## Services

| Service | Description |
|---|---|
| `ui_entity_mapper.reload` | Reload all mapping entries |
| `ui_entity_mapper.enable_mapping` | Enable a mapping by its UUID |
| `ui_entity_mapper.disable_mapping` | Disable a mapping by its UUID |
| `ui_entity_mapper.run_mapping_once` | Manually trigger a mapping by its UUID |
| `ui_entity_mapper.export_mappings` | Return all mappings as a service response |
| `ui_entity_mapper.import_mappings` | Bulk-import a list of mapping configs |

---

## Development & Testing

```bash
pip install pytest pytest-asyncio homeassistant
pytest tests/ -v
```

---


---

## License

MIT