# Security, Cost-Policy, and Parse-Boundary Audit Receipt (2026-12-21)

## Scope

- Baseline commit audited: `f47d2c1c` (`main`, `v0.20.20`).
- Review lenses:
  1. MCP write-tool cost-policy refusal propagation (`CostPolicyError` vs `BudgetExceededError` across `distill/mcp/`).
  2. Remaining non-strict `json.loads` call sites across `distill/commands/` and `distill/ingestors/sites/_browser_worker.py`.
  3. Isolated Chromium structured Markdown extractor edge cases (nested code fences, ordered lists, blockquotes, chrome fallback).
- Direct API spend: `$0.00` (offline static inspection, unit tests, and headless Chromium verification).

## Resolved Findings (0.20.21)

1. **High - MCP `CostPolicyError` swallowed inside write-tool exception handlers (`distill/mcp/server.py`, `discover.py`, `papers.py`, `reports.py`, `sites.py`, `synthesis.py`, `watch.py`)**:
   - Previously, MCP write tools re-raised `BudgetExceededError` before `except Exception` but did not re-raise `CostPolicyError`, allowing `no-metered` route refusals to be logged and swallowed or turned into generic errors.
   - All MCP write-tool handlers now re-raise `(BudgetExceededError, CostPolicyError)`, and `@write_tool` converts `CostPolicyError` into a structured `status: "refused"`, `cost_policy_refused: true` JSON response with `mark_current_run_outcome("refused")`.
2. **Medium - Final non-strict `json.loads` call sites in `distill/commands/` and `_browser_worker.py`**:
   - Switched `distill/commands/_doctor_data.py`, `process.py`, `_site_ingest.py`, `maintain.py`, `papers.py`, and `distill/ingestors/sites/_browser_worker.py` to `strict_json_loads`, leaving zero non-strict `json.loads` calls across `distill/commands/`.
3. **Low - Structured Markdown edge cases in `distill/ingestors/sites/browser_extract.py`**:
   - Upgraded fenced code blocks to 4-backtick fences when code contains triple backticks, preserved `<ol><li>` numbered items vs `<ul><li>` bullets, and preserved `<blockquote>` (`> `) markers.
