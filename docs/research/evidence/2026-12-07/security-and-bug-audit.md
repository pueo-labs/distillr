# Security, Cost-Policy, Pipeline, and Parse-Boundary Audit Receipt (2026-12-07)

## Scope

- Baseline commit audited: `88f656c7` (`main`, after PR #117 closed #106, enabled 100% Pyright strict over `distill/`, and added the blocking `>= 95.0%` branch-only CI gate).
- Review lenses:
  1. Network SSRF, redirect header isolation, browser subprocess execution, filesystem confinement, MCP redaction, web routes, and theme parsing.
  2. Core synthesis, concept canonicalization, numeric verification, audit reanalysis, wiki-links, claims, and CLI resolution logic.
  3. Cost-policy enforcement, MCP spend caps, workflow budgets, and parse-at-boundary JSON/TOML/state integrity.
- Spend incurred: `$0.00` (offline static inspection and unit/property test verification only).

## Resolved Findings

### Wave 1: Security, Trust-Boundary, and Cost-Policy Hardening (PR #118, `d1d3b5fe`)

1. **High - IPv6 `::/96` and Teredo/6to4 SSRF bypass (`distill/ingestors/net.py`)**: Unconditionally reject deprecated RFC 4291 IPv4-compatible `::/96` addresses (`::127.0.0.1`, `::169.254.169.254`, `::10.0.0.1`) and non-global Teredo (`2001::/32`) / 6to4 (`2002::/16`) transition addresses while keeping global `::ffff:<public>` and `64:ff9b::<public>`.
2. **Medium - Cross-host `Proxy-Authorization` redirect leak (`distill/ingestors/net.py`)**: Strip `Authorization`, `Cookie`, and `Proxy-Authorization` case-insensitively across both `redirected.headers` and `redirected.unredirected_hdrs`.
3. **Medium - Browser launch CWD/env isolation (`distill/ingestors/sites/system_browser.py`, `distill/ingestors/youtube/browser_search.py`)**: Switch system browser discovery from `shutil.which` to `resolve_executable`, run browser validation inside `package_install_context()`, pass `sanitized_package_env()` to YouTube Playwright launch, and set `accept_downloads=False` and `Accept-Encoding: identity`.
4. **Medium - MCP host path and raw exception leakage (`distill/mcp/tools/okf.py`, `distill/mcp/tools/watch.py`)**: Redact host-absolute OKF validation `root` and issue paths via `agent_visible_path`, and route `watch_add` auto-instruction errors through `agent_safe_error`.
5. **Medium - Symlink-following and unbounded web route reads (`distill/web/routes/videos.py`, `channels.py`, `topics.py`)**: Read metadata and markdown artifacts through bounded `read_confined_text` and `strict_json_loads`.
6. **Low - arXiv PDF download transport hardening (`distill/ingestors/papers/arxiv.py`)**: Enforce default ports only, strip explicit `:80` on HTTP-to-HTTPS upgrade, use `requests.Session()` with `trust_env = False`, and pin each hop via `resolve_public_ip` + `pin_host_to_ip`.
7. **Low - Root-pinned confined state lock (`distill/library/confined_state.py`)**: Acquire a reentrant root-level `confined-write` lock via `confined_state_lock_path` before locking the target path.
8. **Low - Theme slug Windows reserved names and TOML/JSON recursion (`distill/web/theme.py`, `distill/web/theme_routes.py`)**: Reject Windows reserved device names (`con`, `prn`, `aux`, `nul`, `com1`-`com9`, `lpt1`-`lpt9`) and catch `RecursionError` in `parse_theme` and `POST /themes/import`.
9. **High - MCP hard spend cap `NaN`/negative bypass (`distill/config.py`, `distill/mcp/server.py`)**: Validate `distill_mcp_max_spend_per_call` as finite non-negative and fail closed in `capped_tracker()`.
10. **High - `distill eval` swallowing `BudgetExceededError` / `CostPolicyError` (`distill/eval/harness.py`)**: Re-raise both exceptions across `_analyze`, `_pairwise`, and `_faithfulness`, and harden `_cached_analysis` against booleans and non-finite/negative numbers.
11. **High - `topic-watch` workflow budget mismatch (`distill/commands/topic_watch.py`, `_learning.py`, `_command_cost.py`)**: Normalize `Topic Watch:` / `Topic Watch Preview:` headers to `"topic-watch"` and wire `entry.max_run_cost` and remaining `entry.monthly_budget` into `CostTracker`.
12. **High - `distill bench` `no-metered` bypass and non-finite decode rates (`distill/commands/bench.py`)**: Enforce `require_route_allowed` before remote/non-loopback Ollama probes and parse `stored_decode_rates` via `strict_json_loads` with finiteness checks.

### Wave 2: Pipeline, Verification, Concept, CLI, and Parse-Boundary Fixes (PR #119, `29e09b24`)

13. **Critical - `synthesize_channel` per-character receipt iteration (`distill/pipeline/synthesis/topic.py`)**: Collect per-video `(slug, body)` tuples in `_gather_video_insight_parts` and pass genuine per-video receipts to `write_verified_synthesis`.
14. **High - `canonicalize()` `deal.PostContractError` (`distill/concepts/normalize.py`)**: Add invariant tech acronyms (`https`, `flops`, `tflops`, `pflops`, `gflops`, `dbms`, `cors`, `iops`, `mips`, `tops`, `saas`, `paas`, `iaas`) and iterate normalization to a fixed point so `HTTPSs`, `FLOPSs`, and `models_s` are strictly idempotent.
15. **High - Numeric verifier negative currency and scaled years (`distill/pipeline/_verify_numeric.py`)**: Preserve minus signs on `-$200`, `$-200`, and `-$1.5B` across claim and source regexes, and apply trailing scale factors before classifying `1900..2099` as a year (`2000 million`).
16. **High - `audit_reanalysis` path resolution (`distill/pipeline/audit_reanalysis.py`)**: Resolve topic-relative `InsightRef.artifact_path` under `library/topics/<topic>/` with fallback to library-relative paths.
17. **High - Blank wiki-links and non-UTF-8 files (`distill/library/links.py`, `distill/library/wikilinks.py`)**: Skip whitespace-only targets (`[[ ]]`), normalize blank display titles (`[[foo| ]]`) to the slug, and catch `UnicodeError` alongside `OSError`.
18. **Medium - JSON `null` in claims extraction (`distill/claims/extract.py`)**: Require `isinstance(val, str)` so `null` does not turn into literal `"None"`.
19. **Medium - Broken-link topic bucketing (`distill/commands/audit.py`)**: Compute `relative_to(library_dir)` before scanning for `"topics"`.
20. **Medium - `distill open --channel` without topic (`distill/commands/maintain.py`)**: Resolve the channel's owning topic via `Library` instead of falling through to `None`.
21. **Low - Preview cache, search truncation, and chunk bool indices (`preview_cache.py`, `search.py`, `chunk_selection.py`)**: Preserve `revision_status`/`captured_revisions`, guarantee `_truncate_at_word(text, max_len)` never exceeds `max_len`, and exclude `bool` from integer chunk indices.
22. **Medium - Ollama stream frame and token counter validation (`_ollama_metadata.py`, `_ollama_stream.py`)**: Parse chat frames with `strict_json_loads` catching `(RecursionError, ValueError)` and validate `prompt_eval_count`/`eval_count` as finite non-negative integers.
23. **Medium - `RecursionError` in `json_extract.py` and `profile_run.py`**: Catch `RecursionError` in `extract_json` and fail closed in `_parse_cost_log_append`.
24. **Medium - Topic goals store integrity (`distill/pipeline/goals.py`)**: Filter non-dict entries, guard empty `goal` lines, reject `bool`/`Infinity`/`NaN` in `_int_value`, serialize with `allow_nan=False`, and lock read-modify-write in `save_topic_goal`.
25. **Medium - >4300-digit `ValueError` and `RecursionError` JSON boundary sweep**: Catch `(RecursionError, ValueError)` across `audit.py`, `insights.py`, `okf_v02.py`, `_agent_pending.py`, `_agent_submission.py`, `worker/_contracts.py`, `_transcribe_parent.py`, `sites/scraper.py`, `doctor/adapter_native_usage.py`, `agent_skills/lifecycle.py`, `agent_skills/bundle.py`, and `eval/judge.py`.
26. **Medium - `claude_md.py` and `_learning.py` parse boundaries**: Use `strict_json_loads`, reject `Infinity`/`bool` `source_count`, catch `UnicodeError` on `top_named_things`, and catch `(RecursionError, ValueError)` in `_query_strings_from_response_text`.
27. **Low - `reprocess._metadata_int` and `JsonEnvelope.from_json`**: Guard non-finite floats in `_metadata_int` and verify `isinstance(raw, dict)` in `JsonEnvelope.from_json`.

## Verification Receipts

- Regression suites added: `tests/unit/test_security_and_cost_audit_fixes.py` (48 tests) and `tests/unit/test_bug_hunt_and_parse_boundary_fixes.py` (27 tests including Hypothesis idempotence property).
- Hosted Linux Python 3.15 CI on PR #119 (`29e09b24`): `8,682 passed`, `97.21%` combined coverage, `15,534/16,342` (`95.06%`) exact branch-only coverage (blocking floor `95.00%`).
- Static and security gates: `ruff check`, `ruff format --check`, `pyright --warnings distill/` (`strict = ["distill"]`, 0 errors / 0 warnings), `lint-imports` (4/4 contracts kept), `bandit` (0 Medium / 0 High), and `pip-audit` (0 vulnerabilities).
- Remaining open release-readiness items (unchanged by offline audit): owner-authorized live paper/video/site journeys, assistive-technology review, and expert-reviewed research-quality evaluation baseline for default promotion.
