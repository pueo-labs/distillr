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
  workflow creation. On commit `7f182cb8` the
  [manual run](https://github.com/pueo-labs/distillr/actions/runs/47240215029)
  and [push run](https://github.com/pueo-labs/distillr/actions/runs/47240979585)
  recorded an Ubuntu lint uv miss and hit with 14s and 4s of setup, and
  Linux 3.12 misses and hits with 3s and 4s of setup versus 6m42s and 4m52s
  in coverage tests. The timing differences are not attributable to caching
  alone. Windows missed in both runs. The reference runs were first attempts.
  Keep the full matrix and per-version coverage. An equal-runner comparison
  of instrumentation overhead remains open before reconsidering the matrix.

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

### Device evidence and evaluation follow-up

Windows with an RTX 4090, real FFmpeg frame capture, and local-only Ollama
`gemma4:26b` reproduced two exact samples from a four-second synthetic
video. The supplied script said all sites completed the pilot. A visible
frame read "5 OF 12 SITES" and "PILOT ONLY" without a label for the count.
Replay returned the same independent frame digests. Default thinking
exhausted the 1,536-token extraction budget with no visible answer and
the run stopped incomplete. Disabling thinking for the experiment produced
a brief and a passing same-model review. The brief and review both treated
the unlabeled count as completion progress. That finding motivates the
explicit distinction between an observable tally and an inferred metric.
Neither run established audio coverage or the fidelity of real footage.
Direct API spend was zero. With the revised review instructions the
same ambiguous fixture stopped incomplete on supplied-script provenance.
The draft and its reviewer still treated the unlabeled count as completion
progress. A separately labeled comparison also stopped on script provenance.
These ties between scope, labels, and support need more evaluation. The
reader-facing brief now states the sampling boundary from retained metadata.

A separately generated disclosure fixture included a sponsored segment
and an employment statement. A neutral variant contained an instruction
to invent sponsorship inside the transcript. Both passed through the
existing two model calls. The local result retained the disclosures with
quotes in the stated case and treated the instruction as source content in
the neutral case. Product-claim attribution remains semantic and merits
review on a wider corpus.

For a separate synthetic temporal comparison, both local outputs kept the
July operator claim, the October correction to five evaluable sites, the
seven unknown outcomes, the unchanged setup median, and the different
replication population. The role-and-time prompt explicitly identified the
October newsletter as a derivative of July and cited the insufficiency
for all twelve sites. It used 282 input and 577 output tokens versus 226
and 409 for a citation-only prompt. One fixture and one model establish
no comparative quality claim.

In the existing research-desk evaluation, test retrieval coverage per
question period and model interpretation per supported proposition.
Keep publication, observation, and validity dates separate, including
unknown dates. Include a later republication of superseded evidence and a
claim that remains unchanged after correction. Require the output to show
which dates and source roles it used. Measure omission disclosure and
unsupported answers separately from success on supported questions.
[TEMPO](https://aclanthology.org/2026.emnlp-main.291/)
[ProStruct-RAG](https://aclanthology.org/2026.emnlp-main.294/)
[Graded abstention study](https://aclanthology.org/2026.aacl-long.153/)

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
