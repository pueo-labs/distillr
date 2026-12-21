# Local On-Device Operator Journey Receipt (0.20.16)

- **Date:** 2026-12-21
- **Environment:** Linux-7.3.10-4-omarchy-x86_64 (glibc 2.44), Python 3.15.2, AMD shared-memory GPU, 61 GB RAM
- **Local runtime:** Ollama (`cloud: disabled (config)`, proven `no-metered`), model `qwen3.6:27b`
- **Direct API spend:** `$0.00`

## Recorded Journeys

| Step | Command / Surface | Outcome | Wall time | Notes |
|---|---|---|---:|---|
| 1. Setup & billing proof | `distill --cost-mode no-metered doctor` | Pass (`rc=0`) | 1.72 s | Confirmed `Ollama: running (6 models)`, `cloud: disabled (config)`, Playwright bundled Chromium, `yt-dlp v2026.12.06`, deterministic numeric verify tier |
| 2. Live site capture | `distill --cost-mode no-metered site https://example.com --topic web-smoke --seed-only --scrape-only` | Pass (`rc=0`) | 3.28 s | Live headless Chromium capture, confinement, and receipt persistence |
| 3. Local LLM throughput probe | `llm_call(ollama/qwen3.6:27b, max_tokens=256, timeout=60)` | Observed limit | 71.10 s | `in=27`, `out=256`, `finish='length'`, `text=''` (`~3.6 tok/s`, `$0.00`). Reproduces thinking-token budget exhaustion when default thinking is active on a small output cap |
| 4. Local PDF intake & repeat | `ingest_local_file` (offline stubbed LLM, 40-page PDF) | Pass | 241.1 ms cold / 226.5 ms repeat | `no_op=True` on unchanged repeat; see [`pdf-intake-profile-0.20.16.md`](pdf-intake-profile-0.20.16.md) |

## Honest Scope Limits

- Full multi-call live paper, video, and site synthesis journeys on `qwen3.6:27b` were not completed in this pass because `~3.6 tok/s` with default thinking exceeds interactive wall-clock budgets (~20+ minutes per 4K-token call).
- Manual NVDA/VoiceOver assistive-technology review and expert-reviewed research-desk evaluation remain open 1.0 gates in [`ROADMAP.md`](../../ROADMAP.md).
