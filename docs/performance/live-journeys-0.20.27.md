# Live Local On-Device Site and Video Journey Receipts (0.20.27)

- **Date:** 2026-12-21
- **Environment:** Linux-7.3.10-4-omarchy-x86_64 (glibc 2.44), Python 3.15.2, AMD shared-memory GPU, 61 GB RAM
- **Local runtime:** Ollama (`OLLAMA_NO_CLOUD=1`, proven `no-metered`), `DISTILL_PROVIDER=ollama`, `DISTILL_MODEL=qwen3.6:27b`, `DISTILL_LOCAL_THINK=false`
- **Direct API spend:** `$0.0000`

## Recorded End-to-End Journeys

| Journey | Command | Outcome | Wall time | Tokens (in / out) | Verification & Notes |
|---|---|---|---:|---|---|
| 1. Live site capture + analysis + synthesis | `distill --cost-mode no-metered site https://peps.python.org/pep-0020/ --topic py-docs --seed-only --max-pages 1` | Pass (`rc=0`) | 24m 4s (`1444.73s`) | 6,118 / 4,697 | Real headless Chromium capture -> structured Markdown (`2.5 KB`) -> insights (`6.1 KB`, `1/1` numeric checks passed) -> site synthesis (`5.9 KB`), topic site synthesis (`6.9 KB`), corpus synthesis (`4.8 KB`) |
| 2. Live site repeat (before fix) | Same command | Observed bug (`rc=0`) | 25m 52s (`1553.37s`) | 5,347 / 3,394 | Page correctly skipped (`1 unchanged`), but site/topic/corpus syntheses re-ran unnecessarily |
| 3. Live site repeat (after `0.20.27` fix) | Same command | Pass (`rc=0`) | 4.3s (`4.94s` wall) | 0 / 0 | Reused existing page insights and all 3 existing synthesis artifacts (`$0.0000`, 0 LLM calls) |
| 4. Live video capture + analysis (`#67`) | `distill --cost-mode no-metered video https://www.youtube.com/watch?v=x7X9w_GIm1s --topic py-video` | Pass (`rc=0`) | 4m 4s (`246.12s`) | 1,860 / 418 | Real public YouTube video (*Python in 100 Seconds*, Fireship, `2m`), `complete` captions, `1/1` numeric checks passed, insights (`2.6 KB`) |
| 5. Live video repeat (no-op) | Same command | Pass (`rc=0`) | 6.51s | 0 / 0 | Reused existing transcript and insights without a model call |
| 6. Audit & Living Evidence Matrix | `distill audit all --report-only` and `distill audit all --matrix --json` | Pass (`rc=0`) | < 1s | 0 / 0 | After `0.20.27` canonical v3 sidecar fix: `total_sources=2`, `verified=2`, `flagged=0`, `unchecked=0`, `invalid=0`, `stale_prompts=0` |

## Bugs Found and Fixed During Live Execution

1. **Unchanged site repeat re-ran syntheses (`distill/commands/_site_ingest.py`, `distill/commands/discover.py`):** when `analyzed_pages == 0` and existing synthesis artifacts already exist, `distill site` now reuses them instead of re-synthesizing (reducing unchanged repeat from 25m 52s / 8,741 tokens to 4.3s / 0 tokens).
2. **Living Evidence Matrix v3 verify-sidecar parsing (`distill/pipeline/evidence_matrix.py`):** canonical v3 `_Verify.json` sidecars (`schema_version: 3`, `insight_sha256`, `checked`, `unsupported`) were previously classified as `unchecked`. Switched to `parse_verify_sidecar()` first so real v3 sidecars classify accurately as `verified`, `flagged`, `invalid`, or `unchecked`.

## Remaining Scope Limits

- Multimodal sampled-frame video-model qualification (`#67`) and expert-reviewed research-desk evaluation (`#78`) remain open until evaluated with a calibrated multimodal/research judge.
- Combined with the live `$0` local PDF analysis and no-op receipt recorded in `v0.20.17` (`docs/performance/speaker-disclosure-eval-0.20.17.md`), all three core source families (paper/PDF, site, and video) now have end-to-end live `$0` local receipts including repeat/no-op convergence.
