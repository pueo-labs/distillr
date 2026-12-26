# Distill

[![CI](https://github.com/pueo-labs/distillr/actions/workflows/ci.yml/badge.svg)](https://github.com/pueo-labs/distillr/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/distillr.svg)](https://pypi.org/project/distillr/)
[![Python](https://img.shields.io/pypi/pyversions/distillr.svg)](https://pypi.org/project/distillr/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)

> Distill turns a research goal into dependable understanding backed by a
> persistent, verifiable body of evidence. It discovers papers, talks, and
> operator-trusted sites, captures supplied repos, podcasts, feeds, posts, and
> local files, analyzes them with source receipts, verifies claims before
> write, and compiles an inspectable plain-Markdown corpus.

*PyPI package [`distillr`](https://pypi.org/project/distillr/); CLI is
`distill` (plus `distill-mcp` for MCP clients).*

## One question is the default

Preview sources, ingest the reviewed shortlist, and synthesize a reading
document (`distill --help` prints the same path):

```bash
distill discover "your question" --topic my-question --preview
distill discover --from-preview <id> --topic my-question --yes
distill synthesize --topic my-question \
  --context "Answer the question. Name what the sources do not settle." \
  --name my-question
```

- `--preview` writes a saved shortlist and prints its id without ingesting.
- `--from-preview` ingests that exact shortlist.
- `synthesize` reads the local corpus in one model call and writes both
  `output/synthesis-my-question.md` (with bracketed inline citations back to
  captured sources) and `output/synthesis-my-question.docx` (a reading copy
  with superscript numbered references and deduplicated source list).

Re-render any existing Markdown synthesis to DOCX with zero model calls:

```bash
distill document output/synthesis-my-question.md --title "My question"
```

## Quickstart (local, $0 direct API spend)

1. Install [Ollama](https://ollama.com/download), set `OLLAMA_NO_CLOUD=1` in
   the **daemon's** environment, restart it, and pull a local model (for
   example `ollama pull gemma4:e2b`). See
   [platform setup](docs/install.md#local-models-ollama--lm-studio).
2. Install the CLI: `uv tool install distillr`.
3. Configure and verify a local route:
   `distill --cost-mode no-metered init`, then
   `distill --cost-mode no-metered doctor`.
4. Measure local throughput once so previews estimate wall-clock time:
   `distill --cost-mode no-metered bench`.
5. Preview a bounded arXiv shortlist without ingesting:

```bash
distill --cost-mode no-metered papers "temporal knowledge graph" --topic tkg --limit 5 --preview
```

What to expect:

- Proven on-device routes have `$0.00` direct API spend; wall-clock time is the
  budget. Loopback alone is not billing proof: `no-metered` fails closed when
  billing status is ambiguous. On slower shared-memory or CPU hardware with a
  local thinking model, set `DISTILL_LOCAL_THINK=false` to skip extended
  reasoning tokens.
- Default write-time verification checks numeric claims against source
  receipts. Prose entailment checking is opt-in via the
  [local CPU checker extra](docs/install.md#cpu-only-prose-verification).
- Failed searches and revised papers stay visible; automatic revision
  publication is held for review.

![distill papers CLI demo with synthetic paper titles, progress lines, cost summary, and Markdown corpus artifacts](docs/assets/cli-papers-demo.png)

*Illustrative demo (synthetic titles and paths). Real runs fetch current
sources, estimate spend before calling a model, and record actual cost and
duration per run.*

## Routing and cost control

| Mode | Routes | Controls |
|---|---|---|
| `no-metered` | Proven local Ollama (`OLLAMA_NO_CLOUD=1`) or LM Studio | Refuses API-billed or ambiguous routes before prompt transmission |
| `paid-ok` | Configured direct cloud routes (xAI, Gemini) | Pre-run cost estimate, per-workflow dollar caps, ledgered actual spend |
| Opt-in metered | Anthropic, OpenRouter (explicit `author/model`, ZDR default) | Never auto-selected by default research commands; blocked by `no-metered` |

Replay a reviewed shortlist or analyze independent papers with bounded workers
when API spend is authorized:

```bash
distill --cost-mode paid-ok papers --from-shortlist <id> --topic tkg
distill --cost-mode paid-ok papers "temporal knowledge graph" --topic tkg --limit 20 --workers 3
```

Discovery, artifact writes, verification, synthesis, and report sections stay
serialized. Hard dollar budgets cover all registered token-priced calls and
refuse unbounded agents (such as Gemini Deep Research) before remote setup.
Full provider setup and pricing policy: [`docs/install.md`](docs/install.md)
and [`docs/cost.md`](docs/cost.md).

## What you get

One local `library/` of plain Markdown: no database and no cloud lock-in. Every
source follows the same pipeline (`capture -> analyze -> verify -> synthesize`)
with a write-time verification gate:

| Source | Entry point |
|---|---|
| YouTube | `distill latest`, `distill video`, `distill discover` |
| Websites | `distill site`, `distill site-batch` |
| arXiv | `distill papers` |
| X, repos, podcasts, newsletters, local files | `distill ingest <url-or-path>` |

On top of the same corpus:

- `distill ask`: whole-word BM25 corpus search (single-topic or cross-topic
  `--topic all`, with `"exact phrase"` boosts, `-term` exclusions, and opt-in
  `--query` variants fused via RRF), leaf-section BM25 excerpts with
  cross-references for long sources, and cited answers recording
  `citation_sections`, `retrieval_queries`, and explicit source-vs-synthesis
  origin labels. See [offline retrieval evidence](docs/performance/ask-retrieval-147.md) for per-question gains, losses and missing sources.
- Papers: arXiv HTML capture (`source_capture: full_html`) preserving sections,
  tables, references, and `<!-- anchor: ... -->` paragraph markers, with the
  PDF pipeline as fallback.
- `distill audit` and `distill health`: free trust reports, deterministic
  Living Evidence Matrix (`distill audit <topic|all> --matrix [--json]`),
  verification coverage, and credal bounds separating confirmed disagreement
  from neutral-only mentions.
- `distill report`: corpus-first sequential research reports, plus explicit
  accordion and Deep Research profiles.
- `distill view` / `distill dashboard`: local read-only web desk and standalone
  HTML export with monochrome-first House Dark/Light defaults (plus 10 more
  built-in and user TOML palettes), instant BM25 search (`Ctrl+K` / `/`) with
  `source` vs `derived` origin filtering, Evidence & Trust audit desk (`g e`)
  deep-linking flagged claims directly into side-by-side Split View (`S`),
  sequential source triage (`[` / `]`), Focus Mode (`F`), mobile slide-over
  drawer, editorial print stylesheet, and 1-click path/CLI copy for agents.
  See [`docs/web-desk.md`](docs/web-desk.md) and [`docs/themes.md`](docs/themes.md).
- Agent & catalog interoperability: MCP server (`distill-mcp`) with built-in
  MCP Skills (`io.modelcontextprotocol/skills`, SEP-2640) serving the verified
  `distill-corpus` bundle over `skill://` resources, opt-in lean tool profile
  (`DISTILL_MCP_PROFILE=lean`), canonical Agent Skill +
  [Agent Plugins 1.0.0](https://agent-plugins.org/specification) portable
  package, and
  [OKF v0.2](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)
  export (`distill export <topic> --format okf`). Native `library/` files
  remain the source of truth. See
  [`docs/interoperability.md`](docs/interoperability.md) and
  [`docs/mcp.md`](docs/mcp.md).

![Distill web desk in House Dark theme showing bento corpus overview, navigation, and library topics](docs/assets/themes/house-dark.png)

*Local web desk in House Dark (one of 12 built-in palettes; exported dashboards
use the same tokens and styles). See [`docs/web-desk.md`](docs/web-desk.md) for
workflows, shortcuts, security, and accessibility, and
[`docs/themes.md`](docs/themes.md) for House Light, Appearance Studio, the split
reader, and the Evidence & Trust desk.*

## Private editorial workflow (opt-in)

`distill editorial` develops blog ideas from current publisher sources, plans
an argument, drafts, rewrites, checks evidence and voice, and exports Markdown
and DOCX using a Git-ignored private perspective file:

```bash
distill editorial init
distill editorial preview
distill editorial run
```

Runs default to a local model; opt-in OpenRouter routes enforce persistent
per-run and weekly spend reservations with a non-Anthropic rewrite pass. A
standalone portable skill package is also available for agent hosts. Details:
[`docs/editorial.md`](docs/editorial.md) and
[`docs/portable-editorial-skill.md`](docs/portable-editorial-skill.md).

## Evidence discipline

Distill keeps source identity, dates, extraction, and interpretation distinct,
preserves material qualifications and unresolved disagreement, and surfaces
collection limits. Complete selective revision and correction handling remain
planned post-1.0 work anchored by the
[two-source correction episode](docs/design/research-desk-doctrine.md#correction-and-disagreement-episode).
See [`docs/design/research-desk-doctrine.md`](docs/design/research-desk-doctrine.md),
[`docs/outputs.md`](docs/outputs.md), and
[`docs/positioning.md`](docs/positioning.md).

## Docs

| Doc | For |
|---|---|
| [`docs/README.md`](docs/README.md) | Full documentation index |
| [`docs/usage.md`](docs/usage.md) | Commands, flags, and recipes |
| [`docs/install.md`](docs/install.md) | Install, providers, local models, CPU prose checker |
| [`docs/cost.md`](docs/cost.md) | Cost modes, budgets, and ledger policy |
| [`docs/outputs.md`](docs/outputs.md) | Artifact layout and sidecars |
| [`docs/web-desk.md`](docs/web-desk.md) | Local web desk (`distill view`), shortcuts, Split View, Evidence desk, and security |
| [`docs/themes.md`](docs/themes.md) | Web desk appearance and custom TOML themes |
| [`docs/mcp.md`](docs/mcp.md) | MCP tools and agent workflows |
| [`docs/editorial.md`](docs/editorial.md) | Opt-in private editorial workflow |
| [`docs/interoperability.md`](docs/interoperability.md) | Agent Plugins 1.0.0 and OKF v0.2 baselines |
| [`docs/architecture.md`](docs/architecture.md) | Data flow, layers, and routing |
| [`docs/invariants.md`](docs/invariants.md) | Design charter |
| [`docs/positioning.md`](docs/positioning.md) | How Distill differs from Deep Research, notebooks, and wikis |
| [`docs/SECURITY.md`](docs/SECURITY.md) | Threat model, trust boundaries, and disclosure |
| [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) | Developer setup and quality gates |
| [`docs/CHANGELOG.md`](docs/CHANGELOG.md) | Release history |
| [`ROADMAP.md`](ROADMAP.md) | Versioned next steps and 1.0 exit gates |

## Status

Active beta. Every change clears the release gate: Ruff, central Pyright
`strict` across 100% of `distill/` (zero errors/warnings), import-linter
contracts, Bandit, pip-audit, blocking >= 95% combined and >= 95.0%
branch-only coverage in CI, the Python 3.12-3.15 matrix, macOS/Windows smoke,
and build provenance. Covered v1 contract snapshots are freeze-ready under the
published compatibility policy; pin versions if you integrate on uncovered
pre-1.0 surfaces.

Version 1.0 is a stability commitment gated on durable evidence rather than a
calendar date. Remaining 1.0 exit gates (expert-reviewed research-quality
baseline, cross-platform journey receipts, accessibility review, and
freeze-time security receipt) are tracked in
[`ROADMAP.md`](ROADMAP.md#100---stability-commitment--quality-bar).

## License

Apache 2.0. See [`LICENSE`](LICENSE).
