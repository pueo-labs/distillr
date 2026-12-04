# December 2026 maintenance and research plan

The December 3 review started from `58fd4860`. The 0.20.9 maintenance
release carries the research baseline and operator fixes already in
`Unreleased`. The expert-reviewed baseline remains a separate 1.0 gate.

## Wave 1 - Release qualification

- #76 preserves unfinished profile verification and supplies recovery guidance.
- #77 explains the reserved OpenAI route. Direct analysis remains a separate
  product decision.
- #79 adds display titles to the existing MCP tools and their public snapshot.
- #72 refreshes the lock to Playwright 1.65.3, superseding the requested 1.64.1.
  Exercise the browser worker and installed browser in the supported environments.
  [Python release notes](https://playwright.dev/python/docs/release-notes)
- #82 pins the hosted Ubuntu labels to 26.04. The existing hosted image had
  already migrated. Keep the language matrix and self-hosted jobs.
  [Runner image inventory](https://github.com/actions/runner-images)
- #81 adds CI permissions and timeout budgets. In the
  [reference run](https://github.com/pueo-labs/distillr/actions/runs/44175307921)
  at `58fd4860`, the Linux 3.12 job took 7m42s, with 5s in uv install/sync
  and 7m28s in coverage tests. Windows took 12m47s, with 24s in uv
  install/sync and 12m01s in tests. Jobs started 2-3 seconds after
  workflow creation. These timings support headroom and retaining the
  matrix. A representative hit/miss and retry comparison remains open
  before any CI consolidation.

## Wave 2 - Provider compatibility

- #68 prioritizes shutdown-bound OpenAI calls. Qualify file transcription
  response handling, duration billing, historical receipts and doctor
  compatibility independently. The vendor documents February 26, 2027 for
  Whisper retirement and recommends current file transcription. Timed
  outputs are a distinct capability.
  [Deprecations](https://developers.openai.com/api/docs/deprecations)
  [File transcription](https://developers.openai.com/api/docs/guides/speech-to-text)
- #78 and PR #80 need verified native IDs, exact OpenRouter slugs, effective
  pricing dates and historical ledger compatibility. Preserve historical
  rates and check existing saved model overrides before changing defaults.
  Evaluate surviving alternatives under the research baseline.
  [xAI release notes](https://docs.x.ai/developers/release-notes?section=grok-47)
  [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing)
  [Anthropic models](https://platform.claude.com/docs/en/models/overview)

## Wave 3 - Evidence and adoption

- #67 starts from the existing timed captions and sampled-frame receipts.
  Score the remaining coverage, interruption, and visual-only qualification
  cases before treating the path as complete. #69 follows with a
  transcript-only stated-interest check and explicit neutral wording.
- #84 compare a synthetic saved selection with a second version from the
  same URL. Frontmatter can carry capture assertions, following the clipper
  variables, but receipt identity, digest and citation resolution need to
  survive re-import. Prototype against existing local ingestion first.
  [Clipper variables](https://obsidian.md/help/web-clipper/variables)
- #71 comes after the discovery evaluation baseline. Use a small permissioned
  offline snapshot to test exact mention spans, conflicting recommendations
  and the difference between one repeated author and independent support.
- #73 can document the generic read-only orchestration pattern. A named
  integration benefits from a stable consuming contract and a working receipt.

## Wave 4 - MCP extensions

- #85 stays behind a shipping Python SDK Tasks implementation and durable
  acceptance and reconciliation for one report tool. Exercise lost replies,
  cancellation races and process restart offline first.
- #86 stays behind a stable Python SDK release with Skills. Its adapter
  should expose the verified wheel manifest and resources without granting
  additional authority. SDK v2.3.0 is the latest stable release found.
  [SDK releases](https://github.com/modelcontextprotocol/python-sdk/releases)
  [Tasks tracker](https://github.com/modelcontextprotocol/python-sdk/issues/2806)
  [Skills implementations](https://github.com/modelcontextprotocol/ext-skills/blob/main/docs/implementations.md)
