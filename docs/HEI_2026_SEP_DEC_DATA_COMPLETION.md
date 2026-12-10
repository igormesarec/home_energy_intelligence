# HEI September–December 2026 data completion: evidence audit

Audit date: 2026-12-10. Scope: read-only analysis of supplied Home Assistant diagnostic exports, independent Chronograf evidence and monthly CSV snapshots. **The live HEI database was not available. This is not a full acceptance or a recovery operation.** PR #47 is present in main; post-deployment December behavior has not been verified.

## Executive summary and decision

**NO-GO for declaring September–November complete.** The supplied evidence supports specific measured/provisional values, but does not establish a complete, current per-day inventory for every source. A source not present in the exports is **NOT VERIFIED (NV)**, not necessarily absent or zero. The first deliverable is this report; no data-recovery write, backfill, recalculation or broad implementation was performed.

| Month | Verified complete days across all sources | Measured partial | Recovered provisional | Missing/conflicting days | Recoverable coverage |
|---|---|---|---|---|---|
| September | NV; no complete daily inventory | At least four independently analysed Ecodan source-days in the September audit; this is not an exhaustive count | Monthly export has non-additive Ecodan and AC references; per-day inventory NV | Sept 18 gap; displayed timestamp collisions on Sept 1, 2, 5 and 25 require native-source verification; other days NV | NV; obtain exact accepted source intervals and mapping/commissioning evidence |
| October | NV; no complete daily inventory | Supplied Ecodan recovery export records 31 partial-quality source-days | 31 Ecodan source-day records in one export; all provisional, not 31 verified daily totals | Full inventory NV; selected days and end-boundary gaps below | NV without interval-level overlap and mapping evidence |
| November | NV; no complete daily inventory | Nov 13 persisted daily allocation is partial for Ecodan classification | November recovery inventory NV | Nov 13 mode/power limitations; other dates NV | NV without current source-day and exact interval evidence |
| December onward | NV | NV | NV | Deployment time and post-deployment completed records unavailable | Validate actual completed days after deployment |

Counts above describe different evidence populations and can overlap. They are **not** additive and are not counts of days missing from the live database. Every result remains subject to source identity, temporal alignment and commissioning validity.

## Evidence and provenance

- `hei_september_ecodan_meter_mode_acceptance.md`: independently analysed cumulative meter and selected-mode export. Explicitly states that its September calculations were not live PR #16 coordinator execution.
- `hei_PR16_real_AC_DHW_acceptance_2026-11-02.zip`: original three AC cumulative-meter/selected-mode exports, October 9 operation evidence and independent audit. CSV timestamps may be rounded to milliseconds; apparent collisions must not be presented as native nanosecond conflicts.
- `hei-ecodan-evidence-2026-10-01-2026-10-31.json`: 31 persisted recovered Ecodan source-day payloads from one diagnostic export. Each has `verification_status=provisional`, `quality=partial`, and unverified historical mapping in that export. Values can overlap authoritative source-days.
- `hei-ecodan-increment-trace.json`: independent bounded historical preview for Oct 22, 26, 27 and 29; it is not the final authoritative daily ledger. `hei-ecodan-increment-trace (2).json` contains the separate Nov 13 strict reconstruction.
- `hei-daily-allocation-2026-11-13 (2).json` and four successful `hei-checkpoint-replay-2026-11-13` files: persisted daily data and reconstructed checkpoint evidence. The earlier failed replay file is not evidence of zero consumption.
- `whole-house-monthly-energy.csv` and `(1).csv`: snapshots dated Nov 8; November is partial and its monthly thermal snapshot is marked missing **in those files only**. They cannot establish final November status.
- `HEI_phase2_Codex_implementation_prompt.md`: historical audit reference describes Oct Ecodan 320.864 kWh non-overlap provisional plus 97.657 kWh overlapping reference, not a 320.864 kWh full-month total. Mapping changes since the exports are NV.
- A live-mode diagnostic links the configured mode entity to config-entry domain `melcloud_home`; that registry domain does not by itself prove device heartbeat or identify a built-in versus overridden integration.

No supplied evidence proves the currently saved commissioning dates or effective-dated source mappings. Never infer a commissioning date from a first reading. Validate them against the actual HA configuration before considering any source-day eligible.

## September: meter and mapping reconciliation

The independent Ecodan export's endpoint difference is **186.10547 kWh**, versus **185.83626 kWh** in strict accepted within-day increments. The 0.26921 kWh difference is not a measured category to distribute; it reflects excluded cross-boundary/gap increments under that audit's rules. Selected climate `heat` is not actual compressor or DHW evidence. The Sept 18 meter history has a 6h36m26s gap; Sept 25 had no selected-mode observations in the supplied analysis.

| Independent AC source | Endpoint difference kWh | Accepted within-day kWh in CSV timestamp view | Caveat |
|---|---:|---:|---|
| Aurora | 63.472184 | 63.447734 | Timestamp collisions Sept 1, 2, 25; negative readings; Sept 18 gap |
| Kitchen | 20.337834 | 20.329831 | Timestamp collision Sept 5; Sept 18 gap |
| Living room | 25.387150 | 25.378419 | Negative reading; Sept 18 gap |
| Combined | 109.197168 | 109.155984 | Endpoint and strict sums cover different intervals; not additive |

The Nov 8 monthly CSV lists September Ecodan overlapping reference **186.10183 kWh** and AC overlapping reference **109.184263 kWh**. These differ from the independent endpoint spans and are not replacement totals; compare exact source, boundaries, versions and exclusions before drawing conclusions. A source-day blocked by authoritative electricity is non-additive unless exact non-overlap is independently established.

## October: four priority Ecodan days

These are persisted **provisional** recovery records from the supplied export, not verified canonical totals. Heating/DHW values below are raw stored categories; power-estimated categories are shown separately and are not silently promoted. All four records have zero stored reconciliation residual; zero residual does not prove complete classification. The source mappings were unverified in this export.

| Local date | Meter kWh | Confirmed heat | Assumed heat | DHW | Unknown | Additional power-estimated heat / assumed / DHW / idle | Meter / classification coverage | Evidence and action |
|---|---:|---:|---:|---:|---:|---|---|---|
| 2026-10-22 | 12.232 | 0.000 | 0.000 | 0.000 | 7.798 | 1.215/1.036/2.137/0.046 | 100.000% / 33.333% | unknown_mode 1.627 kWh, unsupported_transition 6.171 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-26 | 35.448 | 9.299 | 18.677 | 2.769 | 4.552 | 0.073/0.038/0.014/0.001 | 99.931% / 79.169% | unknown_mode 4.055 kWh, unsupported_transition 0.497 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-27 | 28.171 | 3.620 | 9.227 | 3.644 | 11.647 | 0.017/0.001/0.016/0.000 | 99.931% / 53.542% | unknown_mode 11.388 kWh, unsupported_transition 0.259 kWh; verify mapping and exact counter/mode intervals before any proposal |
| 2026-10-29 | 14.024 | 2.203 | 1.062 | 3.388 | 7.270 | 0.024/0.007/0.018/0.000 | 99.932% / 41.116% | unknown_mode 7.175 kWh, unsupported_transition 0.094 kWh; verify mapping and exact counter/mode intervals before any proposal |

The 22nd uses hourly Recorder statistics, with unsupported transitions dominating its unknown electricity; the 26th, 27th and 29th use Recorder states and each has an approximately one-minute missing end boundary. Across these four days, the supplied strict trace reports **89.87453 kWh meter** and **31.26605 kWh unknown**, of which **7.02061 kWh** is unsupported transitions. The 60-minute expiry is a diagnostic rule, not evidence that the physical state changed. The power-pattern classifier was NOT VALIDATED; it cannot establish a recoverable heating/DHW split. No category is resolved by this audit.

Across the 31 exported October Ecodan records, meter subtotals sum to **418.52110 kWh**: compare the earlier 320.864 kWh non-overlap subtotal only after adding its separate 97.657 kWh overlapping reference. Those populations are distinct and are **not** additions to authoritative electricity. Only one exported source-day reports full meter duration; all 31 report partial classification quality. October 25 has a 90,000-second local day. Source-day checksums, current mapping dates, overlaps and newer database versions remain NV.

## November: snapshot and independent replay

The Nov 8 CSV shows `snapshot_status=missing` and blank electricity values for November; it predates the end of the month. That is not proof that final November data or snapshots are missing now. The earlier displayed values described by the user likewise cannot be reconciled to all current daily rows without a fresh export.

The persisted Nov 13 export records household **40.177 kWh**, Ecodan **20.56139 kWh**, stored confirmed heating **16.79652484 kWh**, and stored DHW **3.76486516 kWh**. Its four Ecodan checkpoints cover 86,388.280211 of 86,400 seconds. Two unavailable-power intervals account for 11.719789 seconds; the 99.999% canonical gate fails. Three AC meter values are 0.120447, 0.078304 and 0.066412 kWh; Aurora has a 0.000211 kWh stored residual. These are stored evidence, not newly recalculated classifications.

The independent strict replay of that day retains the same Ecodan meter but reports confirmed heating **4.38519**, assumed heating **3.05909**, DHW **3.74803** and unknown **9.36908 kWh**, with 48.542% strict classification coverage. It uses different rules/evidence and must not overwrite the persisted split. Recorder boundary-state reconstruction and state-change semantics limit freshness claims. Final Nov Vendor, Provisional Shelly and Primary COP are **NOT VERIFIED**; no matched full-month current snapshot and evidence bundle was supplied. The old CSV's empty COP fields are not proof that no later snapshot exists.

## Daily source availability matrix

`NV` = NOT VERIFIED from supplied material, not measured zero or a proven missing database row. `RP` = recovered provisional source-day, **not** a verified or additive daily total. `MP` = independently observed partial evidence. `ME` = meter reported available by the Nov 13 export; source and full independent validation remain outstanding. AC ordering is Aurora / Kitchen / Living room. October Ecodan coverage is meter/classification percent over the actual local-day duration; exact power coverage is NV. Category values are in kWh. A dash means not established, not zero.

| Local date | Household / PV / import / export | Ecodan meter status and kWh | Ecodan heat confirmed / assumed / DHW / unknown | Meter / classification coverage | AC A / K / L | Thermal output / COP |
|---|---|---|---|---|---|---|
| 2026-09-01 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-02 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-03 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-04 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-05 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-06 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-07 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-08 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-09 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-10 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-11 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-12 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-13 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-14 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-15 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-16 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-17 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-18 | NV / NV / NV / NV | MP 5.04134† | – / 2.82081† / – / 2.22053† | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-19 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-20 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-21 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-22 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-23 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-24 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-25 | NV / NV / NV / NV | MP 12.04398† | – / 0.00000† / – / 12.04398† | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-26 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-27 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-28 | NV / NV / NV / NV | MP 6.78593† | – / 3.67844† / – / 3.10749† | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-29 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-09-30 | NV / NV / NV / NV | MP 8.51290† | – / 2.67651† / – / 5.83639† | NV / NV | NV / NV / NV | NV / NV |
| 2026-10-01 | NV / NV / NV / NV | RP 9.413 | – / 4.139 / – / 5.274 | 99.93% / 35.21% | NV / NV / NV | NV / NV |
| 2026-10-02 | NV / NV / NV / NV | RP 7.284 | – / 7.018 / – / 0.266 | 93.90% / 63.68% | NV / NV / NV | NV / NV |
| 2026-10-03 | NV / NV / NV / NV | RP 12.462 | – / 4.695 / – / 7.767 | 99.93% / 52.85% | NV / NV / NV | NV / NV |
| 2026-10-04 | NV / NV / NV / NV | RP 6.877 | – / 3.588 / – / 3.289 | 99.93% / 39.80% | NV / NV / NV | NV / NV |
| 2026-10-05 | NV / NV / NV / NV | RP 12.775 | – / 6.714 / – / 6.061 | 99.93% / 44.39% | NV / NV / NV | NV / NV |
| 2026-10-06 | NV / NV / NV / NV | RP 9.241 | – / 2.580 / – / 6.661 | 99.93% / 27.85% | NV / NV / NV | NV / NV |
| 2026-10-07 | NV / NV / NV / NV | RP 9.496 | – / 4.037 / – / 5.458 | 99.93% / 30.83% | NV / NV / NV | NV / NV |
| 2026-10-08 | NV / NV / NV / NV | RP 5.742 | – / 0.901 / 0.996 / 3.784 | 99.93% / 33.75% | NV / NV / NV | NV / NV |
| 2026-10-09 | NV / NV / NV / NV | RP 7.047 | – / 2.662 / 2.962 / 1.324 | 99.93% / 56.52% | NV / NV / NV | NV / NV |
| 2026-10-10 | NV / NV / NV / NV | RP 9.450 | – / 4.364 / 3.324 / 1.618 | 99.93% / 64.44% | NV / NV / NV | NV / NV |
| 2026-10-11 | NV / NV / NV / NV | RP 8.330 | – / 1.086 / 5.651 / 1.430 | 99.93% / 54.17% | NV / NV / NV | NV / NV |
| 2026-10-12 | NV / NV / NV / NV | RP 12.025 | – / 4.097 / 4.088 / 3.720 | 99.93% / 57.29% | NV / NV / NV | NV / NV |
| 2026-10-13 | NV / NV / NV / NV | RP 13.798 | – / 5.647 / 5.206 / 2.836 | 99.93% / 64.24% | NV / NV / NV | NV / NV |
| 2026-10-14 | NV / NV / NV / NV | RP 11.578 | – / 5.464 / 2.904 / 3.116 | 99.93% / 58.06% | NV / NV / NV | NV / NV |
| 2026-10-15 | NV / NV / NV / NV | RP 14.478 | – / 3.521 / 3.953 / 6.916 | 99.80% / 42.30% | NV / NV / NV | NV / NV |
| 2026-10-16 | NV / NV / NV / NV | RP 12.365 | – / 4.399 / 4.311 / 3.543 | 99.93% / 56.60% | NV / NV / NV | NV / NV |
| 2026-10-17 | NV / NV / NV / NV | RP 12.212 | – / 3.408 / 4.053 / 4.651 | 99.93% / 43.47% | NV / NV / NV | NV / NV |
| 2026-10-18 | NV / NV / NV / NV | RP 15.335 | 1.413 / 6.877 / 3.842 / 3.031 | 99.93% / 78.90% | NV / NV / NV | NV / NV |
| 2026-10-19 | NV / NV / NV / NV | RP 12.521 | 3.719 / 0.824 / 4.008 / 3.885 | 99.93% / 55.21% | NV / NV / NV | NV / NV |
| 2026-10-20 | NV / NV / NV / NV | RP 9.331 | 2.305 / 1.135 / 2.824 / 2.951 | 99.93% / 51.99% | NV / NV / NV | NV / NV |
| 2026-10-21 | NV / NV / NV / NV | RP 10.092 | 2.646 / 0.513 / 3.169 / 3.625 | 99.93% / 48.13% | NV / NV / NV | NV / NV |
| 2026-10-22 | NV / NV / NV / NV | RP 12.232 | – / – / – / 7.798 | 100.00% / 33.33% | NV / NV / NV | NV / NV |
| 2026-10-23 | NV / NV / NV / NV | RP 15.877 | 3.404 / 1.904 / 4.504 / 5.995 | 99.93% / 42.85% | NV / NV / NV | NV / NV |
| 2026-10-24 | NV / NV / NV / NV | RP 15.263 | 2.970 / 5.524 / 3.279 / 3.416 | 99.93% / 72.43% | NV / NV / NV | NV / NV |
| 2026-10-25 | NV / NV / NV / NV | RP 20.193 | 3.480 / 5.836 / 4.371 / 6.464 | 99.93% / 58.20% | NV / NV / NV | NV / NV |
| 2026-10-26 | NV / NV / NV / NV | RP 35.448 | 9.299 / 18.677 / 2.769 / 4.552 | 99.93% / 79.17% | NV / NV / NV | NV / NV |
| 2026-10-27 | NV / NV / NV / NV | RP 28.171 | 3.620 / 9.227 / 3.644 / 11.647 | 99.93% / 53.54% | NV / NV / NV | NV / NV |
| 2026-10-28 | NV / NV / NV / NV | RP 21.026 | 3.383 / 10.215 / 3.426 / 3.920 | 99.67% / 69.74% | NV / NV / NV | NV / NV |
| 2026-10-29 | NV / NV / NV / NV | RP 14.024 | 2.203 / 1.062 / 3.388 / 7.270 | 99.93% / 41.12% | NV / NV / NV | NV / NV |
| 2026-10-30 | NV / NV / NV / NV | RP 14.794 | 4.018 / 2.580 / 2.521 / 5.577 | 99.93% / 51.95% | NV / NV / NV | NV / NV |
| 2026-10-31 | NV / NV / NV / NV | RP 19.642 | 3.824 / 4.619 / 3.996 / 7.136 | 99.93% / 57.78% | NV / NV / NV | NV / NV |
| 2026-11-01 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-02 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-03 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-04 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-05 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-06 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-07 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-08 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-09 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-10 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-11 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-12 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-13 | ME / ME / ME / ME | MP 20.56139 | 16.79652 / – / 3.76487 / 0* | NV / 99.986435% | MP 0.078304 / MP 0.120447 / MP 0.066412 | NV / NV |
| 2026-11-14 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-15 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-16 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-17 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-18 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-19 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-20 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-21 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-22 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-23 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-24 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-25 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-26 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-27 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-28 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-29 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |
| 2026-11-30 | NV / NV / NV / NV | NV | – / – / – / – | NV / NV | NV / NV / NV | NV / NV |


* Nov 13 unknown = zero in the **persisted** allocation; the separate strict replay has 9.36908 kWh unknown. The two versions are not additive. † September values are independent strict within-day analysis, selected-mode assumed candidates, not current persisted records or verified actual operation. Power-estimate categories, idle and residual are preserved in the source export; absence from the compact matrix does not imply zero.

## COP and thermal evidence

The Nov 8 CSV includes September controller heating **309 kWh thermal**, DHW **424 kWh thermal**, Vendor DHW COP **3.504**, and provisional Shelly DHW COP **3.634**. October lists controller heating **1,488 kWh thermal**, DHW **411 kWh thermal**, and Vendor DHW COP **2.936**. These are controller/monthly snapshot evidence, not matched daily thermal measurements. The CSV does not establish current Primary COP, full source-period matching or a complete daily thermal history. Do not infer AC thermal output or AC COP.

## Recovery plan, safeguards and acceptance

1. **Read-only inventory first:** export current daily/hourly electricity and quality, all recovery evidence versions and exclusions, source identities/effective dates, commissioning dates and monthly thermal snapshots for each requested month. Include exact UTC interval coverage and 23/25-hour local-day boundaries. Record export timestamps and checksums; redact credentials and unrelated configuration. Capture December's first completed post-PR #47 days and deployment version/time.
2. **Reconcile per source-day:** compare authoritative vs recovered source identity, meter boundaries, reset/rejected increments and actual interval overlap. Identify matching and conflicting evidence; keep unknown durations unknown. For Sept 18 inspect native timestamps and gaps. For Oct 22/26/27/29 inspect original mode observations, power support and missing counter boundaries. Do not replace missing mode with a presumed actual state.
3. **Propose writes only where evidence permits:** present per-day before/after values and quality/provenance, explain precisely which intervals are non-overlapping, test idempotence and meter reconciliation, and obtain an administrator-approved backup and rollback plan before any write. Where evidence is missing or ambiguous, retain provisional/unknown data rather than fabricating a repair.
4. **Validate reporting:** controller Vendor, controller-proportion Provisional Shelly and matched Primary COP remain separate. Only matched, eligible electricity/thermal intervals can support Primary COP; assumed heating is not silently promoted. Validate December confirmed, assumed, unknown and residual categories and the 99.999% gate on backed-up real HA data.
5. **Chart follow-up after report review:** separately show backend-qualified validated points and eligible, clearly labelled partial/assumed points. Never mix recovered source-specific values into a whole-house total without identity, overlap and completeness evidence. Fit regression only to validated days.

Acceptance requires a complete current per-day/source inventory, every exception explained against recorded evidence, no duplicated meter energy, explicit unavailable values, unchanged originals unless an approved reversible remediation is executed, correct COP evidence classes, passing tests and documented live verification. Current status: **NOT VERIFIED; no recovery write authorized or performed**.
