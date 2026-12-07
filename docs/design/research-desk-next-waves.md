# Research desk next waves

## 1. Qualify the operator journey

Use the existing user-experience workflow to measure a clean wheel install,
fresh-process startup, and portable and OKF exports on Linux, macOS, and
Windows. Record the commit, artifact digests, runner, sample sizes, and
failures. Measure onboarding, accessibility, and recovery separately. A
successful export run covers the fixed corpus in the harness. Live paper,
video, and site journeys each need their own evidence. This is the next
release boundary in the [roadmap](../../ROADMAP.md).

The [0.20.9 operator run](https://github.com/pueo-labs/distillr/actions/runs/47271327716)
passed on all three hosted platforms at 1,000 generated sources and 20
samples per operation. Median OKF export was 5.48 seconds on Linux,
4.46 on macOS, and 34.47 on Windows. Output identities were stable.
Three samples on the local Windows device had a 50.10-second median.

A local profile of the export itself produced 1,606 validated files in
44.46 seconds. Staged validation accounted for 26.57 seconds. Confined
reads accounted for 27.42 cumulative seconds across rendering and
validation, so those timings overlap. This isolates staged validation
and repeated filesystem checks as candidates for a matched profile and
ablation. Keep the confinement checks, atomic publication, and output
identity checks in the experiment.

A local Windows comparison reused the no-follow stat result for reparse-point
classification. On the same 1,000-source fixture with a fixed generation
timestamp, baseline exports took 80.80 and 63.48 seconds, and candidate
exports took 39.97 and 49.84 seconds. All four output trees had the same
paths and bytes. The sample is small and the local suite was running during
the comparison. Treat the timings as directional pending a hosted candidate
run. A real Windows junction was refused both as a directory and in the
middle of a path to a file.

The [0.20.11 operator run](https://github.com/pueo-labs/distillr/actions/runs/47924547855)
re-measured all three hosted platforms at 1,000 generated sources and 20
samples per operation (`docs/performance/user-experience-0.20.11.md`): median
OKF export dropped to `29.96 s` on Windows (`-13.1%` vs `34.47 s` in `0.20.9`),
`5.24 s` on Linux, and `5.17 s` on macOS, with stable output digests across all
samples and byte-identical Linux/macOS receipts.

Repeat the first-run journey with no local model selected and the network
unavailable. Verify that setup, provider display, and doctor agree about
the missing model, that local routes show no cloud rates, and that arXiv
discovery reports DNS failure with the documented network exit code.
Issues [#91](https://github.com/pueo-labs/distillr/issues/91) and
[#92](https://github.com/pueo-labs/distillr/issues/92) describe these cases.

## 2. Measure evidence quality before changing defaults

Build paired questions for an original finding, its later correction, and a
question that lacks sufficient evidence. Score retrieval coverage for each
period separately from whether the answer preserves dates, qualifications,
disagreement, and uncertainty. Include a recent republication of old
material so publication date alone cannot establish currency. Compare the
existing retrieval path against explicit period coverage on the same frozen
cases. Use human review to calibrate the judge before treating improvements
as release evidence. [TEMPO](https://aclanthology.org/2026.emnlp-main.291/) and
[Adaptive Temporal Retrieval](https://arxiv.org/abs/2611.39979) inform this
experimental design.

Keep genuine disagreement and controlled contradictions in separate
scorecards. Group questions that share a fact and all its versions before
splitting development and evaluation cases. Score citation support and
incorrect abstention separately, and use an independently reviewed subset
to estimate ambiguity in the labels. [VERITAS](https://www.mdpi.com/2227-7080/14/12/803)
uses grouped splits and reports limitations for synthetic conflicts and its
judge. Its shared corpus snapshot does not test forward-in-time performance.

## 3. Qualify the open feature slices

Google's December 15, 2026 cutover redirects Gemini 4 Argon requests to
Gemini 4 Carbon at Carbon rates. The catalog now offers Carbon. Test direct
Gemini routing before and on the UTC cutover date, require explicit Carbon
selection on or after the cutover, and keep Argon's historical pricing lookup.
The Gemini catalog work covers this transition. Other catalog entries and
model defaults still need their own evidence.
[Google deprecations](https://aistudio.google.com/docs/deprecations#gemini-4-models)
and [Carbon pricing](https://aistudio.google.com/docs/pricing#gemini-4-carbon).


The catalog follow-up adds Neon, Hydrogen, Fable 5.2 and Haiku 5.5.
Verify Haiku's long-prompt rate at both sides of the 100,000-token boundary
and exercise retired Claude IDs through configuration and routing. Measure
candidate defaults independently on frozen evidence cases. Mythos 5.2
requires eligible account access and is outside the general catalog update.
[Gemini pricing](https://aistudio.google.com/docs/pricing),
[Claude models](https://platform.claude.com/docs/en/models/overview),
and [Claude retirements](https://platform.claude.com/docs/en/about-claude/model-deprecations).

| Issue | Evidence required before closure |
| --- | --- |
| [#67 Video evidence](https://github.com/pueo-labs/distillr/issues/67) | Run matched labeled and unlabeled frame cases against retained time anchors. Require the review to flag an unsupported metric inference and keep script, audio, and visual coverage distinct. Follow with a separately authorized real-source journey. |
| [#69 Speaker interests](https://github.com/pueo-labs/distillr/issues/69) | Score repeated runs on sponsor, employer, unrelated product, neutral, and injected disclosure cases. Require exact anchors and product-level attribution for each stated relationship. Measure missed and invented attributions separately. |
| [#71 Discussion resources](https://github.com/pueo-labs/distillr/issues/71) | Turn the exploratory probe into a rerunnable offline fixture with independent stance labels, exact mention spans, and a partial export. Report precision and recall, retain contrary evidence, and resolve licensing and retention before any real import. |
| [#78 Provider catalog](https://github.com/pueo-labs/distillr/issues/78) | Verify retirement and current availability against provider documentation. Update selectable catalog entries separately from defaults, and check historical invoices and receipts retain their original rates. Use the research-quality gate for default changes. |
| [#85 MCP report Tasks](https://github.com/pueo-labs/distillr/issues/85) | Confirm stable Python SDK support. Exercise lost reply, reconnect, cancellation race, and ledger settlement with a fake provider and one durable request identity. Retain synchronous behavior until recovery is proven. |
| [#86 MCP Skills](https://github.com/pueo-labs/distillr/issues/86) | Confirm stable Python SDK support. Serve the verified bundle and exercise manifest parity, tamper refusal, CLI startup, read-only behavior, and unchanged spend authority. |

The evidence in the [December maintenance plan](december-2026-maintenance.md)
sets the starting point. It includes the observed video false pass, disclosure
variance, and the limits of the synthetic temporal comparison.
