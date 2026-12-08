# Persisted daily allocation diagnostic

In Settings → Historical Ecodan evidence export, select the local day in **Start**, then choose **Download persisted daily allocation JSON**. The endpoint requires an administrator and reads one existing electrical daily row through SQLite read-only mode. It does not reconstruct, backfill, or save measurements. The export uses only the Start date; the End date applies to other evidence exports. If no electrical daily row exists, it returns `not_found`.

Example shape for 2026-11-13 (the subtotals below come from the supplied History CSV; gate values and equipment details are deliberately placeholders until exported from the actual database):

```json
{
  "local_date": "2026-11-13",
  "canonical": {
    "known_space_heating_kwh": 16.79652483985263,
    "known_dhw_kwh": 3.764865160147444,
    "space_heating_kwh": null,
    "dhw_kwh": null
  },
  "quality_layers": {"allocation_coverage": {"coverage_percent": 99.99660885734956}},
  "equipment": [{"equipment_id": "<configured ID>", "raw_categories_kwh": {},
    "completeness_gates": {"meter_numeric": "<actual result>", "coverage_at_least_99_999_percent": "<actual result>"},
    "failed_gates": ["<actual failed gates>"]}],
  "history_subtotal_reconciliation": {"heating": {"difference_kwh": "<calculated result>"},
                                       "dhw": {"difference_kwh": "<calculated result>"}}
}
```

Assumed, unknown and residual evidence can overlap under the existing reporting policy; do not add them together. Stored `partial` quality is evaluated differently by daily quality and by the canonical equipment gate, and both are reported without changing either rule.

The export also includes `persisted_checkpoints`: each current stored checkpoint has its UTC boundaries, meter and category totals, residual, coverage, quality, selected source provenance, checksum and collection/update times. The per-equipment section compares matched checkpoint coverage with the daily record. Matches use the **current** cycle setting, and checkpoint rows may have changed since daily aggregation; matching totals do not prove which version was used. Checkpoint payloads do not store exact uncovered intervals or original mode/power state histories. Those remain unavailable here and require separately retained Recorder evidence. The export does not query Recorder or reprocess data.

## Recorder checkpoint replay

In the same administrator section, select the local **Start** date and heat pump, enter a stored checkpoint's UTC start (for example `2026-11-13T17:00:00Z`), and select **Download checkpoint Recorder replay JSON**. The requested start must match exactly one stored six-local-hour checkpoint; DST can make its elapsed duration five or seven hours. Configured energy, power and state entities must match any stored checkpoint identities.

The export reads one existing checkpoint through the read-only SQLite snapshot, then uses Recorder history for at most five configured entities in that interval. A read-only Recorder preflight caps all state rows, including attribute-only updates, before history is materialized; the export rejects oversized queries or responses rather than truncating them. Unsupported legacy Recorder schemas are rejected. The read is bounded to 20,000 observations and 2 MB of JSON.

`replay.segments` lists allocation and skipped intervals with source timestamps, mode age, power and estimated electricity. Each segment distinguishes whether the checkpoint rules accept a mode from whether its mapped observation is fresh, carried beyond the configured historical freshness threshold, or unknown/unavailable. Freshness describes observation age and does not independently prove compressor operation. Raw integration and meter-scaled allocation are both shown. `current_rules` runs the existing checkpoint allocator; `strict_historical` runs the existing fresh-mode counter-increment allocator. The diagnostic does not write or reclassify history.

A numerical match cannot prove that the original checkpoint used identical observations or mappings. Recorder start-state timestamps may be boundary representations rather than original observation times, Recorder retention can be incomplete, and counter evidence at the end boundary may be absent. The export identifies these limits and reports when the replay does not reproduce the stored totals. Recorder data is read from the current retained history only; InfluxDB is not queried.
