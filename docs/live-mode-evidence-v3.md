# Live Ecodan mode reporting evidence v3

This **administrator-only**, **read-only**, **single-snapshot** diagnostic distinguishes:

1. **Mode continuity:** The configured actual-operation state and its `last_changed` / `last_updated` timestamps.
2. **Home Assistant reporting:** `last_reported` records an entity write that may occur without a state or attribute change.
3. **Device/cloud communication:** Explicitly **not independently verified** in v3. A Home Assistant entity write, a healthy coordinator, or a cloud websocket does not prove a new physical-device reading.

## Download

Open the Home Energy Intelligence panel, choose **Settings**, find **Historical Ecodan evidence export**, select the heat pump, and click **Download live mode reporting JSON (v3)**. The download reads only the heat pump's configured `state_entity`, not a user-supplied arbitrary entity. The export includes the live HA state timestamp fields but does not query or change Recorder, InfluxDB, MELCloud Home, HEI storage, or any device settings.

The WebSocket command is `home_energy_intelligence/live_mode_evidence` with `equipment_id`, and requires administrator permission. Response: `{ "filename": "hei-live-mode-evidence-...json", "json": "..." }`.

## Contract

The JSON has `contract_version: 3`, `diagnostic_type: live_mode_reporting_snapshot`, `captured_at_utc`, and separate objects:

- `source_registration`: configured entity ID, whether its entity-registry entry belongs to a configuration entry, **verified** integration domain when known, and an ownership classification. No config-entry ID, name, or account email is included.
- `mode_evidence`: source state (or configured state attribute), **configured** category, UTC last-changed/last-updated timestamps and elapsed ages. Configured category is not independent proof of physical operation.
- `reporting_evidence`: UTC `last_reported` and elapsed age, or `null` when unavailable. It never substitutes `last_updated` for an absent `last_reported`.
- `communication_evidence`: explicit `not_independently_verified` / `unknown`. No inferred device heartbeat.
- `scope`: all mutation/reprocessing/allocator/COP effects are false.

Missing/unavailable/unknown states and future timestamps do not get fabricated valid evidence. Snapshot age is meaningful only at the `captured_at_utc` instant. Comparison of two exports may show repeated reporting but **is not persistent sampling**.

## Boundaries

- This new endpoint does **not** change checkpoint replay contract v2, stored records, meter reconciliation, seasonal COP, verified regression, Primary COP, or the 99.999% completeness rule.
- It does not repair November 13, 2026 or rewrite any history.
- The original time of a Recorder-reconstructed checkpoint boundary remains unknown unless independently sourced.
- `last_reported` is a Home Assistant 2024.4+ concept. Historical Recorder state-change rows do not necessarily preserve unchanged-state reports.
- To promote confidence in future operation intervals, HEI would need validated, durable, independently sourced device communication evidence with explicit failure behavior. That is a **separate future proposal**.

A linked `melcloud_home` configuration entry confirms the registry domain only; it does not independently prove whether Home Assistant loaded a built-in or custom override of that domain.
