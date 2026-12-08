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
