# October 2026 site electricity: read-only comparison

Source: 2026-12-11 HEI database backup and previously exported October daily CSV. The table shows potential presentation only; current HA configuration and historical mapping applicability were not supplied. Source identities must match the configured entities. Evidence is provisional and exact missing interval boundaries are not retained. The source subtotals are not aligned and cannot be combined into household electricity. No database or historical records were changed.

Identities recorded in the backup: site.pv = `sensor.solaredge_ac_energy_kwh`; site.import = `sensor.solaredge_m1_imported_kwh`; site.export = `sensor.solaredge_m1_exported_kwh`.

| Date | Before: household / PV / import / export kWh | After: PV provisional / import provisional / export provisional kWh (coverage) |
|---|---|---|
| 2026-10-01 | — / — / — / — | 47.248 (46.3%) / 20.208 (64.8%) / 37.930 (42.2%) |
| 2026-10-02 | — / — / — / — | 38.452 (42.4%) / 16.402 (67.4%) / 30.491 (39.7%) |
| 2026-10-03 | — / — / — / — | 46.168 (47.6%) / 19.541 (64.1%) / 35.430 (42.6%) |
| 2026-10-04 | — / — / — / — | 45.936 (47.5%) / 15.291 (72.2%) / 30.061 (39.1%) |
| 2026-10-05 | — / — / — / — | 34.776 (47.5%) / 25.241 (74.2%) / 22.721 (37.5%) |
| 2026-10-06 | — / — / — / — | 44.616 (46.8%) / 18.760 (70.4%) / 34.250 (36.5%) |
| 2026-10-07 | — / — / — / — | 42.820 (47.2%) / 21.010 (77.0%) / 31.010 (38.1%) |
| 2026-10-08 | — / — / — / — | 20.664 (40.3%) / 16.017 (80.7%) / 13.181 (32.1%) |
| 2026-10-09 | — / — / — / — | 9.632 (42.3%) / 19.462 (99.8%) / 2.619 (34.2%) |
| 2026-10-10 | — / — / — / — | 12.440 (42.0%) / 17.980 (87.2%) / 4.840 (24.8%) |
| 2026-10-11 | — / — / — / — | 21.616 (42.2%) / 24.539 (99.8%) / 7.570 (36.5%) |
| 2026-10-12 | — / — / — / — | 14.372 (40.2%) / 24.673 (99.2%) / 5.079 (22.9%) |
| 2026-10-13 | — / — / — / — | 40.240 (48.2%) / 22.188 (69.5%) / 26.789 (34.0%) |
| 2026-10-14 | — / — / — / — | 34.936 (42.8%) / 21.454 (82.7%) / 24.041 (36.6%) |
| 2026-10-15 | — / — / — / — | 34.320 (42.9%) / 22.478 (72.2%) / 22.459 (35.8%) |
| 2026-10-16 | — / — / — / — | 31.592 (42.3%) / 21.840 (85.2%) / 18.559 (32.1%) |
| 2026-10-17 | — / — / — / — | 35.268 (43.6%) / 19.979 (68.7%) / 23.631 (36.4%) |
| 2026-10-18 | — / — / — / — | 31.584 (42.1%) / 26.060 (85.7%) / 17.512 (33.1%) |
| 2026-10-19 | — / — / — / — | 29.304 (40.9%) / 18.690 (83.0%) / 18.150 (33.7%) |
| 2026-10-20 | — / — / — / — | 30.340 (41.0%) / 18.423 (82.4%) / 20.841 (31.8%) |
| 2026-10-21 | — / — / — / — | 9.792 (40.9%) / 23.819 (94.5%) / 3.780 (28.5%) |
| 2026-10-22 | — / — / — / — | 15.960 (40.1%) / 23.619 (99.6%) / 4.610 (27.9%) |
| 2026-10-23 | — / — / — / — | 26.944 (42.6%) / 22.692 (89.4%) / 14.730 (34.4%) |
| 2026-10-24 | — / — / — / — | 18.536 (40.5%) / 22.038 (87.0%) / 8.291 (32.6%) |
| 2026-10-25 | — / — / — / — | 23.728 (37.8%) / 32.442 (79.4%) / 13.711 (28.3%) |
| 2026-10-26 | — / — / — / — | 33.616 (41.5%) / 45.051 (89.9%) / 18.179 (29.6%) |
| 2026-10-27 | 50.512 / 34.804 / 33.849 / 18.141 | reference only / reference only / reference only |
| 2026-10-28 | 45.023 / 28.472 / 28.871 / 12.320 | reference only / reference only / reference only |
| 2026-10-29 | 37.954 / 20.724 / 26.580 / 9.350 | reference only / reference only / reference only |
| 2026-10-30 | 35.748 / 17.408 / 26.410 / 8.070 | reference only / reference only / reference only |
| 2026-10-31 | 44.163 / 30.232 / 28.660 / 14.729 | reference only / reference only / reference only |

October 1–26 previously have no authoritative daily household/PV/import/export value in the CSV. October 27–31 have authoritative values; recovered overlaps are non-additive references. The after-column does not change the authoritative values or derive household, self-consumption, net-grid balance or COP.

Exact missing intervals, source-effective mapping and independently matching intervals are unavailable in these persisted source-day payloads. Obtain bounded Recorder/Influx interval evidence and confirmed mappings before proposing any interval-level completion. Rollback: disable or revert this read-time presentation change; it makes no database writes.

Backup SHA-256 before read: `7c75547b4d1020030e7896e82d61dee64f735caa2a83ea8c0e6a355f0ffa10c1`.
