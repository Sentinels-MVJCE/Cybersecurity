# Test & Concurrent Benchmark Report

## 1. Automated Verification Matrix
| Suite / Check | Outcome Summary | Evidence Label |
|---|---|---|
| Phase 4 Stage 4-1 Sync (`test_phase4_stage1_sync.py`) | Separate `offline.db` -> `central.db` restore, broken offline audit chain rejection, submission protection & conflict table (`3 passed`) | `TESTED-AUTOMATED` |
| Phase 4 Stage 4-2 LAN/Hardening (`test_phase4_stage2_lan_hardening.py`) | Device enrolment/cross-centre block/revoke, strict Origin/security headers/Secure cookies/host guard, Local CA/SAN cert, zero-CDN `dist/` (`3 passed`) | `TESTED-AUTOMATED` |
| Phase 4 Stage 4-3 E2E (`test_phase4_stage3_e2e.py`) | Full 18-step lifecycle across 2 DBs + server crash recovery + central post-exam scoring; 2-centre isolation (`2 passed`) | `TESTED-AUTOMATED` |
| Phase 3D Regression (`test_phase3d_offline_cbt.py`) | Variants, auth, autosave, restart recovery, offline mode, answer-key separation, sync tamper, migrations (`6 passed`) | `TESTED-AUTOMATED` |
| Alembic Migrations (`0001` -> `0009`) | Fresh `upgrade head`, `downgrade 0008 -> upgrade head` (`MIGRATION_0009_OK`) | `TESTED-AUTOMATED` |
| Live Separate LAN Hardware Deployment | Simulated via loopback HTTP/TestClient & local X.509 cert verify; multi-PC physical LAN untested | `TESTED-SIMULATED` (loopback) / `UNTESTED` (multi-PC hardware) |

*(Final Phase 1–4 full backend pytest + slow Phase 2 scale + final Vitest/build run results are recorded in the final handoff after Stage 4-4 completion.)*

## 2. Concurrent CBT Benchmark Results (`scripts/benchmark_phase3d_load.py`)
- **Hardware & Runtime:** Windows 11 (`10.0.26300-SP0`), Python `3.12.10`, `AMD64`, `Intel64 Family 6 Model 170 Stepping 4` (18 logical CPUs), `15.43 GiB` RAM, `668+ GiB` disk free, `16` concurrent worker threads over FastAPI `TestClient` + SQLite WAL (`busy_timeout=5000ms`).
- **Warm-up:** `20` candidates (`bench_100.json`): `200` requests, `1` SQLite busy error (`0.5%`), `18.448s` wall time (`10.84 req/s`). (`10`-candidate warm-up in `bench_200.json`: `100` requests, `0` errors, `6.64s`, `15.06 req/s`).

### Concurrency = 100 Candidates (3 Measured Runs, `workers=16`)
| Metric | Run 1 | Run 2 | Run 3 | Median | Range (Min – Max) |
|---|---:|---:|---:|---:|---:|
| Wall Time (s) | 78.071 | 74.895 | 78.610 | **78.071** | 74.895 – 78.610 |
| Throughput (req/s) | 12.51 | 12.67 | 12.36 | **12.51** | 12.36 – 12.67 |
| Question Delivery p50 / p95 / p99 (ms) | 683.23 / 3094.84 / 4475.05 | 679.29 / 3054.56 / 5005.95 | 665.12 / 3471.74 / 4919.39 | **679.29 / 3094.84 / 4919.39** | p95: 3054.56 – 3471.74 |
| Answer Save p50 / p95 / p99 (ms) | 675.25 / 3967.40 / 5144.90 | 718.25 / 2874.45 / 4182.19 | 745.51 / 3438.40 / 5717.15 | **718.25 / 3438.40 / 5144.90** | p95: 2874.45 – 3967.40 |
| SQLite Busy / 5xx Errors | 5 (0.5118%) | 14 (1.4752%) | 6 (0.6173%) | Total **25** | 5 – 14 |
| Peak Traced Mem (MiB) / WAL (KiB) | 9.18 / 4534.45 | 9.27 / 4478.12 | 9.37 / 4417.77 | **9.27 MiB / 4478.12 KiB** | Mem: 9.18 – 9.37 MiB |
| Crash Recovery Time (ms) | — | — | 833.61 | **833.61** | — |

### Concurrency = 200 Candidates (3 Measured Runs, `workers=16`)
| Metric | Run 1 | Run 2 | Run 3 | Median | Range (Min – Max) |
|---|---:|---:|---:|---:|---:|
| Wall Time (s) | 170.347 | 211.246 | 139.194 | **170.347** | 139.194 – 211.246 |
| Throughput (req/s) | 9.86 | 7.28 | 13.56 | **9.86** | 7.28 – 13.56 |
| Question Delivery p50 / p95 / p99 (ms) | 621.97 / 3830.28 / 5348.17 | 920.00 / 3801.34 / 5812.91 | 641.42 / 2976.44 / 5162.97 | **641.42 / 3801.34 / 5348.17** | p95: 2976.44 – 3830.28 |
| Answer Save p50 / p95 / p99 (ms) | 727.68 / 4617.09 / 6003.08 | 1002.96 / 4435.88 / 6287.79 | 643.84 / 3035.48 / 5095.42 | **727.68 / 4435.88 / 6003.08** | p95: 3035.48 – 4617.09 |
| SQLite Busy / 5xx Errors | 68 (4.05%) | 102 (6.632%) | 24 (1.2712%) | Total **194** | 24 – 102 |
| Peak Traced Mem (MiB) / WAL (KiB) | 12.41 / 4518.35 | 12.02 / 6288.66 | 13.19 / 5862.18 | **12.41 MiB / 5862.18 KiB** | Mem: 12.02 – 13.19 MiB |
| Crash Recovery Time (ms) | — | — | 579.21 | **579.21** | — |

### Concurrency = 300 Candidates
- **Status:** `NOT EXECUTED` (benchmark canceled per user instruction to skip the 300-candidate pass and proceed to Stage 4-4).

### Observed Bottleneck Analysis (`TESTED-SIMULATED`)
1. Every CBT delivery and answer-save transaction opens as a SQLite `DEFERRED` transaction (`SELECT` -> `INSERT` into `audit_logs` + `candidate_answers`), which under 16 concurrent threads triggers SQLite `SQLITE_BUSY_SNAPSHOT` read-to-write lock-upgrade failures (`25` errors at 100 candidates, `194` at 200 candidates) without waiting for `busy_timeout`.
2. Argon2id credential verification during concurrent `/api/cbt/login` bursts accounts for sustained CPU usage (`~100–183s` CPU across 100–200 logins).
3. Recommendation for >100 concurrent active writers: migrate centre storage from SQLite to PostgreSQL or introduce an explicit single-writer serialized commit queue for hash-chained `audit_logs`.
