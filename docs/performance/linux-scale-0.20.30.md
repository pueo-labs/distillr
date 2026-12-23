# Linux Scale and Workflow Replay Baseline (0.20.30 prep)

Offline `$0.0000` benchmark receipt captured on native Linux x86_64 against
generated temporary corpora and frozen workflow fixtures. No user library,
network source, or live model endpoint was contacted.

## Environment and Execution

- **Platform:** Linux x86_64, 16 logical CPUs, CPython 3.15.2 (non-free-threaded)
- **Measured tree:** `0.20.29` plus Waves 1-3 (`#85`, `#67`, `#78`) prior to the `0.20.30` version bump and `uv.lock` merge
- **Execution:** fresh child process per sample, `warmups=1`, `iterations=5`, nearest-rank quantiles, parent instrumentation stripped from worker
- **Direct API spend:** `$0.0000` (`network: fail-closed`, deterministic stub provider)
- **Note on sample size:** `n=5` provides p50/min/max orientation (`p95` requires `>= 20` samples)

## Corpus Scale: `scale=100`

Generated corpus (`seed=20260711`): 404 files, 758,863 bytes, 100 links (6 broken), 5 duplicate groups (`video=40`, `site=30`, `paper=20`, `x=10`). Every operation verified corpus integrity unchanged before and after execution.

| Operation | p50 wall (ms) | min wall (ms) | max wall (ms) | p50 CPU (ms) | max peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `discover_insights` | 85.06 | 83.80 | 86.30 | 88.26 | 54.8 |
| `search_hit` | 173.52 | 171.13 | 176.14 | 179.49 | 57.6 |
| `search_miss` | 171.41 | 169.73 | 178.17 | 177.10 | 57.6 |
| `check_links` | 8.07 | 7.72 | 8.89 | 8.25 | 54.1 |
| `near_duplicates` | 143.26 | 141.10 | 149.08 | 147.97 | 59.4 |
| `dashboard_snapshot` | 150.60 | 148.71 | 151.55 | 155.86 | 55.1 |

## Corpus Scale: `scale=500`

Generated corpus (`seed=20260711`): 2,004 files, 3,952,377 bytes, 500 links (30 broken), 25 duplicate groups (`video=200`, `site=150`, `paper=100`, `x=50`). Every operation verified corpus integrity unchanged before and after execution.

| Operation | p50 wall (ms) | min wall (ms) | max wall (ms) | p50 CPU (ms) | max peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `discover_insights` | 400.74 | 396.49 | 410.64 | 415.91 | 55.9 |
| `search_hit` | 838.16 | 834.89 | 853.47 | 868.07 | 71.1 |
| `search_miss` | 847.73 | 832.28 | 855.00 | 877.34 | 71.1 |
| `check_links` | 33.16 | 32.92 | 35.23 | 34.01 | 54.3 |
| `near_duplicates` | 718.00 | 706.30 | 722.76 | 742.60 | 78.3 |
| `dashboard_snapshot` | 701.42 | 698.05 | 715.76 | 727.08 | 57.2 |

Scaling from `scale=100` to `scale=500` (`5x` files/sources) tracks nearly linearly (`4.1x`-`5.0x` wall time) with bounded RSS (`54.3`-`78.3` MiB). For separate non-comparable platform context, the archived Windows `0.19.60` `scale=500` receipt (`corpus-scale-500-windows-0.19.60.json`) recorded `1,915.15 ms` for `discover_insights` and `4,186.53 ms` for `search_hit` on different hardware, OS, and Python version; do not read that as a direct speedup ratio.

## Workflow Replay (Deterministic Stub, `wait_ns=0`)

Replays paper, video, site, synthesis, verify, profile, and report paths against frozen receipts (`p50_provider_wait_ns=0`, so wall time equals Distill-owned overhead).

| Operation | p50 wall (ms) | min wall (ms) | max wall (ms) | p50 CPU (ms) | max peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `paper_analyze` | 226.79 | 225.49 | 232.36 | 231.46 | 88.9 |
| `video_analyze` | 1.98 | 1.95 | 2.03 | 2.04 | 60.1 |
| `site_analyze` | 2.83 | 2.75 | 3.32 | 2.91 | 60.2 |
| `paper_synthesize` | 14.84 | 14.71 | 15.27 | 12.53 | 60.7 |
| `verify_numeric` | 1.76 | 1.64 | 1.83 | 1.11 | 60.0 |
| `profile_preview` | 0.65 | 0.64 | 0.66 | 0.65 | 60.1 |
| `profile_run` | 9.48 | 9.22 | 10.08 | 5.89 | 60.4 |
| `report_synthesize` | 48.65 | 48.28 | 52.52 | 48.63 | 75.5 |

## Reproduction

```bash
uv run --frozen python -m benchmarks.corpus_scale --scale 100 --iterations 5
uv run --frozen python -m benchmarks.corpus_scale --scale 500 --iterations 5
uv run --frozen python -m benchmarks.workflow_replay --iterations 5
```
