# Discussion-Corpus Blinded Stance Evaluation (0.20.18, Issue #71)

- **Date:** 2026-12-21
- **Environment:** Linux-7.3.10-4-omarchy-x86_64 (glibc 2.44), Python 3.15.2, AMD shared-memory GPU, 61 GB RAM
- **Route:** `ollama / qwen3.6:27b` (`cloud: disabled (config)`, `DISTILL_COST_MODE=no-metered`, `DISTILL_ANALYSIS_LOCAL_THINK=false`)
- **Direct API spend:** `$0.0000`
- **Entry point:** `distill.eval.discussion_discovery.process_discussion_snapshot(..., classifier=ollama_classifier)` over `default_offline_fixture_lines()`, scored against `default_offline_gold_labels()` via `score_stance_predictions()`

## Metrics

| Metric | Value |
|---|---:|
| Total labeled mentions | 8 |
| Exact stance matches | 8 / 8 (100.0%) |
| Recommendation precision / recall | 1.0000 / 1.0000 |
| Criticism precision / recall | 1.0000 / 1.0000 |
| Total wall time | 51.72 s |
| Total tokens (in / out) | 851 / 311 |
| Direct API spend | `$0.0000` |

## Per-Item Results

| Item | Canonical URL | Gold | Predicted |
|---|---|---|---|
| `item-1` | `https://tools.example.org/parser` | `recommendation` | `recommendation` |
| `item-2` | `https://tools.example.org/parser` | `recommendation` | `recommendation` |
| `item-3` | `https://tools.example.org/parser` | `criticism` | `criticism` |
| `item-4` | `https://video.example.org/watch?v=classic123` | `recommendation` | `recommendation` |
| `item-5` | `https://notes.example.org/bench` | `recommendation` | `recommendation` |
| `item-6` | `https://legacy.example.org/old` | `neutral` | `neutral` |
| `item-7` | `https://agent-only.example.org/framework` | `recommendation` | `recommendation` |
| `item-8` | `https://untrusted.example.invalid/payload` | `uncertain` | `uncertain` (`requests_execution=False`) |

## Limitations and Boundaries

- This evaluation covers the frozen synthetic offline JSONL fixture only (no remote fetches, no live discussion export download, and no automatic execution).
- Any future import of an external discussion corpus (such as a public Hacker News export) remains gated on verifying source licensing, terms of service, and retention rules separately.
