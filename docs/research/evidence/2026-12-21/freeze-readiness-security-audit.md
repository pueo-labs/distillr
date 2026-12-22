# Freeze-Readiness Security & Edge-Case Audit (v0.20.16 through v0.20.27)

- **Date:** 2026-12-21
- **Scope:** All product surfaces added or modified between `v0.20.16` and `v0.20.27`, plus verification sidecar loaders and static/dependency security scans.
- **Static & dependency baselines:** `bandit -r distill/ -c pyproject.toml --severity-level medium` (0 medium/high findings), `pip-audit --skip-editable` (0 known vulnerabilities), `pyright --warnings distill/` (0 errors, 0 warnings across 100% of `distill/`), `lint-imports` (4/4 contracts kept), frozen `cli-v1.json` and `mcp-v1.json` snapshots verified.

## Audited Surfaces

| Surface | Key Controls Verified | Findings & Disposition |
|---|---|---|
| `distill/mcp/server.py` (MCP Skills + lean profile + `@write_tool`) | `CostPolicyError` propagates as structured `cost_policy_refused: true` across all 6 write-tool modules; `skill://` resources serve only packaged bundle files; frozen `mcp-v1.json` contract intact | Closed in `v0.20.21`; verified clean |
| `distill/mcp/tools/evidence.py` & `distill/library/local_receipts.py` | Verification sidecar JSON parsing | **Fixed in `v0.20.27`**: switched both sidecar loaders from `json.loads` to `strict_json_loads` to reject `NaN`/`Infinity` and oversized integers |
| `distill/mcp/tools/find.py` & `distill/mcp/tools/ask.py` | `resolve_within_library` + `is_corpus_artifact_path` confinement; bounded response size (`_MAX_READ_INSIGHT_RESPONSE_CHARS`); `topic="all"` routes through unified BM25 without creating synthetic topic directories | Verified clean |
| `distill/ingestors/sites/browser_extract.py` | Structured Markdown DOM extraction runs inside isolated headless Chromium page; chrome filtering preserves crawl links and falls back safely when only chrome exists; 4-backtick fences prevent code-block escape | Hardened in `v0.20.20` and `v0.20.21`; verified clean |
| `distill/pipeline/search.py` & `distill/pipeline/ask.py` | Bounded query length (`4,096`), term count (`128`), result cap (`50`); linear-time regexes for quoted phrases and `-exclude` (no nested quantifiers / ReDoS); cross-topic `--save` refused cleanly before LLM call | Verified clean |
| `distill/pipeline/evidence_matrix.py`, `distill/pipeline/impact.py`, `distill/library/links.py` | Confined reads (`read_confined_text` with explicit byte caps), dot-directory skip (`.distill/`), strict JSON sidecar parsing, Markdown pipe/newline cell escaping | Verified clean |
| `distill/web/routes/evidence.py`, `papers.py`, `videos.py`, `sites.py`, `templates/_backlinks.html` | Read-only GET endpoints (`/api/evidence-matrix`, `/api/backlinks`, `/api/impact`) emit `Cache-Control: no-store`, never expose absolute host paths, and rely on Jinja autoescaping (no `|safe` on untrusted metadata or excerpts) | Verified clean |

## Open Medium-or-Higher Findings

- **None (0 open validated medium-or-higher findings).**
- Remaining pre-`1.0.0` non-security gates remain tracked honestly in [`ROADMAP.md`](../../../ROADMAP.md): manual NVDA/VoiceOver assistive-technology review and expert-reviewed research-desk evaluation baseline.
