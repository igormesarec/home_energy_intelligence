# HEI September–December 2026 data completion: updated evidence audit

Audit updated 2026-12-10 using four HEI exports supplied by the administrator. The three daily files contain **91 unique dates** (30 September, 31 October, 30 November); the 13-row monthly CSV contains all three months. File modification times are approximately 19:20–19:25 local. Figures describe these exports, not a direct read of the live database, source counters or the state at a later time.

Later read-only reconciliation of the 2026-12-11 database backup established that November's monthly report selected 720 hourly records while the daily report used persisted daily allocations. Monthly minus daily was +0.310770 kWh heating, −0.243550 kWh DHW and +0.003617 kWh AC heating. These are differences between independently stored aggregations; the backup does not prove which allocation is physically correct. Two hourly Ecodan records account for −0.131834 kWh signed over-allocation: November 23 18:00–19:00 UTC and November 30 17:00–18:00 UTC. No stored records were changed.

PR #50 corrected floating-point representation error in hourly coverage checks without changing the completeness threshold. After that correction, three hourly coverage deficits and 23 partial-quality Ecodan hours still prevent a complete November Primary COP; 12.866563 kWh assumed heating is a separate restriction. October provisional source-day presentation was added by PR #54; the 31-day comparison and its mapping and interval limitations are in [OCTOBER_2026_SITE_RECOVERY.md](OCTOBER_2026_SITE_RECOVERY.md). The independently reconstructed October CSV was not available for this review, so no reconstructed estimates were imported or inferred from monthly figures.

## Executive summary and completeness matrix

**NO-GO for declaring all data complete.** The daily and monthly site-meter values reconcile arithmetically for available days, but October has 26 daily site-meter gaps, September has no complete daily HVAC classifications, and November has four sub-threshold allocation days and differences between hourly-based monthly and persisted daily category subtotals. A CSV row or `complete=True` is not alone proof of verified underlying measurements. `quality=partial`, assumed values and recovered evidence remain distinct from verified operation.

| Month | Dates / site-meter values available H/P/I/E | Daily `complete=True` | Daily quality good / partial | Daily known heating / DHW values | Recovered evidence and remaining status |
|---|---|---:|---:|---:|---|
| September | 30 / 30 each | 0/30 | 0 / 30 | 30 / 0 | All daily HVAC classifications partial; monthly reference evidence overlaps existing source-days and is non-additive. Mode mapping and commissioning need confirmation. |
| October | 31 / 5 each | 4/31 | 0 / 31 | 5 / 5 | 26 site-meter days blank in the daily CSV; monthly export also has provisional source evidence. Oct 28 has incomplete allocation coverage. |
| November | 30 / 30 each | 26/30 | 1 / 29 | 30 / 30 | Nov 10–13 allocation coverage below 99.999%; final manual thermal snapshot present. `complete=True` on some rows coexists with `quality=partial` and is not a verified classification guarantee. |
| December onward | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | PR #47 is merged, but deployment time and first completed post-deployment-day evidence were not supplied. |

H/P/I/E = household, PV production, grid import and export. Categories are overlapping dimensions, not mutually exclusive day counts. Daily CSV rows do not include individual equipment meter totals, commissioning dates, mapping-effective periods or full interval provenance. `NOT VERIFIED` means evidence was not supplied, not that a value is zero or absent from HA.

## Reconciliation of daily and monthly exports

For each source below, the sum of nonblank daily values equals the monthly field to floating-point tolerance. **October is a five-day subtotal, not a full-month site-meter total.**

| Month | Daily value days | Household kWh | PV kWh | Import kWh | Export kWh | Monthly CSV quality |
|---|---:|---:|---:|---:|---:|---|
| 2026-09 | 30/30/30/30 | 885.799 | 1268.648 | 513.940 | 896.789 | partial |
| 2026-10 | 5/5/5/5 | 213.400 | 131.640 | 144.370 | 62.610 | partial |
| 2026-11 | 30/30/30/30 | 1563.906 | 293.248 | 1356.359 | 85.701 | partial |

In October, Oct 1–26 have blank site-meter values in the daily export. The monthly file separately reports non-overlapping provisional recovered PV **774.900 kWh**, import **579.897 kWh** and export **490.465 kWh** for 26 source-days, plus five overlapping reference source-days. These are separate evidence populations; do not add overlapping references to daily values, or assume the reported source-day coverage is a complete monthly balance. The recovered PV evidence reports about 43.0% of its expected elapsed time; recoverable coverage beyond documented intervals is unknown.

### Heating and DHW comparison

| Month | Sum of available daily `known_space_heating` | Monthly heating field | Sum of available daily `known_dhw` | Monthly DHW field | Interpretation |
|---|---:|---:|---:|---:|---|
| 2026-09 | 197.767433 | 197.767433 | Unavailable (0/30) | 0.000000 | Monthly heating equals known daily subtotal and includes assumed heat; monthly DHW 0 is not a verified zero. |
| 2026-10 | 94.060806 | 94.060806 | 17.134070 (5/31) | 17.134070 | Both agree with five known daily values; the other 26 days are not represented. |
| 2026-11 | 779.855694 | 780.166464 | 113.975813 (30/30) | 113.732263 | Monthly minus daily known: heating +0.310770 kWh; DHW -0.243550 kWh. Cause not proven by CSV alone. |

The November monthly Ecodan meter field is **871.78074 kWh**, with **745.313748 kWh** labelled confirmed heating, **12.866563 kWh** assumed heating and **113.732263 kWh** DHW. The daily CSV does not export the Ecodan meter per device and blanks category fields for some incomplete days, so its visible category columns cannot be summed to verify those monthly categories. The daily known total and monthly field differences above require a read-only comparison of the exact source records and the daily-versus-monthly aggregation pipeline; no cause should be assumed.

September's monthly `ecodan_dhw_electricity_kwh=0` and `confirmed_heating=0` are **not established measured zeros**: no daily DHW or confirmed Ecodan category is available, all 30 days are partial, and the same monthly export applies the full **186.1059 kWh** Ecodan meter as assumed heating. The reported **197.767433 kWh** whole-house heating subtotal includes that assumption and **11.661533 kWh** AC heating; it is not confirmed or verified space heating. The September daily `unknown_kwh` sum is 5.794021 kWh while the monthly remaining-unassigned field is 0; their populations and fallback semantics require source-level reconciliation, not subtraction or a fabricated repair.

## November final snapshot and COP eligibility

The new monthly CSV confirms a **final** snapshot with source `vendor_monthly_manual`. Its cutoff **2026-11-30 23:00 UTC** is December 1 00:00 in the configured local zone, and equals the exported energy end timestamp. It records **3,174 kWh heating thermal**, **377 kWh DHW thermal**, and their component sum **3,551 kWh**. Vendor electricity is 773 kWh heating and 129 kWh DHW; the separately reported vendor combined electricity is 903 kWh, one kWh above the category sum.

| COP evidence | Heating | DHW | Combined | Status |
|---|---:|---:|---:|---|
| Vendor component ratios | 4.106 | 2.922 | 3.937 | Available from the final controller snapshot; not measured interval COP |
| Provisional Shelly controller-proportion | 4.248 | 3.024 | 4.073 | Available, explicitly provisional |
| Primary | Unavailable | Unavailable | Unavailable | `primary_cop_quality=unavailable`, `cutoff_match=False` |

Matching displayed end timestamps are necessary but not sufficient. In `monthly.py`, `cutoff_match` additionally requires exact snapshot certainty, matching source/equipment and start, complete date coverage and **complete allocation coverage**. Daily allocation coverage on Nov 10–13 is **99.522404%, 99.986792%, 99.969535% and 99.996609%** respectively, so the complete-allocation requirement cannot be established from these daily exports. The CSV does not expose every gate input, so it cannot prove this is the only failed check. Separately, under PR #47, the exported **12.866563 kWh assumed heating** prevents an assumed-inclusive result from being promoted to Primary COP even if cutoff coverage were otherwise complete. The 99.999% completeness threshold is unchanged.

The Nov 13 persisted export records Ecodan **20.56139 kWh**, stored confirmed heating **16.79652484 kWh**, stored DHW **3.76486516 kWh**, and **11.719789 seconds** of missing power coverage. The strict replay reports a different evidence classification for the same meter; it is not a replacement for the stored result. November daily known totals also include small signed reconciliation discrepancies; the largest visible magnitude is **−0.050525 kWh on Nov 24**. Treat that as a reported discrepancy to investigate, not an automatic correction.

## September: meter and mapping reconciliation

The supplied independent Ecodan audit reports endpoint delta **186.10547 kWh** and accepted strict within-day increments **185.83626 kWh**. The monthly HEI meter field is **186.10590 kWh**; its overlapping recovered reference is **186.10183 kWh** and cannot be added to it. Differences require matching exact intervals and data versions.

| AC source | Exported endpoint delta kWh | Accepted within-day kWh in displayed CSV timestamps | Limitation |
|---|---:|---:|---|
| Aurora | 63.472184 | 63.447734 | Timestamp collisions Sept 1, 2 and 25; negative readings; Sept 18 gap |
| Kitchen | 20.337834 | 20.329831 | Timestamp collision Sept 5; Sept 18 gap |
| Living room | 25.387150 | 25.378419 | Negative reading; Sept 18 gap |
| Total | 109.197168 | 109.155984 | Different interval populations; not additive |

The Ecodan audit reports a 6h36m26s Sept 18 observation gap and no fresh selected-mode evidence on Sept 25. The current daily CSV reports a Sept 25 **12.07324 kWh** known heating subtotal and **2.740595 kWh** unknown, but it does not expose the equipment-level provenance necessary to compare that subtotal safely to the separate strict preview. Native timestamp evidence, mapping effective dates and the stored allocation/checkpoint payloads are required.

## October: four priority Ecodan days

These are persisted **provisional** recovery records from the supplied export, not verified canonical totals. Heating/DHW values below are raw stored categories; power-estimated categories are shown separately and are not silently promoted. All four records have zero stored reconciliation residual; zero residual does not prove complete classification. A dash means the category is absent from the source record, not a proven zero. The source mappings were unverified in this export.

| Local date | Meter kWh | Confirmed heat | Assumed heat | DHW | Unknown | Additional power-estimated heat / assumed / DHW / idle | Meter / classification coverage | Evidence and action |
|---|---:|---:|---:|---:|---:|---|---|---|
| 2026-10-22 | 12.232 | — | — | — | 7.798 | 1.215/1.036/2.137/0.046 | 100.000% / 33.333% | unknown_mode 1.627 kWh, unsupported_transition 6.171 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-26 | 35.448 | 9.299 | 18.677 | 2.769 | 4.552 | 0.073/0.038/0.014/0.001 | 99.931% / 79.169% | unknown_mode 4.055 kWh, unsupported_transition 0.497 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-27 | 28.171 | 3.620 | 9.227 | 3.644 | 11.647 | 0.017/0.001/0.016/— | 99.931% / 53.542% | unknown_mode 11.388 kWh, unsupported_transition 0.259 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-29 | 14.024 | 2.203 | 1.062 | 3.388 | 7.270 | 0.024/0.007/0.018/0.000 | 99.932% / 41.116% | unknown_mode 7.175 kWh, unsupported_transition 0.094 kWh; verify mapping and exact counter/mode intervals before any proposal |

The 22nd uses hourly Recorder statistics, with unsupported transitions dominating its unknown electricity; the 26th, 27th and 29th use Recorder states and each has an approximately one-minute missing end boundary. Across these four days, the supplied strict trace reports **89.87453 kWh meter** and **31.26605 kWh unknown**, of which **7.02061 kWh** is unsupported transitions. The 60-minute expiry is a diagnostic rule, not evidence that the physical state changed. The power-pattern classifier was NOT VALIDATED; it cannot establish a recoverable heating/DHW split. No category is resolved by this audit.

Across the 31 exported October Ecodan records, meter subtotals sum to **418.52110 kWh**: compare the earlier 320.864 kWh non-overlap subtotal only after adding its separate 97.657 kWh overlapping reference. Those populations are distinct and are **not** additions to authoritative electricity. Only one exported source-day reports full meter duration; all 31 report partial classification quality. October 25 has a 90,000-second local day. Source-day checksums, current mapping dates, overlaps and newer database versions remain NV.

The earlier 31-day Ecodan recovered-source export remains provisional and records unverified mapping in that export. Its source-day total is **418.52110 kWh**; the current monthly report splits this evidence into **320.86376 kWh non-overlap provisional** and **97.65734 kWh overlapping reference**. They are separate source-day populations, not additions to authoritative electricity. Current effective mapping and interval overlap must be verified before remediation.

## Daily reconciliation matrix

The following 91 rows are the daily CSV values, not the contents of the underlying individual source records. `—` means blank/unavailable in the export, not zero. Site-meter values are kWh. `heat` and `DHW` are **known subtotals**, which may be partial or assumed; they are not canonical totals. `complete` and `quality` reproduce the CSV independently. Allocation coverage is aggregate across configured equipment and does not prove each individual mode was fresh. Source-day recovery evidence is separate.

| Date | Household | PV | Import | Export | Known heat | Known DHW | Allocation % | Complete | Quality |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| 2026-09-01 | 34.450 | 48.080 | 21.460 | 35.090 | 5.822 | — | 54.528 | False | partial |
| 2026-09-02 | 26.547 | 55.976 | 13.120 | 42.549 | 2.831 | — | 75.000 | False | partial |
| 2026-09-03 | 30.293 | 56.304 | 17.110 | 43.121 | 3.091 | — | 75.000 | False | partial |
| 2026-09-04 | 30.214 | 57.844 | 13.850 | 41.480 | 3.484 | — | 75.000 | False | partial |
| 2026-09-05 | 29.406 | 43.156 | 14.379 | 28.129 | 3.764 | — | 74.984 | False | partial |
| 2026-09-06 | 35.917 | 57.568 | 16.500 | 38.151 | 5.164 | — | 75.000 | False | partial |
| 2026-09-07 | 34.855 | 56.624 | 20.430 | 42.199 | 8.512 | — | 75.000 | False | partial |
| 2026-09-08 | 34.101 | 56.440 | 18.141 | 40.480 | 3.662 | — | 75.000 | False | partial |
| 2026-09-09 | 30.656 | 41.836 | 17.010 | 28.190 | 3.116 | — | 75.000 | False | partial |
| 2026-09-10 | 25.222 | 9.972 | 20.400 | 5.150 | 4.541 | — | 75.000 | False | partial |
| 2026-09-11 | 24.940 | 18.100 | 17.760 | 10.920 | 5.829 | — | 75.000 | False | partial |
| 2026-09-12 | 28.657 | 55.768 | 15.120 | 42.231 | 6.756 | — | 75.000 | False | partial |
| 2026-09-13 | 29.199 | 45.380 | 12.529 | 28.710 | 6.068 | — | 75.000 | False | partial |
| 2026-09-14 | 26.749 | 32.288 | 17.301 | 22.840 | 5.796 | — | 75.000 | False | partial |
| 2026-09-15 | 25.519 | 55.380 | 14.649 | 44.510 | 3.550 | — | 75.000 | False | partial |
| 2026-09-16 | 23.265 | 55.224 | 12.500 | 44.459 | 4.217 | — | 75.000 | False | partial |
| 2026-09-17 | 24.896 | 12.576 | 17.861 | 5.541 | 3.910 | — | 74.858 | False | partial |
| 2026-09-18 | 21.932 | 9.772 | 18.420 | 6.260 | 5.044 | — | 55.831 | False | partial |
| 2026-09-19 | 30.284 | 31.724 | 18.439 | 19.879 | 6.705 | — | 75.000 | False | partial |
| 2026-09-20 | 29.191 | 50.652 | 15.080 | 36.541 | 5.033 | — | 75.000 | False | partial |
| 2026-09-21 | 22.943 | 30.392 | 12.891 | 20.340 | 4.778 | — | 75.000 | False | partial |
| 2026-09-22 | 25.678 | 28.868 | 16.519 | 19.709 | 7.059 | — | 75.000 | False | partial |
| 2026-09-23 | 36.568 | 51.828 | 22.431 | 37.691 | 14.768 | — | 75.000 | False | partial |
| 2026-09-24 | 33.583 | 15.752 | 25.470 | 7.639 | 14.398 | — | 75.000 | False | partial |
| 2026-09-25 | 34.898 | 52.128 | 21.250 | 38.480 | 12.073 | — | 75.000 | False | partial |
| 2026-09-26 | 32.809 | 50.540 | 16.070 | 33.801 | 9.922 | — | 74.990 | False | partial |
| 2026-09-27 | 36.133 | 49.732 | 18.770 | 32.369 | 9.646 | — | 75.000 | False | partial |
| 2026-09-28 | 25.644 | 46.996 | 14.879 | 36.231 | 8.773 | — | 75.000 | False | partial |
| 2026-09-29 | 28.102 | 47.692 | 15.550 | 35.140 | 9.165 | — | 75.000 | False | partial |
| 2026-09-30 | 33.148 | 44.056 | 18.051 | 28.959 | 10.288 | — | 74.953 | False | partial |
| 2026-10-01 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-02 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-03 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-04 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-05 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-06 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-07 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-08 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-09 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-10 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-11 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-12 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-13 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-14 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-15 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-16 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-17 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-18 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-19 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-20 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-21 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-22 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-23 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-24 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-25 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-26 | — | — | — | — | — | — | 0.000 | False | partial |
| 2026-10-27 | 50.512 | 34.804 | 33.849 | 18.141 | 27.251 | 3.694 | 100.000 | True | partial |
| 2026-10-28 | 45.023 | 28.472 | 28.871 | 12.320 | 20.334 | 3.440 | 99.940 | False | partial |
| 2026-10-29 | 37.954 | 20.724 | 26.580 | 9.350 | 12.967 | 3.420 | 100.000 | True | partial |
| 2026-10-30 | 35.748 | 17.408 | 26.410 | 8.070 | 14.876 | 2.543 | 100.000 | True | partial |
| 2026-10-31 | 44.163 | 30.232 | 28.660 | 14.729 | 18.634 | 4.038 | 100.000 | True | partial |
| 2026-11-01 | 36.162 | 11.004 | 28.869 | 3.711 | 20.503 | 1.339 | 100.000 | True | partial |
| 2026-11-02 | 48.476 | 7.976 | 40.820 | 0.320 | 19.932 | 3.903 | 100.000 | True | partial |
| 2026-11-03 | 42.030 | 6.028 | 36.111 | 0.109 | 20.603 | 3.252 | 100.000 | True | partial |
| 2026-11-04 | 46.938 | 5.648 | 41.300 | 0.010 | 21.004 | 3.297 | 100.000 | True | partial |
| 2026-11-05 | 42.734 | 7.736 | 35.809 | 0.811 | 20.836 | 3.821 | 100.000 | True | partial |
| 2026-11-06 | 44.823 | 4.952 | 39.880 | 0.009 | 20.012 | 2.591 | 100.000 | True | partial |
| 2026-11-07 | 50.535 | 15.024 | 39.091 | 3.580 | 23.405 | 3.318 | 100.000 | True | partial |
| 2026-11-08 | 57.406 | 19.416 | 43.340 | 5.350 | 21.035 | 6.564 | 100.000 | True | partial |
| 2026-11-09 | 42.234 | 26.244 | 30.170 | 14.180 | 24.137 | 2.467 | 100.000 | True | partial |
| 2026-11-10 | 43.079 | 8.860 | 35.920 | 1.701 | 20.212 | 2.060 | 99.522 | False | partial |
| 2026-11-11 | 37.871 | 3.532 | 34.349 | 0.010 | 17.075 | 2.490 | 99.987 | False | partial |
| 2026-11-12 | 36.167 | 5.476 | 31.191 | 0.500 | 14.618 | 2.419 | 99.970 | False | partial |
| 2026-11-13 | 40.177 | 3.488 | 36.769 | 0.080 | 16.797 | 3.765 | 99.997 | False | partial |
| 2026-11-14 | 44.900 | 28.768 | 30.761 | 14.629 | 28.637 | 2.077 | 100.000 | True | good |
| 2026-11-15 | 69.160 | 9.540 | 59.760 | 0.140 | 29.412 | 5.277 | 100.000 | True | partial |
| 2026-11-16 | 49.338 | 9.508 | 42.110 | 2.280 | 24.604 | 3.849 | 100.000 | True | partial |
| 2026-11-17 | 43.528 | 7.720 | 37.239 | 1.431 | 16.401 | 4.093 | 100.000 | True | partial |
| 2026-11-18 | 36.595 | 16.864 | 26.300 | 6.569 | 13.717 | 2.437 | 100.000 | True | partial |
| 2026-11-19 | 41.977 | 2.336 | 39.641 | 0.000 | 17.125 | 3.548 | 100.000 | True | partial |
| 2026-11-20 | 42.357 | 11.088 | 33.769 | 2.500 | 18.537 | 3.871 | 100.000 | True | partial |
| 2026-11-21 | 52.606 | 19.876 | 40.071 | 7.341 | 20.727 | 5.217 | 100.000 | True | partial |
| 2026-11-22 | 59.789 | 4.680 | 55.129 | 0.020 | 26.096 | 4.384 | 100.000 | True | partial |
| 2026-11-23 | 57.873 | 21.492 | 44.561 | 8.180 | 30.365 | 4.874 | 100.000 | True | partial |
| 2026-11-24 | 63.019 | 24.060 | 48.199 | 9.240 | 36.160 | 4.915 | 100.000 | True | partial |
| 2026-11-25 | 63.697 | 11.516 | 55.181 | 3.000 | 36.257 | 4.936 | 100.000 | True | partial |
| 2026-11-26 | 69.758 | 0.008 | 69.750 | 0.000 | 40.739 | 3.051 | 100.000 | True | partial |
| 2026-11-27 | 69.970 | 0.000 | 69.970 | 0.000 | 42.979 | 5.291 | 100.000 | True | partial |
| 2026-11-28 | 76.620 | 0.000 | 76.620 | 0.000 | 44.479 | 4.721 | 100.000 | True | partial |
| 2026-11-29 | 79.969 | 0.000 | 79.969 | 0.000 | 39.999 | 8.420 | 100.000 | True | partial |
| 2026-11-30 | 74.118 | 0.408 | 73.710 | 0.000 | 53.453 | 1.732 | 100.000 | True | partial |


## Missing evidence and prioritized plan

1. **Read-only export of exact source records and configuration:** per-day and per-hour Ecodan and all three AC meter totals, categories, mode/power coverage, raw residuals, meter source and checkpoint/recovery checksums; selected equipment IDs, commissioning dates and effective-dated entity mappings. Include source identity and UTC start/end. The daily CSV alone cannot establish those facts. Capture all seven site/equipment sources, including overlaps and source versions.
2. **Resolve November report discrepancy without changing data:** compare `combine_daily_records()` and monthly report inputs with the 91 exported rows, especially missing canonical values, known partial components, assumed heating, filtering, provenance and cutoffs. Explain the +0.310770 kWh heating and −0.243550 kWh DHW differences, and inspect Nov 24 reconciliation and Nov 10–13 coverage. Preserve the final vendor snapshot and all existing data.
3. **Resolve October 22/26/27/29 and September gaps:** replay bounded original Recorder/Influx observations with actual source identities, validate original timestamps, power gaps, modes and reset handling; distinguish strict unassigned from assumed and avoid double counting overlap references. No power-pattern classification is validated.
4. **Only after evidence review, propose remediation:** for any proposed historical write provide before/after source-day values, quality and provenance, exact non-overlap proof, backup, rollback and explicit administrator approval. Unsupported intervals remain unknown.
5. **December:** verify actual deployment version/time and inspect the first fully completed days for confirmed versus assumed heat, preserved DHW, residual, canonical and Primary COP gates. No post-deployment live acceptance has been supplied.
6. **Chart follow-up after this report is reviewed:** add solid validated points and hollow partial/assumed points with a validated-only regression. Do not mix recovered source-specific values into a whole-house total without source identity, completeness and non-overlap evidence.

Evidence files: `home-energy-intelligence (5).csv` (September), `(4).csv` (October), `(3).csv` (November), `home-energy-intelligence-monthly-2026-11 (8).csv`, the Ecodan October persisted-evidence and increment-trace exports, the November 13 daily/checkpoint exports, `hei_september_ecodan_meter_mode_acceptance.md`, and `hei_PR16_real_AC_DHW_acceptance_2026-11-02.zip`. The CSV exports do not include the full Home Assistant database or full selected configuration. All absent information is **NOT VERIFIED**.

No recovery, history rewrite, database migration, COP weakening or production change was performed for this report.
