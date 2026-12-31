# Roadmap

Distill is an active beta. This page is the concise public direction and the
evidence gate for 1.0. Shipped work belongs in the
[`docs/CHANGELOG.md`](docs/CHANGELOG.md), the area-by-area backlog lives in
[`docs/roadmap.md`](docs/roadmap.md), and implementation decisions live under
[`docs/design/`](docs/design/).

## Product direction

Distill is the persistent, verifiable research-corpus layer for people and
agents. Its human analogue is an exceptional research librarian, literature
analyst, and research desk. It discovers and captures current public sources
and local files, analyzes them through a configured model route, verifies
claims against source receipts, and maintains a plain-Markdown corpus that
remains readable without Distill.

The long-term product is not the largest possible corpus. It is the smallest
trustworthy body of research that preserves what matters in a field: canonical
sources, competing views, evidence, gaps, history, and meaningful changes. The
research-desk doctrine and feature-admission rubric live in
[`docs/design/research-desk-doctrine.md`](docs/design/research-desk-doctrine.md).

The near-term product goals are:

1. Improve corpus trust through current claim generations, derived-origin
   preservation, exact source identity, write-time verification, contradiction
   handling, and durable evidence.
2. Keep fast-moving topics current through goal-aware discovery and recurring
   profiles while distinguishing new documents from meaningful new knowledge.
3. Make bounded source-set ingestion easy to preview, approve, resume, and
   audit, with a future path toward inquiry maps and visible source-selection
   rationale.
4. Preserve the distinct contribution of every source family while compiling
   one cross-source view of the field.
5. Keep local inference genuinely no-metered while failing closed when billing
   status is ambiguous.
6. Finish the evidence needed for a credible 1.0 compatibility commitment.

The native corpus remains the source of truth. MCP, Agent Skills, Agent Plugins,
OKF exports, dashboard views, and future indexes are interfaces or projections
over those files, not alternate databases of record.

## Responsibility to the evidence

The collection must preserve context, source fidelity, material qualifications,
and explicit uncertainty. Keep source identity and dates, extraction, and
authored interpretation distinct. Explain conflicting evidence and expose
collection limits, including omissions, inaccessible material, language limits,
and incomplete discovery.

Refresh should explain what changed, which conclusions depend on it, and its
effect on the reader's question. Corrections and withdrawals must preserve
appropriate earlier provenance, flag affected synthesis, and revise affected
conclusions while retaining unresolved disagreement and unaffected findings.

Existing capture receipts, verification, claim history, audit, and profiles are
the starting points. Published `0.20.6` contains setup, preview replay, and
capture maintenance; it does not establish complete correction handling.
`0.20.7` keeps the bounded evidence-state correction scope.
`0.20.9` records current failures against the
[two-source correction episode](docs/design/research-desk-doctrine.md#correction-and-disagreement-episode).
Complete correction handling and selective revision remain planned in the
post-1.0 research-desk program; this requirement does not claim shipped support
or introduce new infrastructure.

On main, [MCP command history](docs/mcp.md#tools) distinguishes returned
errors and refusals from successful calls. This checks delivery status.
Source support still requires a separate review.

## Decision boundaries

Distill uses deterministic rules for facts with ground truth: schema parsing,
URL and path safety, exact receipt checks, cost refusal, action identifiers,
approval classes, and verifier stop conditions. Semantic questions such as
source fit, novelty, quality, faithfulness, rumor likelihood, and contradiction
interpretation belong to model judgment. For irreversible actions, models
return per-criterion verdicts and Python aggregates, records, and gates them.

Do not add keyword, regex, length, similarity, or score thresholds as substitutes
for semantic judgment. The complete rule and remediation ledger are in
[`docs/design/agentic-balance.md`](docs/design/agentic-balance.md) and
[`docs/design/model-judgment-vs-brittle-fallbacks.md`](docs/design/model-judgment-vs-brittle-fallbacks.md).

## Roadmap operating model

This roadmap is ordered by dependency and release evidence, not by calendar.
It does not assign days, weeks, effort points, or delivery dates. A version
advances when its exit evidence is complete. Version numbers reserve an order
and a scope; they are not schedule promises.

- Keep one active product release and one explicitly named next release.
- Freeze the active release scope after implementation begins. Admit only work
  required to satisfy its stated outcome or release gates.
- Treat security, data-loss, billing, and compatibility defects as release
  blockers. An additional patch release may be inserted for one of those
  blockers, but this table must be updated before that work merges. Released
  version numbers are never reused or redefined.
- Do not start a dependent row while an earlier row lacks its exit evidence.
  Independent investigation may continue, but it does not become release scope
  until the table is updated.
- Keep shipped detail in the changelog. Keep this page focused on decisions,
  remaining evidence, and the next executable release boundary.

## Versioned execution sequence

| Order | Version | State | Outcome | Required exit evidence |
|---|---|---|---|---|
| 1 | `0.19.74` | Shipped | Release the optional OpenRouter route and Python 3.15 readiness watch with complete provider, billing, privacy, configuration, and operator truth | Package and generated distribution versions aligned; live OpenRouter doctor receipt recorded under a `$20` hard cap; full CI and security gates, exact-wheel installation, `.env.example`, no-metered refusal, release artifacts, and notes verified |
| 2 | `0.20.0` | Released | Add the requested private editorial consumer and optional standalone skill without changing corpus truth or default research routes | Weekly budget and crash/concurrency tests; independent paid rewrite and receipt checks; model comparison; Markdown/DOCX sample; portable packages; CI and package publication; see [release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.0) |
| 3 | `0.20.1` | Shipped | Close local-inference billing and runtime compatibility blockers, with bounded arXiv request pacing | Ollama daemon/model proof and refusal before prompt transmission; modern and genuine legacy MCP stdio receipts; Agent Plugins schema and archives; pacing and retry tests; full CI, exact-wheel smoke, and matching GitHub/PyPI artifacts; see [release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.1) |
| 4 | `0.20.2` | Shipped | Register frontier models, OpenRouter DeepSeek routing, and fallback workflow budgets | Verified pricing for Gemini 3.8 Flash, Claude Fable 5.1/Mythos 5.1, and OpenRouter DeepSeek models; default OpenRouter model selection and catalog; global workflow budget fallback; full CI, exact-wheel smoke, and matching GitHub/PyPI artifacts; see [release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.2) |
| 5 | `0.20.3` | Shipped | Expand strict type checking, decouple near-limit modules, elevate unit test coverage, and refine persistent agent instructions | Seven core subpackages promoted to strict Pyright with zero errors/warnings (64.7% of codebase); anti-god file decompositions for commands and worker tasks keeping all files under 915 lines; combined coverage with branch measurement raised to 95.43%; full CI, exact-wheel smoke, and matching GitHub/PyPI artifacts |
| 6 | `0.20.4` | Shipped | Make site capture account for every URL it visits, and clear a critical dependency vulnerability | Typed per-URL capture receipts reaching the manifest, run summary, and status line; whole-seed budget and worker failures recorded rather than returned as an empty crawl; observed network quiescence in place of a fixed post-load wait; receipt URLs redacted at the persistence boundary; `anyio` security floor with clean `pip-audit`; full CI, exact-wheel smoke, and matching GitHub/PyPI artifacts |
| 7 | `0.20.5` | Shipped | Close current API, billing, and dependency security defects | Dated primary-source pricing and model audit; compatible SDK requests; routed price and ledger regressions; unchanged budget refusal, retries, and local transport boundaries; clean dependency audit; full CI, exact-wheel smoke, aligned skill archives, and matching GitHub/PyPI artifacts |
| 8 | `0.20.6` | Shipped | Repair first-run setup, exact preview replay, and bounded capture fallbacks | No-metered setup and bench refusal; shortlist replay; closed-deadline socket regression; bounded system-browser and static-HTTP fallbacks; full CI and published [maintenance release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.6) |
| 9 | `0.20.7` | Shipped | Correct evidence currency and origin, then resolve the requested provider, toolchain, and interface defects in issues #40 through #57 | Generation and zero-claim retirement; honest discovery/revision/freshness and verification coverage; exact citation origin; current provider billing and toolchain checks; accessible terminal and web behavior; local zero-dollar journey receipts; full CI and release artifacts; [execution plan](docs/design/open-issue-execution-2026-10-17.md) |
| 10 | `0.20.8` | Shipped | Refresh emSign-affected trust material and the optional Transformers advisories, and return snapshot-bound MCP evidence identity | Runtime certifi floor, uv 0.13.5, development pip floor, and the repaired publish action; transformers >=5.17 with the custom-generation non-use check; clean default and entailment-export audits; additive find/read evidence and expected-digest conflicts; full CI and published release artifacts |
| 11 | `0.20.9` | Shipped | Deliver security, repository, evidence integrity, and operator fixes | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.9), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/47252290946), and matching GitHub and PyPI artifacts. Expert review and judge calibration remain prerequisites for changed defaults and 1.0. |
| 12 | `0.20.10` | Shipped | Deliver provider-lifecycle cutovers, dependency and toolchain refreshes, Windows confined-read optimization, offline discussion/disclosure evaluation fixtures, and Pyright strictness expansion | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.10) and matching GitHub/PyPI artifacts: Gemini Argon/2.5, Claude retired/scheduled, and Grok Build catalog gates; refreshed `uv.lock`, `uv` 0.13.13, and SHA-pinned Actions; 12/16 subpackages centrally Pyright-strict; offline #67/#69/#71 fixtures |
| 13 | `0.20.11` | Shipped | Resolve discovery, verification, search, and concept defects (#100-#105, #107-#109), complete 16/16 central Pyright strict subpackages, cross 95% branch-only coverage, and tighten documentation | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.11), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/47923716108), and [3-OS UX evidence](docs/performance/user-experience-0.20.11.md): 9 issues closed (#100-#105, #107-#109); 16/16 subpackages Pyright-strict; 97.19% combined / 95.03% exact branch-arc coverage; matching GitHub and PyPI artifacts |
| 14 | `0.20.12` | Shipped | Publish 3-OS UX receipts, close HHEM calibration (#106), enforce 95% branch-only CI floor, promote 100% of `distill/` to Pyright strict, and resolve adversarial security, cost-policy, pipeline, and parse-boundary audit findings | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.12), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/47959027463), [HHEM receipt](docs/research/evidence/2026-12-07/entailment-calibration.json), and [audit receipt](docs/research/evidence/2026-12-07/security-and-bug-audit.md): #106 closed; blocking 95% branch-only CI floor (`95.06%` / `97.21%`); `strict = ["distill"]`; 27 security, cost-policy, pipeline, and parse-boundary fixes; matching GitHub and PyPI artifacts |
| 15 | `0.20.13` | Shipped | Redesign the local web desk (`distill view`) and standalone HTML export (`distill dashboard`) with BM25 search, multi-source confined readers, verification badges, and Appearance Studio | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.13), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/47970993468), and matching GitHub/PyPI artifacts: confined paper/site/site-page/report readers, whole-word BM25 `/search` + `/api/search` + `Ctrl+K` Command Palette, native `<dialog>` Appearance Studio, editorial reader controls, live Playwright zero-error smoke, refreshed screenshots, and `95.14%` exact branch-only (`15,603/16,400`) / `97.25%` combined coverage |
| 16 | `0.20.14` | Shipped | Refine the local web desk to a monochrome-first dark/light aesthetic and add the Evidence & Trust desk, Split View receipt inspector, and CLI/agent handoff controls | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.14), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/47983550571), and matching GitHub/PyPI artifacts: monochrome-first House Dark/Light palettes with zero WCAG repairs, `/evidence` audit desk (`g e`) + per-topic Trust Strip and Evidence tab (`$0` spend), side-by-side Split View (`S`) receipt inspector, Hero Quick Search, 4-card Jump Back In strip, 1-click `Copy path`, Command Palette quick actions, `?` Keyboard Shortcuts dialog, refreshed screenshots, and `95.15%` exact branch-only (`15,629/16,426`) / `97.26%` combined coverage |
| 17 | `0.20.15` | Shipped | Harden web desk accessibility, per-segment security confinement, direct-ingested corpus visibility, Split View flagged-claim triage, search origin filtering, and standalone export parity | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.15), [automated accessibility receipt](docs/performance/accessibility-review-0.20.15.md), and [web desk guide](docs/web-desk.md): direct `?split=1` flagged-claim triage, `[` / `]` sibling source paging, search `origin` filter + autoescaped `<mark>` highlights, `get_corpus_topics()` visibility across web routes, `{topic}`/`{channel}` path confinement + `nosniff`/`DENY` headers, WAI-ARIA 1.2 combobox + single-`<h1>` + live regions + mobile drawer + `@media print` + `forced-colors`, honest external-unknown cost display on `/` and `/costs`, `95.17%` exact branch-only (`15,680/16,476`) / `97.26%` combined coverage, exact-wheel smoke, and matching GitHub/PyPI artifacts |
| 18 | `0.20.16` | Shipped | Ship the MCP Skills extension on `mcp` 2.4.0 (#86), fix the VTT single-stream numeric caption regression and add multi-event visual grounding fixtures (#67), and land offline evaluation and profiling receipts (#127, #128, #129) plus Linux local-device journey receipts | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.16), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50875956135), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50877520909): `mcp>=2.4.0,<3` MCP Skills (#86 closed); single-stream WebVTT parser + multi-event grounding benchmark (#67); multi-hop withdrawal fixture (#128 closed); outline-first read path benchmark (#127 closed); end-to-end PDF intake profile ([`pdf-intake-profile-0.20.16.md`](docs/performance/pdf-intake-profile-0.20.16.md), #129 closed); Linux `$0` local journey receipt ([`local-journeys-0.20.16.md`](docs/performance/local-journeys-0.20.16.md)); `95.17%` exact branch-only (`15,774/16,574`) / `97.28%` combined coverage |
| 19 | `0.20.17` | Shipped | Close speaker-interest disclosure qualification (#69) with live `$0` local 5-family receipts, record live `$0` local PDF analysis + no-op repeat evidence, and tighten remaining JSON parse-at-boundary loaders | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.17), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50886653282), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50888062319), [live 5-family disclosure receipt](docs/performance/speaker-disclosure-eval-0.20.17.md): 5/5 families passing on `ollama/qwen3.6:27b` (`$0.0000`, 0 missed / 0 invented attributions, #69 closed); live `$0` local PDF analysis (`91.35s`) + `no-op` repeat (`0.25s`); `strict_json_loads` hardening across `agent_skills/`, `eval/discussion_discovery.py`, `library/insights.py`, and `commands/_json.py` |
| 20 | `0.20.18` | Shipped | Complete blinded local `$0` discussion-corpus stance evaluation (#71) and finish remaining `strict_json_loads` parse-at-boundary hardening across library, site ingestors, and CLI commands | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.18), [blinded stance eval receipt](docs/performance/discussion-stance-eval-0.20.18.md): 8/8 exact matches, 1.0000 precision/recall on `ollama/qwen3.6:27b` (`$0.0000`, #71 closed); `strict_json_loads` across `library/citations.py`, `ingestors/sites/batch.py`, `ingestors/sites/scraper.py`, `commands/_site_page_storage.py`, `commands/topic.py`, and `commands/watch.py` |
| 21 | `0.20.19` | Shipped | Add zero-dependency operator and agent ergonomics: global `DISTILL_LOCAL_THINK` fallback, opt-in lean MCP tool profile (`DISTILL_MCP_PROFILE=lean`), and cross-reference-aware section extraction (`extract_section_with_xrefs`) | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.19), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50893978152), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50895892368): `DISTILL_LOCAL_THINK` fallback (`distill/llm/local_reasoning.py`); `DISTILL_MCP_PROFILE=lean` (`distill/mcp/server.py`); `extract_section_with_xrefs` (`distill/pipeline/search.py`); zero new dependencies |
| 22 | `0.20.20` | Shipped | Upgrade isolated Chromium web capture to preserve structured Markdown (headings, lists, fenced code blocks, GFM tables) while suppressing nav/footer/aside chrome, add `doctor` local-thinking tip, and refresh `README.md` | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.20), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50907564348): structured Markdown + chrome-filtering DOM extraction (`distill/ingestors/sites/browser_extract.py`); `distill doctor` `DISTILL_LOCAL_THINK=false` tip; refreshed `README.md`; zero new dependencies |
| 23 | `0.20.21` | Shipped | Close MCP `CostPolicyError` refusal propagation across all write tools, eliminate remaining non-strict `json.loads` calls in `distill/commands/` and `_browser_worker.py`, and polish structured web Markdown edge cases | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.21), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50910784223), [security & bug-hunt receipt](docs/research/evidence/2026-12-21/security-and-bug-audit.md): `@write_tool` structured `cost_policy_refused` handling across all 6 MCP write-tool modules; zero non-strict `json.loads` in `distill/commands/`; 4-backtick fences, `<ol>` lists, and `<blockquote>` support in `browser_extract.py` |
| 24 | `0.20.22` | Shipped | Add cross-topic library-wide BM25 search (`search_all_topics`) and deterministic Living Evidence Matrix (`distill audit <topic|all> --matrix [--json]`, `$0` spend) | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.22), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50916120018): unified library-wide `search_all_topics()` in `distill/pipeline/search.py`; deterministic Living Evidence Matrix (`distill/pipeline/evidence_matrix.py`) wired into `distill audit --matrix [--json]`; zero new dependencies |
| 25 | `0.20.23` | Shipped | Wire cross-topic BM25 and cross-reference-aware section extraction into `distill ask`, unified-IDF web search, MCP `find_insights(topic="all")`, and `/api/evidence-matrix` | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.23), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50918454228), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50920280590): `distill ask --topic all` + xref-aware excerpts (`distill/pipeline/ask.py`); unified-IDF `/search` & `/api/search`; `find_insights(topic="all")`; `GET /api/evidence-matrix`; zero new dependencies |
| 26 | `0.20.24` | Shipped | Add quoted phrase boost and `-term`/`-"phrase"` exclusions to BM25 search, cross-reference-aware MCP `read_insight`, cross-topic MCP `ask(topic="all")`, and 1-click Evidence Matrix export in `/evidence` | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.24), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50939078097): phrase/exclusion query parser in `distill/pipeline/search.py`; `extract_section_with_xrefs` in `distill/mcp/tools/find.py`; `topic="all"` in `distill/mcp/tools/ask.py`; export buttons in `distill/web/templates/evidence.html`; zero new dependencies |
| 27 | `0.20.25` | Shipped | Add deterministic wiki-link citation backlink graph (`collect_backlinks` / `GET /api/backlinks`) and web search query-syntax hints | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.25), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50940534793), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50941774060): `BacklinkRef`, `collect_backlink_index()`, `collect_backlinks()` in `distill/library/links.py`; `GET /api/backlinks`; search syntax hints; zero new dependencies |
| 28 | `0.20.26` | Shipped | Surface "Cited By" backlinks in Web Desk source readers and add `cited_by_count` citation impact to the Living Evidence Matrix | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.26), [exact-commit CI](https://github.com/pueo-labs/distillr/actions/runs/50962979228), [publish run](https://github.com/pueo-labs/distillr/actions/runs/50964167522): `_backlinks.html` partial + `resolve_artifact_backlinks()` wired into paper, video, and site-page readers; `cited_by_count` column in `distill/pipeline/evidence_matrix.py`; zero new dependencies |
| 29 | `0.20.27` | Shipped | Add deterministic Citation Impact & Selective-Refresh Report (`distill/pipeline/impact.py`, `GET /api/impact`), record live `$0` local site and video journey receipts, fix unchanged-site repeat synthesis waste and v3 verify-sidecar parsing in Evidence Matrix, and publish freeze-readiness security audit | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.27), [`live-journeys-0.20.27.md`](docs/performance/live-journeys-0.20.27.md), and [`freeze-readiness-security-audit.md`](docs/research/evidence/2026-12-21/freeze-readiness-security-audit.md): `distill/pipeline/impact.py` + `GET /api/impact`; `strict_json_loads` in `mcp/tools/evidence.py` & `library/local_receipts.py`; site repeat no-op fix; v3 sidecar fix; zero new dependencies |
| 30 | `0.20.28` | Shipped | Complete the pre-1.0 read-path and MCP contract sweep (#144-#149): typed MCP envelopes and `isError`, Gemini 4 cache-write pricing from 2027-01-12, leaf-section BM25 excerpts in `ask`, offline retrieval benchmark with opt-in RRF query variants, arXiv HTML capture with PDF fallback and Crawl-delay pacing, `uv 0.14.0` pin sync, parser polish, and Phase 5 design notes | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.28) (PRs #150-#157): `mcp-v1.json` and `cli-v1.json` regenerated; `arxiv-html-survey.json` committed; full local and 3-OS CI gates green (`>=95.0%` branch-only coverage); Phase 5 notes committed; matching GitHub/PyPI release artifacts |
| 31 | `0.20.29` | Shipped | Live `$0` validation receipts for `0.20.28` (`docs/performance/live-validation-0.20.28.md`), `#142` parallel-reader trial and evidence projection (`docs/research/evidence/2026-12-22/parallel-reader-trial-142.md`), 6.7x single-pass multi-query BM25 search, Web Desk capture/answers reader and routing fix, CLI `ask` receipts, arXiv HTML chrome/parser fixes, docs sync, and branch-coverage fortification | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.29) (PRs #159-#164): exact-commit 3-OS CI green; live Linux wheel/stdio/arXiv HTML receipts committed; focused single-reader default retained per `#142` measurement; zero new dependencies |
| 32 | `0.20.30` | Shipped | Durable keyed MCP `generate_report` runs (`#85`), visual denominator reversal falsifier and opt-in local ASR segment timestamps (`#67`), provider catalog staleness (>30d) and upcoming pricing/retirement notices (`#78`), refreshed `uv.lock`, and offline Linux scale/replay receipt (`docs/performance/linux-scale-0.20.30.md`) | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.30) (PRs #166-#171): exact-commit 3-OS CI green; `mcp-v1.json` updated additively for `generate_report` (`lean` profile untouched); zero new dependencies; issues #67, #78, and #85 remain open for upstream/live gates |
| 33 | `0.20.31` | Shipped | MCP and CLI `ask` citation-section parity (`#181` closed via PRs #185 and #188), immutable GitHub `blob` and bounded `tree` evidence preservation (`#186`), opt-in owned local `llama.cpp` backend with admission receipt and offline fixture gate (`#187`), offline ask retrieval and 120-order position checks (`#176`, `#178`, `#179`, `#180`), MCP error/refusal history recording, offline withdrawal preservation, and `doctor` local next-step fix (`#174`) | [Release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.31) (PRs #174-#188): exact-commit 3-OS CI green (`97.41%` combined / `95.31%` separate branch-only coverage); zero new dependencies; `#181` closed; `#186` and `#187` remain open for live OpenAI math pilot and separately authorized physical-hardware proof |
| 34 | `1.0.0rc1` | Gated | Exercise the exact compatibility promise without adding product surface | Frozen covered contracts; migration note; regenerated snapshots and distributions; supported-platform install and workflow evidence; final adversarial review; only release-blocking fixes admitted |
| 35 | `1.0.0` | Gated | Publish the stability commitment | Every 1.0 gate below closed; release candidate evidence still valid for the final commit; signed/tagged artifacts, provenance, SBOM, changelog, compatibility statement, and installed-wheel smoke all agree |

The shipped rows name published release boundaries; publication receipts
live in the changelog and [releases](https://github.com/pueo-labs/distillr/releases).
`0.20.4` closed site-capture accounting and a critical TLS dependency defect.
`0.20.5` is inserted under the release-blocker rule for provider-specific
underpricing, SDK compatibility, and dependency security defects found in the
[October 6 API audit](docs/research/api-models-2026-10-06.md). The subsequent
`0.20.6` maintenance release repairs setup, shortlist replay,
and capture failures. Its [published notes](https://github.com/pueo-labs/distillr/releases/tag/v0.20.6)
record that scope. The remaining rows move down one place again, preserving
their outcomes and exit evidence. Model candidates are current;
default routes remain pinned until the `0.20.9` research-quality evaluation gate.

Published `0.20.7` corrects active-generation, discovery, revision, freshness
and derived-origin evidence, and closes issues #40 through #57. See the
[release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.7) and
[publication receipt](docs/research/evidence/2026-10-17/publication.json).
Published `0.20.8` refreshes the trust bundle and optional checker advisories,
and exposes snapshot-bound MCP evidence identity. See the
[release](https://github.com/pueo-labs/distillr/releases/tag/v0.20.8) and
[publication receipt](docs/research/evidence/2026-10-24/publication.json).
The published `0.20.9` maintenance release carries the structural evaluation
baseline while the expert-review gate remains open. A structural checker,
frozen cases, and an offline receipt now
exist. Retrieval and synthesis are scored separately. The Faros headline and
body are frozen anchors, with a contrasting source that really reports
probability. Correction, withdrawal, zero-claim, refused-extraction, and
no-meaningful-change variants are included. Semantic criteria are unreviewed.
Expert review was not performed, so discovery and synthesis defaults stay
unchanged. The expert-reviewed baseline keeps its place ahead of dependent
work. Issue #63 remains the offline recipe identity check only.

The [October 25 offline agent review](docs/design/research-desk-review-2026-10-25.md)
adds production paper-selection challenges and repairs misleading authored
correction examples. Late unmatched qualifications and repeated within-paper
recaps can leave primary evidence outside every selected prompt. Broader
context and sufficient multipass coverage are controls, not a quality win.
That offline assessment does not establish calibrated judge performance or a
live comparison. The release gate stays closed and defaults remain unchanged.

The [bounded local trial](docs/design/issues-61-67-local-trial-2026-10-25.md)
adds exact outputs and blinded agent judgments: four Faros faithfulness failures
under both thinking settings, twelve passing text examples, and no effective
thinking contrast for structured screening. Actual sampled-image transport
materializes a late frame but the model misreads its pixels; a malformed review
leaves the consumer artifact incomplete. ASR remains blocked. These failures
keep #61 and #67 open, the release gate closed, and defaults unchanged.

The [second repair trial](docs/design/issues-61-67-repair-trial-2026-10-25.md)
demonstrates actual captionless local ASR and shared-source audio/frame capture.
It also retains failed source extraction and a consumer review judging the
wrong object. General prompt and review repairs remain mechanically tested
but not live-qualified. Stable and prerelease publication are stopped until
the outcome is trustworthy; this does not advance the queued baseline row.

The [third trial and stopping point](docs/design/issues-61-67-third-trial-2026-10-26.md)
retain 29 actual attempts and $0.112788 reported API spending. Paired local
reasoning evidence supports a bounded inconclusive closeout for #61 after
verification and its acceptance comment. Independent video review leaves #67
open: captured duration must remain distinct from unknown semantic/upstream
coverage, and the latest metadata repair has not regenerated a qualified
consumer artifact. A targeted paper fixture was invalid, not evidence of
losing facts the model never received. Model tests are stopped at the user's
request at that stopping point. The later maintenance release shipped while
the semantic qualification work remained open.

The next bounded [paper-input evidence slice](docs/design/paper-input-evidence-2026-10-25.md)
repairs route/context metadata mismatches, refuses empty paper analysis rather
than completing from a lead chunk, and records actual response models and
supplied/omitted chunk identities in content-addressed receipts. This supports
inspection of the baseline's production selection counterexamples; it does
not change model defaults, selection policy or semantic acceptance.

### Execution waves

| Wave | State | Acceptance evidence |
| --- | --- | --- |
| Provider lifecycle, [#78](https://github.com/pueo-labs/distillr/issues/78) | Catalog current; default gate open | Dated Gemini Argon/2.5, Claude retirement/scheduled, and Grok Build gates are tested with historical pricing retained and December 6 verification dates. Promote defaults only after the evidence-quality comparison. |
| Operator qualification, `0.20.12` | In progress | Published hosted 3-OS `0.20.11` install, cold-start, artifact-size, and 1,000-source export receipts (`docs/performance/user-experience-0.20.11.md`, Windows OKF median 29.96 s vs 34.47 s in `0.20.9`), local CPU HHEM calibration receipt (#106), and offline 40-col/NO_COLOR/no-metered checks. Assistive-technology review and live paper, video, and site journeys remain before closing this gate. |
| Evidence quality and video, [#67](https://github.com/pueo-labs/distillr/issues/67) and [#69](https://github.com/pueo-labs/distillr/issues/69) | #69 qualified (`0.20.17`); #67 live eval open | Five-family live `$0` local Ollama (`qwen3.6:27b`) disclosure qualification passed 5/5 with 0 missed and 0 invented attributions ([`speaker-disclosure-eval-0.20.17.md`](docs/performance/speaker-disclosure-eval-0.20.17.md), closing #69). Single-stream VTT fix and TRACE-style multi-event grounding benchmark landed in `0.20.16`; separately authorized real-source/multimodal video qualification remains open for #67. |
| Discussion discovery, [#71](https://github.com/pueo-labs/distillr/issues/71) | Offline prototype & blinded eval complete (`0.20.18`) | Reproducible offline JSONL adapter, checkpoint/resume parity, and blinded local `$0` Ollama (`qwen3.6:27b`) stance evaluation ([`discussion-stance-eval-0.20.18.md`](docs/performance/discussion-stance-eval-0.20.18.md): 8/8 exact matches, 1.0000 precision/recall) are complete. Any real-world external discussion import stays gated on source licensing and retention review. |
| MCP Tasks and Skills, [#85](https://github.com/pueo-labs/distillr/issues/85) and [#86](https://github.com/pueo-labs/distillr/issues/86) | #86 shipped (`0.20.16`); #85 awaiting standalone Tasks extension | `mcp` 2.4.0 shipped the built-in `Skills` extension (SEP-2640) and removed experimental Tasks from the core SDK. `distill-mcp` now serves `skill://distill-corpus/...` with verified SHA-256 digests and fail-closed tamper refusal (#86). Phase 3 Tasks (#85) stays staged and unadvertised until a stable standalone Python Tasks extension ships. |
| Hardening and freeze, `0.20.12` through `1.0.0` | In progress | 100% of `distill/` (`strict = ["distill"]`) is centrally Pyright-strict with zero errors/warnings, and CI enforces both >= 95% combined and >= 95.0% branch-only coverage (`95.23%` branch-only, `97.19%` combined). Parse-at-boundary audit, freeze-time security receipt, compatibility rehearsal, and release provenance remain before 1.0. |
| Evidence fidelity and owned local llama.cpp, [#181](https://github.com/pueo-labs/distillr/issues/181), [#186](https://github.com/pueo-labs/distillr/issues/186), [#187](https://github.com/pueo-labs/distillr/issues/187) | Offline fixture qualification complete; #187 live hardware gate open | Real-corpus CLI and lean/full MCP v2 `citation_sections` parity including refusals (#181); immutable GitHub `blob` capture and bounded non-recursive `tree` previews without README downgrade (#186); opt-in owned `llamacpp` provider with admission receipt, digest/process/probe checks, single-slot and fallback guards, and full offline fixture gate (#187). Live held-out proof on physical hardware for #187 remains a separate authorized gate before any default promotion. |

Each wave ends with its evidence recorded and CI passing on the merged main
commit. The [evidence plan](docs/design/research-desk-next-waves.md) defines
the qualification details. Release when the applicable versioned exit
evidence is complete.

The same integrity slice archives prior paper captures, gates current insight
reads on source/evidence bindings, and reuses sidecar-first verified publication
under one paper lock. Failed replacements preserve history and cannot present
old analysis as current. Complete semantic correction and selective revision
remain outside this slice.

Issue #67's first slice is recorded here and is not a release row. Caption
cues keep their times in a sidecar and the insight records coverage. The
analysis prompt stays the plain transcript. A separate local frame manifest
can qualify one synthetic visual answer, including a missing frame, an
unreadable frame, a blind interval, a repeated slide, disagreement, and
cancellation. Real-source qualification and a video-model route stay
separately authorized.

The October 17 operator request expands `0.20.7` before implementation to
resolve all 18 open issues, followed by another bug hunt, local zero-dollar
validation, and publication after exact-commit CI. The
[dependency-ordered plan](docs/design/open-issue-execution-2026-10-17.md) retains
the active-generation obligations and separates this evidence from the broader
evaluation, cross-platform journey, and freeze-time gates below.

### How the plan stays current

The private editorial extension was explicitly requested on September 9, 2026
as an independent scope exception, followed by an explicit publication request.
Release `0.20.0` advances that independent consumer. The September 13
[review](docs/research/roadmap-review-2026-09-13.md) found a localhost
cloud-routing billing gap and confirmed current interoperability requirements.
The requested maintenance release uses `0.20.1`; unfinished trust, evaluation,
operator and security work retains its order in `0.20.7` through `0.20.11`.
It does not change default discovery, synthesis or source-versus-derived truth.
The same request also includes an optional
[standalone editorial skill](docs/portable-editorial-skill.md), versioned
independently at `0.1.0`. Its packages ship with this release; client-account
installation and end-to-end host trials remain outstanding validation.

Every implementation change assigned to this sequence updates the plan as part
of the same change:

1. At slice start, name the target version, outcome, contract impact, fixtures,
   and exit evidence. Add or update a design document when the work changes an
   architectural boundary.
2. While work lands, update the active row and detailed backlog with evidence
   links, update `Unreleased`, and update every affected user document,
   configuration example, schema snapshot, and operator command.
3. Before release, bump the package and generated distribution versions,
   regenerate owned outputs, run the complete quality and security gates, build
   the distributions, install the exact wheel, and verify the documented first
   run and recovery paths.
4. After release, move shipped narrative to the changelog, mark the row complete
   with durable evidence links, promote the next row to active, and recheck that
   later rows still follow the correct dependency order.
5. If work is blocked, record the missing evidence or external dependency. Do
   not replace evidence with a delivery estimate.

## Workstream outcomes

The versioned sequence above controls execution. These workstreams explain the
product outcome each release advances.

| Target | Outcome | Exit evidence |
|---|---|---|
| `0.20.4` | A site crawl accounts for every URL it visits, and no dependency carries a known vulnerability | Per-URL capture receipts in the manifest, summary, and status line; observed readiness in place of a fixed wait; clean `pip-audit`; full CI |
| `0.20.7` | Removed or rewritten assertions do not survive a successful refresh, and corpus-derived answers never become apparent independent evidence | Generation and zero-claim retirement tests, origin-preservation tests, legacy compatibility, and full CI |
| `0.20.8` | Known vulnerable trust material and optional checker releases are out of the locked environments, and MCP reads can be bound to the snapshot that was searched | Clean default and entailment-export audits, non-use of the unpatched loaders, and expected-digest conflict tests |
| `0.20.9` | Product work is judged on source selection, redundancy, disagreement, meaningful change, navigation, and stopping rather than source volume | Representative mature, fast-moving, and contested-field fixtures with per-case findings |
| `0.20.10` | Hosted-runner variance is characterized and install, cold start, export, and live reference journeys are measured | Published, hash-bound receipts and an advisory policy |
| `0.20.10` | A representative user can install, preview, ingest, audit, and recover without hidden state or unclear spend | Cross-platform journey evidence, accessibility checks, and professional docs |
| `0.20.11` | No credential persistence, unsafe paths, partial metadata publication, or silent malformed-input fallback | Focused regression tests, full CI, release notes, and a freeze-time adversarial receipt |
| `0.20.11` | External values are parsed once into strict domain types before core logic sees them | Pyright coverage, boundary tests, and no reduction in branch coverage |
| `1.0.0rc1` | Covered CLI, MCP, artifact, configuration, and state snapshots remain stable | Drift-gated snapshots, migration evidence, and the published compatibility policy |

Feature work and hardening releases remain interleaved. A hardening release adds
no product surface unless a fix requires a narrow contract correction. Every
release clears the same quality and supply-chain gates.

## Web capture fidelity

Websites are the source type where capture quality varies most, and a site page
is the only source Distill reads through a live browser. Distill already renders
JavaScript: site ingest drives headless Chromium inside a bounded child worker,
behind a pinned proxy, with service workers blocked, a per-navigation request
budget, and extraction confined to an isolated Chromium world. That boundary is
deliberate and constrains every capture improvement.

`0.20.4` closed the honesty half. Every URL a crawl visits now leaves either a
page or a typed receipt naming why it did not become one, and receipt URLs are
reduced to the same scheme, host, and path view as every other stored URL.
Readiness is now observed network quiescence under a ceiling rather than a fixed
post-load wait, so a hydrating single-page app is no longer captured half-built.

`0.20.20` closed the structural Markdown half inside the existing isolated
Chromium worker (`distill/ingestors/sites/browser_extract.py`): headings
(`#`..`######`), list items (`- `), language-tagged fenced code blocks, and
GFM pipe tables now survive into the corpus while `<nav>`, `<footer>`, and
`<aside>` chrome are excluded from body text (with fallback when a page has
only chrome text and without dropping crawl links). What remains is goal-aware
frontier ordering in place of the hand-tuned path score.

That work stays inside the existing browser boundary, with no second scraping
framework in the dependency graph. Techniques published by projects such as
Crawl4AI, Crawlee, and Stagehand are studied as prior art and reimplemented
where they fit this charter. Their density-threshold content scoring and their
anti-detection tooling are declined, for the reasons recorded with the items.
The itemized plan is in
[`docs/roadmap.md`](docs/roadmap.md#5-finish-website-productization).

## Competitive landscape (August 2026)

Plain Markdown and agent-readable files are now common. Distill should not try
to win as a generic wiki editor, memory layer, graph UI, or hosted notebook.
Its differentiated work is the acquisition and trust pipeline: goal-aware
multi-source discovery, source-specific capture, receipt-bound verification,
contradiction surfacing, and a portable corpus that compounds across runs.

The supporting primary-source review, competitor table, and positioning
implications live in
[`docs/research/roadmap-review-2026-08-20.md`](docs/research/roadmap-review-2026-08-20.md).
Product-facing comparisons live in
[`docs/positioning.md`](docs/positioning.md).

## Milestones at a glance

- **0.1 through 0.19 shipped.** Distill now covers eight source types,
  verification, synthesis, audit, cited questions, profiles, no-metered routing,
  MCP 2026-07-28 compatibility, Agent Skills, Agent Plugins packaging, and OKF
  v0.2 export. Per-release details are in the
  [`changelog`](docs/CHANGELOG.md).
- **0.20.0.** Private editorial workflows and the standalone perspective skill
  ship as optional consumers of current evidence.
- **0.20.1.** Maintenance closes local-inference billing and interoperability
  blockers and adds bounded query-API pacing.
- **0.20.2.** Register frontier models, OpenRouter DeepSeek routing, and
  fallback workflow budgets.
- **0.20.3.** Expand strict Pyright checking across seven subpackages, decouple
  near-limit modules into focused units, elevate branch coverage, and refine
  persistent agentic instructions.
- **0.20.4 through 0.20.11.** Follow the versioned sequence above: capture and API maintenance, evidence
  correctness, research-desk evaluation, operator and
  performance evidence, then strict-boundary and security closure.
- **1.0.0rc1.** Freeze and exercise the exact compatibility promise. Only
  release-blocking corrections enter after this point.
- **1.0.0.** Publish only when every evidence gate below is closed. Version 1.0
  is a compatibility promise, not a feature-count target or calendar date.

The dependency-ordered operational plan is
[`docs/design/path-to-1.0.md`](docs/design/path-to-1.0.md). The longer version
architecture is
[`docs/design/version-architecture.md`](docs/design/version-architecture.md).

## 1.0.0 - Stability commitment + quality bar

Distill can release 1.0 when every required promise is supported by durable
evidence. Covered interfaces are freeze-ready today, but the complete release
gate is not yet closed.

| Gate | Status | Evidence or remaining work |
|---|---|---|
| Covered contract snapshots and compatibility policy | Complete | [`docs/contracts/COMPATIBILITY.md`](docs/contracts/COMPATIBILITY.md) and drift-gated snapshots |
| Combined coverage at or above 95 percent with branch measurement enabled | Complete | Blocking Linux test matrix; `0.20.11` Linux Python 3.15 CI reaches 97.19% combined |
| Branch-only coverage at or above 95 percent | Complete | `0.20.11` Linux Python 3.15 CI reaches 95.23% branch-only (`15,506/16,282`), enforced on every PR/push via `scripts/check_branch_coverage.py --min-branch-pct 95.0` |
| Expert-reviewed research-desk evaluation baseline | Pending | [Offline limitation and decision checks](docs/performance/ask-retrieval-147.md) cover retrieval availability only. The [long-document study](docs/performance/ask-excerpts-145.md) found nine additional passages in 20 receipts. Check the three misses before changing section weights. The [order experiment](docs/performance/ask-retrieval-147.md#a-larger-screen-for-adjacent-receipts) covers adjacent triples with scripted outcomes only. Separate retrieval and synthesis results, judge calibration, correction/disagreement episode, and explicit disposition of failures; see the [execution plan](docs/design/path-to-1.0.md#e-research-quality-baseline-next) |
| Ruff, Pyright, import contracts, Bandit, pip-audit, build, and supported Python matrix | Complete | Blocking CI on `main` |
| Cross-platform deterministic correctness | Complete | Linux, macOS, and Windows receipts with matching deterministic results |
| Comparable hosted-runner history | Complete | Five paired Linux and macOS runs in the [`0.19.70 history`](docs/performance/comparable-history-0.19.70.md) |
| Install, artifact-size, cold-start, and export evidence | Complete | Three-OS hosted receipts published in [`docs/performance/user-experience-0.20.11.md`](docs/performance/user-experience-0.20.11.md) (`run 47924547855`) |
| Live paper, video, and site journeys | Complete (local `$0`) | Live `$0` local Ollama (`qwen3.6:27b`) receipts published for PDF/paper (`0.20.17`), site capture+synthesis+no-op repeat (`0.20.27`), and video capture+analysis+no-op repeat (`0.20.27`) in [`docs/performance/live-journeys-0.20.27.md`](docs/performance/live-journeys-0.20.27.md); cloud-route live receipts remain optional when paid spend is authorized |
| Strict typing and parse-at-boundary ratchets | Complete | 100% of `distill/` (`strict = ["distill"]`) centrally Pyright-strict with zero errors/warnings; `strict_json_loads` parse-at-boundary sweeps completed across `0.20.12`, `0.20.17`, `0.20.18`, `0.20.21`, and `0.20.27` without weakening gates |
| Operator presentation and accessibility | Partial | Automated Chromium AT/ARIA/keyboard/mobile/print review recorded in [`docs/performance/accessibility-review-0.20.15.md`](docs/performance/accessibility-review-0.20.15.md); manual NVDA/VoiceOver screen-reader review and live onboarding walkthrough remain |
| Freeze-time security receipt | Partial (`0.20.27` audited) | Pre-freeze audit of `0.20.16-0.20.27` surfaces completed with 0 open medium+ findings in [`docs/research/evidence/2026-12-21/freeze-readiness-security-audit.md`](docs/research/evidence/2026-12-21/freeze-readiness-security-audit.md); re-confirm at `1.0.0rc1` freeze |

Timing from public hosted runners remains advisory. Correctness, evidence
integrity, security properties, and contract drift are blocking. The performance
policy and raw receipts are published in
[`docs/performance/comparable-history-0.19.70.md`](docs/performance/comparable-history-0.19.70.md).

## Target package layout (1.0)

The current package boundaries are the reference shape. Large modules continue
to decompose behind stable CLI, MCP, library, and file contracts. A package
reorganization is not itself a 1.0 goal, and no native-language component is
admitted without a measured whole-workflow benefit and a maintained Python
fallback. See [`docs/architecture.md`](docs/architecture.md),
[`docs/design/logic-decomposition.md`](docs/design/logic-decomposition.md), and
[`docs/design/performance-and-language-admission.md`](docs/design/performance-and-language-admission.md).

## Security posture

Distill is a single-user local CLI and MCP server that consumes untrusted public
content and model APIs. Its primary assets are provider credentials and corpus
integrity. Its practical attack surface is URL fetching, local path handling,
untrusted content crossing model boundaries, child processes, durable state,
MCP capabilities, and supply-chain inputs.

Security work therefore focuses on SSRF and redirect safety, bounded reads and
writes, credential-free persistence and diagnostics, prompt-injection framing,
HTML sanitization, trusted executable resolution, child-environment scrubbing,
atomic publication, spend refusal, and exact receipt checks. The maintained
threat model and disclosure process are in
[`docs/SECURITY.md`](docs/SECURITY.md).

## Engineering standards: adopted, adapted, declined

Adopted and blocking:

- A committed `uv.lock` and frozen CI environments.
- Ruff checks and formatting, Pyright, import-linter, Bandit, pip-audit, build
  verification, and tests across Python 3.12 through 3.15.
- At least 95 percent branch coverage, with the floor ratcheted upward only.
- SHA-pinned GitHub Actions, release provenance, and SBOM generation.
- Atomic durable writes and strict JSON at publication boundaries.
- Property, contract, mutation, fault-injection, and frozen-replay tests where
  they provide evidence for deterministic behavior.

Adapted:

- Performance timing is advisory until host variance and production-shaped
  evidence justify a stronger promise.
- Model evaluation gates semantic behavior; deterministic tests gate structure,
  safety, and exact controlled fixtures.
- Derived indexes may exist only as disposable accelerators under `.distill/`.

Declined:

- Quality gates based on surface-form heuristics.
- A second web-scraping, crawler, or browser-automation framework in the
  dependency graph. Distill already ships Playwright, and capture improvements
  are implemented against it.
- Live network or provider timing as a pull-request gate.
- Uncalibrated providers in the default route ladder.
- A native rewrite without a measured, bounded seam.

Contributor setup and exact local commands are in
[`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md).

## Looking beyond 1.0

Post-1.0 product work can turn the stable corpus into a stronger research desk:
inquiry maps in discovery preview, source-role and expected-contribution
judgments, portfolio-level selection, one contribution envelope across source
families, a field model over all current evidence, meaningful change briefs,
selective refresh, and reading paths through existing query and report
surfaces.

Enabling work can include plan-quota adapters after billing proof, richer route
orchestration after eval graduation, optional MCP Tasks support after official
SDK support, semantic alias proposals, additional scientific discovery sources,
and explicitly versioned plugin boundaries. These remain behind the same cost,
verification, research-value, and compatibility rules.

## Intentionally not in scope

- A proprietary editor, mobile app, hosted SaaS, or multi-user auth layer.
- A database of record or general-purpose vector-store product.
- Real-time collaboration or sync. Plain files and existing sync tools own it.
- Paywall, login-wall, or anti-bot circumvention. Stealth browser drivers,
  fingerprint spoofing, and challenge solvers are declined on two grounds: they
  invert the hardened browser boundary the whole site path depends on, and a
  corpus is only trustworthy when a page Distill could not read is recorded as
  unread. The answer to a blocked page is an honest capture receipt, not
  evasion.
- An autonomous scheduler or unbounded agent fleet inside Distill.
- A mode that lowers corpus fidelity to reduce cost.
- Uncalibrated cloud providers enabled by default.

These exclusions can be revisited only when the constraint behind them changes.

## Full backlog

The detailed backlog, partial work, and area ownership live in
[`docs/roadmap.md`](docs/roadmap.md). Shipped items move to the
[`changelog`](docs/CHANGELOG.md) so the roadmap stays focused on forward work.
