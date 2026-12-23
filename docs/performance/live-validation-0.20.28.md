# Live Local Validation & Linux Platform Receipts (0.20.28)

- **Date:** 2026-12-22
- **Release commit:** `9b3027c8738fbf5758430588d1cf16f7bca34614` (`v0.20.28`)
- **Environment:** Linux x86_64, Python 3.15.2, AMD shared-memory GPU, 61 GB RAM
- **Local runtime:** Ollama (`OLLAMA_NO_CLOUD=1`, proven `no-metered`), `DISTILL_PROVIDER=ollama`, `DISTILL_MODEL=qwen3.6:27b`, `DISTILL_LOCAL_THINK=false`
- **Direct API spend:** `$0.0000`

## 1. Clean-Install Wheel, Artifact Sizes, Cold Start, and Exports (Linux)

Advances Section B.1 of [`../design/path-to-1.0.md`](../design/path-to-1.0.md) with native Linux clean-install measurements against the exact `distillr-0.20.28` wheel installed into a fresh isolated virtual environment.

| Measurement | Value | Notes |
| --- | --- | --- |
| Wheel size (`distillr-0.20.28-py3-none-any.whl`) | `1,439,200` bytes (`4,773,176` uncompressed) | `525` archive members |
| Sdist size (`distillr-0.20.28.tar.gz`) | `1,209,815` bytes | Clean `uv build` output |
| Isolated clean venv install time | `10.46 s` | 73 packages resolved cleanly (`mcp==2.4.1`, `yt-dlp==2026.12.12`) |
| `distill --version` cold start (n=10) | min `451.8 ms`, p50 `474.2 ms`, max `1,441.5 ms` | All samples returned `0.20.28`; max was first cold process launch |
| `distill-mcp --help` | `rc=0` | Installed console entrypoint healthy |
| `distill export claim-verification --what bundle --format bundle` | `rc=0`, `495.4 ms` | `28.4 KB` ZIP archive on temp copy of `examples/library/` |
| `distill export claim-verification --what bundle --format okf` | `rc=0`, `520.1 ms` | `12` files written |
| `distill export claim-verification --what citations --format bibtex` | `rc=5`, `465.0 ms` | Expected on `examples/library/` (no paper citation metadata) |
| `distill export html-live --what citations --format bibtex` | `rc=0` | `9` lines exported from live ingested arXiv HTML paper |

## 2. Live `distill-mcp` Stdio Validation (`#144`, `#147`)

Executed via the official Python `mcp` stdio client against the clean-installed `distill-mcp` entrypoint (running on newly released `mcp 2.4.1`):

| Profile / Call | Expected Contract | Observed Result |
| --- | --- | --- |
| Default profile (`tools/list`) | 27 tools, per-tool Draft 2020-12 `outputSchema`, no `{result: string}` | Pass (`27` tools, `0` bad schemas, `58,360` B default JSON / `53,749` B compact) |
| `DISTILL_MCP_PROFILE=lean` (`tools/list`) | 8 tools, under 17 KB budget | Pass (`8` tools, `0` bad schemas, `16,464` B default JSON / `15,154` B compact) |
| `list_topics` | `outcome="ok"`, `isError=false` | Pass (`is_error=false`, `outcome="ok"`, `topic_count=1`) |
| `find_insights` (non-matching query) | `outcome="empty"`, `isError=false` | Pass (`is_error=false`, `outcome="empty"`) |
| `read_insight` (`../../etc/passwd`) | `outcome="error"`, `isError=true`, `retryable=false` | Pass (`is_error=true`, `outcome="error"`, `retryable=false`) |
| `watch_add` (read-only mode) | `outcome="refused"`, `isError=true` | Pass (`is_error=true`, `outcome="refused"`) |
| `ask` with `queries` (read-only mode) | `outcome="refused"`, `isError=true` | Pass (`is_error=true`, `outcome="refused"`) |
| `ask` with `queries` (Ollama set, no matching docs) | `outcome="empty"`, `reason="no_coverage"`, `isError=false` | Pass (`is_error=false`, `outcome="empty"`, `reason="no_coverage"`, `data=null`) |

Every call response passed `Draft202012Validator` validation against its advertised per-tool `outputSchema`.

## 3. Live `$0` arXiv HTML Paper Capture, Repeat, and `distill ask` (`#145`, `#146`, `#147`)

Target paper: `2605.16562v1` (*Scaling Accessible Mathematics on arXiv: HTML Conversion and MathML 4*).

| Journey | Command | Outcome | Wall time | Tokens (in / out) | Evidence |
| --- | --- | --- | ---: | --- | --- |
| Live arXiv HTML ingest | `distill --cost-mode no-metered papers "LaTeXML Rust arXiv HTML" --topic html-live --no-expand --no-rerank --limit 1` | Pass (`rc=0`) | `516 s` (`8m 36s`) | `8,148 / 2,502` | `Capture Source: arxiv_html`, `source_capture: "full_html"` in `paper-input-evidence.*.json`, `18.7 KB` `_Paper.md`, `35` `<!-- anchor: ... -->` markers, `9` `##` headings, `7.2 KB` `_Insights.md` (`9/9` numeric checks passed), `5.5 KB` paper synthesis (`6/7` numeric checks; `"50%"` flagged because the paper wrote `"roughly half"`) |
| Live repeat no-op | Same command | Pass (`rc=0`) | `1 s` | `0 / 0` | Excluded 1 paper already in `html-live`; zero LLM calls, `$0.0000` |
| Live `ask --query` (RRF) | `distill --cost-mode no-metered ask "What progress is reported on the Rust reimplementation of LaTeXML?" --topic html-live --query "LaTeXML Rust port compute costs previews"` | Pass (`rc=0`) | `83 s` | Local `$0.0000` | `1/1` numeric checks passed; frontmatter recorded both `retrieval_queries`; `citation_sections` recorded `Insights: "Summary"`, `Paper: "Abstract"` (because the query variant matched Abstract phrasing verbatim), `Synthesis: "full artifact"` |
| Live `ask` (later-section reach) | `distill --cost-mode no-metered ask "What guardrails and speedup factor were measured in the Rust reimplementation of LaTeXML?" --topic html-live` | Pass (`rc=0`) | `97 s` | Local `$0.0000` | `1/1` numeric checks passed; `citation_sections` selected `"6 A Rust reimplementation of LaTeXML"` directly from the live captured HTML receipt, extracting all 7 guardrails, the 332-case test suite, the hourly maintainer backstop, and the 10-30x speedup |

## 4. Toolchain Pins & Date-Gate Probes (`#148`, `#149`)

- `python scripts/check_uv_pins.py --check --check-latest`: `uv pins consistent at 0.14.0` (`rc=0`), matching the latest upstream release.
- Gemini 4 cache-write pricing multiplier (`distill.llm._gemini_pricing.gemini_4_input_multiplier`):
  - `gemini-4-neon`, `10,000` input tokens, `2027-01-11` -> `1.0`
  - `gemini-4-neon`, `10,000` input tokens, `2027-01-12` -> `1.25`
  - `gemini-4-neon`, `2,048` input tokens, `2027-01-12` -> `1.0`

## 5. Real-World Observation Caught During Live Validation

During the live `2605.16562v1` capture, arXiv's HTML page chrome leaked two minor boilerplate headings into `_Paper.md` between `## Abstract` and `## 1 Background`:
- `#### Report GitHub Issue` (from `<dialog id="modal-form">`)
- `#### Keywords:` (from `<div class="ltx_keywords">`)

Follow-up fix is scheduled in the parser polish pass (skip `<dialog>` and `ltx_keywords` boilerplate in `distill/ingestors/papers/arxiv_html.py`).

## Remaining Scope Limits

- These receipts cover native Linux only; macOS/Windows clean-install wheel and live batch measurements remain open 1.0 items in [`../design/path-to-1.0.md`](../design/path-to-1.0.md).
- Expert-reviewed research-quality evaluation (`#78`), multimodal sampled-frame video qualification (`#67`), and upstream Python MCP Tasks support (`#85`) remain open.
