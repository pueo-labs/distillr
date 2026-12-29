# MCP server

Distill exposes its corpus and a subset of its commands as an [MCP](https://modelcontextprotocol.io) (Model Context Protocol) server, so AI assistants and agent systems can query the library and trigger common operations directly.

In a multi-agent workflow, Distill can handle the research-and-corpus-building role: other agents (strategists, architects, writers) query `distill://...` resources or call MCP tools to get grounded, structured intelligence without duplicating the ingestion work.

## Three agent paths

1. **MCP (structured queries)** - this document. Claude Desktop / Claude Code
   config below; use `DISTILL_MCP_READ_ONLY=1` for agent-facing deployments so
   spend and ingest tools refuse, and optionally `DISTILL_MCP_PROFILE=lean` to
   expose only the 8 core read/search/ask/audit tools alongside the MCP Skills
   extension (`skill://distill-corpus/SKILL.md`) for lower static tool-schema
   context overhead.
2. **Filesystem (the corpus is the interface)** - plain Markdown under
   `library/topics/<topic>/` with stable names, YAML frontmatter, and generated
   `CLAUDE.md` / `AGENTS.md` orientation files. See
   [outputs.md](outputs.md) and
   [usage.md](usage.md#agent-orientation-claudemd-and-agentsmd).
3. **Active host session (bounded deferred work)** - `distill worker` claim /
   submit handoff for already-active agent sessions. See
   [usage.md](usage.md#active-host-session-workers).

The packaged **Agent Skill** at [`skills/distill-corpus/`](../skills/distill-corpus/)
covers receipt-backed reading, safe curation, and worker procedure. Hosts that
support the MCP Skills extension (`io.modelcontextprotocol/skills`, SEP-2640)
can load `skill://distill-corpus/SKILL.md` directly from `distill-mcp` with
verified SHA-256 digests; hosts without that extension can use `distill skill
install`. Install and lifecycle commands:
[usage.md](usage.md#agent-skill-lifecycle). Distribution and host-specific
install lines:
[agent-skill-distribution.md](design/agent-skill-distribution.md).
The strict portable Agent Plugins 1.0.0 package is deliberately skill-only. It
does not auto-register this MCP server, because plugin installation alone must
not widen write or spend authority. Exact standards boundaries:
[interoperability.md](interoperability.md).

## Installation

The MCP server installs alongside the CLI. After `pip install distillr`, the `distill-mcp` command is available as a stdio transport.

## Claude Desktop / Claude Code

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "distill": {
      "command": "distill-mcp"
    }
  }
}
```

Then ask Claude things like:

- *"What are today's top items from my deals-channel watch?"*
- *"Get me current on Microsoft Fabric - what changed this week?"*
- *"Research Kubernetes cost optimization from YouTube."*

## Tools

27 tools, grouped by role. Set `DISTILL_MCP_READ_ONLY=1` to serve only the read
surface. Every spend, ingest, or mutation tool then refuses with a clear
message. This is the recommended agent-facing deployment posture.

Read-only mode protects the corpus and blocks spending. Tool calls can still
append local timing records under `library/.distill/phase_telemetry.jsonl`
and create a lock file. The phase log contains operational fields only.
Compare source files separately when checking evidence integrity.

On main, `distill --json costs` reports returned MCP errors and refusals
in the command outcome. Specific gate outcomes such as `budget_exceeded`
take precedence. Earlier rows are unchanged. A successful command can
still return `empty` or `degraded`. Use the tool response to judge whether
the requested section was delivered.

Every tool returns a typed subclass of `MCPToolEnvelope` (with `MCPWriteToolEnvelope`
adding `refusal` on write-side tools) so MCP publishes a per-tool Draft 2020-12
`outputSchema`, emits matching `structuredContent`, and mirrors the serialized
JSON in `content[0].text` for legacy `2025-11-25` clients. No tool returns raw
plain text.

Top-level envelope fields:

- `outcome`: closed 5-value enum (`ok`, `empty`, `refused`, `degraded`, `error`).
- `reason`: specific machine-readable literal (preserving legacy status names).
- `retryable`: whether retrying the call may succeed (`true` for transient errors and digest conflicts).
- `requires_approval`: whether operator action or explicit authorization is required (`read_only`, `budget_exceeded`, `domain_not_allowed`, `authorization_required`, cost-policy refusals).
- `error` / `message`: human-readable detail when applicable.
- `refusal` (write tools only): structured `action`, `phase`, `run_id`, `telemetry_path`, `cost_policy_refused`, `limit`, and `details`.
- `data`: tool-specific typed payload (per-item row states stay inside `data` and separate from top-level `outcome`).

`DistillMCPServer.call_tool` sets `isError: true` on `CallToolResult` whenever
`outcome` is `refused` or `error` (`isError: false` for `ok`, `empty`, and
`degraded`).

`tools/list` serialized size (after moving from `{result: string}` to per-tool
schemas and adding optional `queries` / `queries_used` on `ask`): `58,316`
bytes default JSON (`53,692` compact) for the full 27-tool surface (was
`19,754` bytes) and `16,572` bytes default JSON (`15,249` compact) for the
8-tool `DISTILL_MCP_PROFILE=lean` profile (was `5,571` bytes).

| Legacy literal | Scope | Mapped `outcome` | `isError` | Notes |
|---|---|---|---|---|
| `ok` | Top-level / row | `ok` | `false` | Success |
| `complete` | Top-level | `ok` | `false` | Workflow completed (`discover`, `papers`, `generate_report`, `site_batch`, `synthesize`) |
| `added` | Top-level | `ok` | `false` | `watch_add` created entry |
| `removed` | Top-level | `ok` | `false` | `watch_remove` deleted entry |
| `already_watching` | Top-level | `ok` | `false` | `watch_add` idempotent hit |
| `preview` | Top-level | `ok` | `false` | `site_batch(preview=true)` plan |
| `processed` | Top-level / row | `ok` | `false` | `catch_up` ingested new videos |
| `up_to_date` | Top-level / row | `ok` | `false` | `catch_up` found no new videos |
| `already_done` | Row only | n/a | n/a | Per-video state inside `learn_topic` `data.videos` |
| `skipped` | Row only | n/a | n/a | Per-item state inside `resynthesize_topic`, `synthesize`, `site_batch` `data` |
| `no_coverage` | Top-level | `empty` | `false` | `ask` had no matching artifacts |
| `no_matches` | Top-level | `empty` | `false` | Zero matching results (`find_insights`, `find_insights_summary`, `find_concepts`, `learn_topic`, `search_videos`, `papers`, `catch_up`) |
| `degraded` | Top-level / nested | `degraded` | `false` | Usable result with fallback or partial item error (`list_topic_summary`, `search_videos`, `discover`, `catch_up`) |
| `warning` | Top-level / row | `degraded` | `false` | Diagnostics or cost-history caveats (`doctor`, `costs`) |
| `read_only` | Top-level | `refused` | `true` | `requires_approval=true`; `DISTILL_MCP_READ_ONLY=1` |
| `budget_exceeded` | Top-level | `refused` | `true` | `requires_approval=true`; `DISTILL_MCP_MAX_SPEND_PER_CALL` or unbounded provider |
| `domain_not_allowed` | Top-level / row | `refused` | `true` | `requires_approval=true`; `DISTILL_MCP_INGEST_ALLOWLIST` (row-level skip inside `catch_up` flips top-level `outcome` to `degraded`) |
| `refused` | Top-level | `refused` | `true` | Grounding/citation refusal or `CostPolicyError` |
| `authorization_required` | Top-level | `refused` | `true` | `requires_approval=true`; `synthesize` without `force=true` |
| `conflict` | Top-level | `refused` | `true` | `retryable=true`; `read_insight` digest mismatch |
| `invalid_url` | Top-level | `refused` | `true` | `watch_add` rejected URL |
| `usage_error` | Top-level | `refused` | `true` | `process_video_url` rejected URL |
| `error` | Top-level / row | `error` | `true` | Validation, missing resource, or runtime failure |
| `failed` | Top-level / row | `error` | `true` | Empty report output or failed video processing |
| `not_found` | Top-level | `error` / `empty` | `true` / `false` | `error` in `watch_remove`; `empty` in `catch_up` when channel filter matches nothing |
| `unavailable` | Top-level / nested | `error` | `true` | `list_topic_summary` found no usable synthesis artifact |
| `absent` | Nested evidence | n/a | n/a | Inside `evidence` metadata |
| `not_applicable` | Nested evidence | n/a | n/a | Inside `evidence.freshness` |
| `not_recorded` | Nested evidence | n/a | n/a | Inside `evidence.receipt` / `evidence.paper_revision` |
| `not_stale` | Nested evidence | n/a | n/a | Inside `evidence.freshness` |
| `stale` | Nested evidence | n/a | n/a | Inside `evidence.freshness` |
| `unknown` | Nested evidence | n/a | n/a | Inside `evidence` metadata when unrecorded |

For deployments that expose write tools, two narrower guardrails apply.
`DISTILL_MCP_MAX_SPEND_PER_CALL=<dollars>` gives each tool call a dollar
allowance. Budgeted xAI, Gemini chat, and Anthropic attempts reserve a
conservative prompt-plus-maximum-output bound before provider construction and
disable hidden provider retries. Eligible fallbacks are admitted separately.
Cloud transcription reserves its duration price. Deep Research is refused
whenever the per-call dollar allowance is active because Google exposes no
provider-side request cap for its autonomous loop. The refusal occurs before
client construction, File Search store creation, upload, or provider contact.
Unbudgeted provider usage remains recorded exactly once, and durable artifacts
let re-runs converge. The
`DISTILL_MCP_MAX_SPEND_PER_CALL`, the refusal sets `outcome: "refused"`,
`reason: "budget_exceeded"`, `requires_approval: true`, `isError: true`,
`refusal.details.unbounded_external_cost: true`, and
`refusal.limit.kind: "provider_unbounded_cost"` so an agent does not retry with
a larger cap.

`DISTILL_MCP_INGEST_ALLOWLIST=<host,host>` confines **URL entry points and
stored-URL refresh** (`process_video_url`, `watch_add`, `site_batch`, and
`catch_up` against each stored watch URL) to the listed hosts and their
subdomains. Query-shaped discovery tools (`discover`, `papers`, `learn_topic`,
`search_videos`) remain open-world when write tools are enabled; they advertise
`openWorldHint` and do not pass through the host allowlist. Prefer
`DISTILL_MCP_READ_ONLY=1` when a deployment must not reach the public web at
all.

Remediated path-bearing results (`okf_export`, `doctor`, cost-history integrity
messages, `ask` answer paths) use library- or workspace-relative paths and
never host absolute paths. Bounded write-side refusals (`read_only`, `budget_exceeded`,
`domain_not_allowed`) include `refusal.action`, `refusal.phase`,
`refusal.run_id` (when inside a correlated MCP call), `refusal.limit` metadata,
and a library-relative `refusal.telemetry_path` (`.distill/phase_telemetry.jsonl`)
so external loops can diagnose without scraping prose. Unexpected tool
exceptions are sanitized with `agent_safe_error` (no OSError filenames or host
absolute paths in agent-visible error strings).

The surface is deliberately small and shrinking toward workflow-shaped tools:
every always-loaded tool schema costs the consuming agent context, so
duplicates get removed. `list_contested` was folded into
`find_concepts(contested_only=True)` in 0.9.30.

The server speaks both protocol eras from the one stdio binary: modern
clients negotiate MCP 2026-07-28 through `server/discover`, and legacy
clients still complete the classic `initialize` handshake, with identical
tools and behavior in both. On the 2026-07-28 era, listings and the
discover result carry cache metadata (`ttlMs` one hour,
`cacheScope: private`) because the registries are static for the process
lifetime, while `resources/read` responses carry no freshness window, so
corpus reads always reflect the files on disk; the legacy era predates
cache metadata and carries none.

Every tool declares the standard MCP behavior hints (`readOnlyHint`,
`destructiveHint`, `idempotentHint`, `openWorldHint`), and a regression test
holds them to the actual guardrail boundary: a tool advertises
`readOnlyHint: true` exactly when it sits outside the read-only gate (the
one nuance is `site_batch`, a write tool whose `preview=true` calls still
answer in read-only mode). `openWorldHint` marks the tools that fetch public
web sources, and `destructiveHint` marks the ones whose purpose includes
replacing or removing existing artifacts or state: `synthesize`,
`resynthesize_topic`, and `generate_report` regenerate their artifact in
place, `okf_export` replaces the previous bundle and rotates its backup
away, and `watch_remove` deletes watch state. Additive convergent ingestion
is not flagged destructive. Hints are advisory in the MCP spec, so the
read-only, spend-cap, and allowlist refusals above remain the enforcement.
`tools/list` returns tools in a fixed order so clients can cache the
listing, and the server identifies itself with the installed `distillr`
version.

**Discover & ingest**

| Tool | What it does |
|---|---|
| `discover` | Goal-aware cross-source discovery (papers + videos); returns ranked candidates with a calibrated `cost_estimate` |
| `papers` | Search arXiv and ingest a paper set into a topic |
| `learn_topic` | Find + process + synthesize best videos for a topic |
| `search_videos` | Preview best YouTube videos for a topic (no ingest) |
| `process_video_url` | Transcribe + analyze a single video |
| `site_batch` | Ingest direct URLs or a curated website seed set |
| `catch_up` | Refresh watched channels (scan for new videos) |

`site_batch` accepts direct `urls` or a relative JSON `seed_file` under the
dedicated `library/site-seeds/` namespace. It never treats an ordinary corpus,
operational, TXT, or arbitrary library file as a seed preview. Direct arrays
contain at most 50 bounded public HTTPS URLs. JSON files use the same seed
parser as the CLI, including `mode: "exact-page"`, `mode: "shallow-crawl"`,
`crawl: true/false`, and `crawl_prefix`; the file, entry count, field sizes,
URL syntax, and crawl plan are checked before any ingest work starts. With
`preview=true`, the tool returns the resolved plan without model checks,
crawling, writes, or spend, and that preview is allowed even when
`DISTILL_MCP_READ_ONLY=1`.

Each seed row carries `pages`, and `analyzed_pages` plus `skipped_pages` when
the seed completed. A row also carries `failed_pages` when the crawl could not
read some of its URLs, and the field is omitted when nothing failed. An agent
reading this payload never sees the console rollup, so without that count a
partial capture is indistinguishable from a complete one. The per-URL reasons
are written to the topic's `site.json` rather than returned inline, to keep
the tool response bounded; see
[`outputs.md`](outputs.md#per-site--site-batch).

**Synthesize & report**

| Tool | What it does |
|---|---|
| `synthesize` | Regenerate synthesis over a topic only with explicit literal JSON boolean `force=true` authorization; numeric, string, and null coercions are rejected (`style=...`; `two_pass=true` runs over `claims.jsonl`) |
| `resynthesize_topic` | Regenerate channel, topic, and mixed-source corpus synthesis from existing insights |
| `generate_report` | Report through the canonical facade. The compatibility default is `accordion`; set `profile="corpus-report"` for a sequential report from existing corpus evidence without mandatory Gemini Deep Research, or `profile="deep-research"` for the research-only path. |

**Query the corpus (read surface)**

| Tool | What it does |
|---|---|
| `list_topics` | Free list of the corpus topics, so tool-only clients can discover what exists before calling a topic-scoped tool |
| `find_insights_summary` | Token-bounded, query-focused brief over a topic's matching insights (cached by corpus revision -- repeats are free; spend-gated in read-only mode) |
| `list_topic_summary` | Free bounded topic orientation with explicit synthesis evidence status for sub-agents choosing where to query |
| `ask` | Answer a question grounded only in a topic's corpus (or `topic="all"`), with cited sources and optional `queries` (up to 5 extra lexical variants fused via RRF `k=60`, original 2x, echoed as `queries_used`). Promotion via `--save` is CLI-only; citation failures return `outcome: "refused"`, `reason: "refused"`, `isError: true`. |
| `find_insights` | Ranked matches for a topic + query. Each row has path, preview, score, artifact type, origin, and the logical Markdown digest |
| `read_insight` | Read one Markdown artifact. An optional expected digest returns a conflict instead of a changed body |
| `find_concepts` | Find concept/entity notes in a topic's playbook layer |
| `read_concept` | Read a specific concept/entity note |
| `research_gaps` | Inspect a topic corpus for thin coverage, stale recency, and missing artifacts |
| `concept_history` | List a concept/entity note's `.history` snapshots with per-step change summaries |
| `concept_diff` | Structured diff of a concept note across versions (source/interval/contested deltas + body diff) |

`read_insight` accepts only Markdown artifacts under `library/topics/`, refuses
hidden and operational namespaces plus answer artifacts, reads at most 1 MiB,
and returns at most 200,000 content characters. A missing section is an error
and never falls back to returning the full artifact. The logical digest is a
SHA-256 of the normalized Markdown file, not of the original PDF or media
bytes. Evidence reports source versus derived origin, producer and date fields
when the artifact records them, and receipt, verification, freshness, and
paper-revision state. Missing values stay unknown. Whole-snapshot evidence is
separate from the delivered section or truncated range. The envelope does not
mark text verified or current. `ask` limits question and
answer size before an oversized prompt or response can cross the MCP boundary.
When `ask` returns `data`, `data.citation_sections` maps reported source handles
to unchanged selected retrieval labels whose complete heading line fit in the
constructed bounded excerpt (or the actual pipeline-selected `full artifact`
or `document head` mode label). The map may be partial or empty, including on
refusal. The exact underlying receipt and CLI behavior are unchanged. Each
wire label is limited to 1,024 UTF-8 bytes and each map key to 512 UTF-8 bytes.
The combined map and omission-count JSON object is limited to 4,096 bytes,
including escaped Unicode, keys, field names, separators and the omission
count (conservatively measured with ASCII-escaped JSON and default separators).
An oversized, non-delivered, ambiguously handled or out-of-scope selected
label is omitted, never shortened or replaced. `data.citation_sections_withheld_count`
reports how many supplied map entries were omitted, distinct from a zero
count when no selected labels were supplied. This is a metadata budget, not
a smaller source-document limit or an overall tool-response cap. Labels
do not prove exact delivered source bytes, per-claim support or semantic
verification. Existing refusal, read-only scope and source handles are unchanged.

`list_topic_summary` reads only bounded prefixes from confined synthesis
candidates. Its top-level `outcome` is `ok`, `degraded`, or `error` (with
`reason` preserving `ok`, `degraded`, `unavailable`, or `error`); nested
`data.evidence.status` distinguishes `available`, `degraded`, `absent`, and
`unavailable`. A rejected newest candidate can degrade to an older safe
synthesis with the reason preserved. No synthesis is reported separately from
unsafe, unreadable, invalid, or oversized synthesis evidence.

**Watch & ops**

| Tool | What it does |
|---|---|
| `watch_add` / `watch_remove` | Manage your watch list; additions validate and canonicalize a public HTTPS YouTube channel URL before lookup or mutation |
| `costs` | Bounded cost history for `days` 1..3650 and `limit` 0..100, with explicit ledger coverage and returned-row total scope |
| `doctor` | Environment + corpus health diagnostics |

`watch_add` returns `outcome: "refused"`, `reason: "invalid_url"`,
`isError: true` before allowlist, configuration, discovery, or state access
when the URL contains credentials, query text, a fragment, a custom port, an
unsupported host, or a non-channel path.

**OKF interop**

| Tool | What it does |
|---|---|
| `okf_export` | Write a read-only OKF v0.2 bundle under `output/`; returns paths and a short preview, not full payloads |
| `okf_validate` | Structural OKF v0.2 validation, including optional provenance, trust, lifecycle, and attestation family checks (read-only; works in `DISTILL_MCP_READ_ONLY=1`) |

MCP validation is limited to regular `output/okf-*` bundle directories. It
uses no-follow reads plus entry, file, byte, depth, YAML, link, issue, and
elapsed-time ceilings. Preview responses are independently byte-limited.

## Resources

| Resource URI | What it exposes |
|---|---|
| `distill://topics` | All topics with channel counts |
| `distill://watchlist` | Watch list with per-channel settings |
| `distill://watch-alerts` | Latest watch alert digest |
| `distill://topics/{topic}/videos` | All videos with URL, duration, analysis mode, and artifact status |
| `distill://topics/{topic}/synthesis` | Topic synthesis |
| `distill://topics/{topic}/corpus` | Mixed-source corpus synthesis |
| `distill://topics/{topic}/sources` | Source inventory and artifact availability |
| `distill://topics/{topic}/diff` | Latest change briefing |
| `distill://topics/{topic}/trends` | Momentum / trend summary |
| `distill://topics/{topic}/channels/{ch}/synthesis` | Channel synthesis |
| `distill://topics/{topic}/channels/{ch}/insights/{n}` | Video insights (1 = newest) |
| `distill://costs` | Newest 20 valid cost rows plus strict ledger coverage and returned-row total scope |

## Prompts

| Prompt | Workflow |
|---|---|
| `daily_deals` | Catch up + show latest deals from a channel |
| `morning_briefing` | Refresh all channels + summarize what's new using alerts, diffs, and trends |
| `topic_research` | Search + process + synthesize a topic end-to-end |
| `topic_gap_review` | Ask distill what a tracked topic is missing before more ingestion |

## Typical agent patterns

- **Morning briefing agent**: call `morning_briefing` prompt at a fixed time, get a ready-to-read digest
- **Research analyst agent**: use `topic_research` prompt + `generate_report` tool; hand off to a writer agent
- **Continuous monitor**: poll `distill://watch-alerts` on a schedule; escalate on notable changes
- **Gap-driven ingestion**: run `research_gaps` tool before adding new sources; only ingest what's actually missing
