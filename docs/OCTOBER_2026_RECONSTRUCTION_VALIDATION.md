# October 2026 reconstruction file validation

An administrator can select the CSV under Settings → Historical site reconstruction and explicitly save or remove the estimate. The validated, non-additive estimate chart and table appear in History and House Thermal Profile for the selected period, with a separate CSV export. The saved version includes the original file SHA-256, import time and quality limitations; it reloads after restart. Removal deletes only this estimate. Existing recovery evidence, verified totals and COP inputs are unchanged.

Read-only validation of `october_2026_daily_electricity_reconstruction.csv`; SHA-256 `19174e91079f2128e1d48eb3975b3a0f604c73e4b06b07abefe3843522872e4f`. The file contains 31 unique dates, October 1–31, 2026. All 93 first/last timestamp pairs, local UTC offsets, date bounds, stated minute gaps, reading counts, candidate choices, available counter differences and household arithmetic passed the checks described below. This validates internal consistency only, not the underlying raw readings.

The `_kwh` column names assert units. The file has no source entity IDs, device/measurement identifiers or independent provenance metadata. Therefore its PV/import/export source identity and mapping to the configured SolarEdge entities cannot be verified from this file. The file asserts `exact_midnight` for 22 import days and includes paired counter values, but does not contain independent timestamps for those counter endpoints. All 31 PV and export records report partial boundaries; all 31 household balances report that the three sources are not all aligned to exact midnights. Household amounts are indicative estimates, not measured household totals.

October 25 uses the 25-hour Ljubljana day: 2026-10-24 22:00 UTC through 2026-10-25 23:00 UTC. Source timestamps and stated boundary gaps are consistent with that transition.

| Local date | PV candidate kWh | Import candidate kWh | Export candidate kWh | Indicative household kWh | Boundary status PV / import / export |
|---|---:|---:|---:|---:|---|
| 2026-10-01 | 47.2520 | 20.3305 | 37.9300 | 29.6525 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-02 | 42.9720 | 16.9340 | 32.2710 | 27.6350 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-03 | 46.1680 | 19.6160 | 35.4300 | 30.3540 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-04 | 46.0680 | 15.3545 | 30.1700 | 31.2525 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-05 | 34.7760 | 25.3345 | 22.7400 | 37.3705 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-06 | 44.6160 | 18.8300 | 34.2600 | 29.1860 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-07 | 42.8200 | 21.0710 | 31.0190 | 32.8720 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-08 | 20.6680 | 16.1345 | 13.2010 | 23.6015 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-09 | 9.6360 | 19.4810 | 2.6290 | 26.4880 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-10 | 12.4440 | 17.9955 | 4.8500 | 25.5895 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-11 | 21.6200 | 24.5305 | 7.5800 | 38.5705 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-12 | 14.3760 | 24.8345 | 5.1000 | 34.1105 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-13 | 40.2400 | 22.2790 | 26.8000 | 35.7190 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-14 | 34.9400 | 21.5645 | 24.0610 | 32.4435 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-15 | 34.3240 | 22.5750 | 22.4690 | 34.4300 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-16 | 31.5960 | 21.9350 | 18.5700 | 34.9610 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-17 | 35.2720 | 20.1000 | 23.6410 | 31.7310 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-18 | 31.8560 | 26.3600 | 17.6790 | 40.5370 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-19 | 29.3480 | 18.8805 | 18.1600 | 30.0685 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-20 | 30.3960 | 18.4950 | 20.8700 | 28.0210 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |
| 2026-10-21 | 9.8000 | 24.1355 | 3.7910 | 30.1445 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-22 | 15.9640 | 23.6950 | 4.6190 | 35.0400 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-23 | 27.0320 | 22.8000 | 14.8010 | 35.0310 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-24 | 18.6280 | 22.4250 | 8.3490 | 32.7040 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-25 | 23.7320 | 32.5905 | 13.7210 | 42.6015 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-26 | 33.6200 | 45.4390 | 18.1890 | 60.8700 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-27 | 34.8040 | 33.8855 | 18.1410 | 50.5485 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-28 | 28.4720 | 28.8300 | 12.3200 | 44.9820 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-29 | 20.7240 | 26.5945 | 9.3500 | 37.9685 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-30 | 17.4080 | 26.4200 | 8.0700 | 35.7580 | observed_day_partial_boundaries / exact_midnight / observed_day_partial_boundaries |
| 2026-10-31 | 30.2320 | 27.7860 | 14.7290 | 43.2890 | observed_day_partial_boundaries / observed_day_partial_boundaries / observed_day_partial_boundaries |

## Existing authoritative days and overlap

October 27–31 already have authoritative daily site values. Their CSV reconstruction candidates are non-additive historical references; they must never overwrite or be added to those values. October 1–26 also overlap separate PR #54 provisional source-day evidence and must be displayed as alternative estimates, never added to it. On October 31 the reconstructed import candidate is 27.7860 kWh while the authoritative reference is 28.6600 kWh; indicative household is 43.2890 versus 44.1630 kWh. This difference is evidence of different coverage, not a basis to overwrite the authoritative record.

The `_vs_hei_kwh` fields compare first-to-last observations to the HEI reference; they do not necessarily compare the candidate value when a midnight-derived candidate is used.

**Outstanding:** validate exact source identities and source/timezone metadata against the original Chronograf export or an administrator-confirmed mapping. A durable import would require a separately approved write; no data was written or imported by this audit.
