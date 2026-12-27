# Ask retrieval evidence for issue 147

Caller queries brought two more target insights into the six selected artifacts on six new low-overlap questions. One previously visible limitation disappeared from its excerpt. Keep query variants opt-in and examine the selected text as well as rank.

## Method

Run the existing known-item benchmark on the six checked-in paper insights, one synthesis and twelve synthetic distractors. Score only the expected insight path. The new questions and answer spans were held apart from the original 36 cases. They reuse the six papers. For each paper, two new questions target one limitation. Low and high overlap are author labels. The questions and lexical hints were written with knowledge of the source. There is no blinded human review.

The known-item harness ranks up to 15 candidates per query and measures reciprocal rank through position 10. Recall and excerpt visibility use six selected artifacts and 6,000 characters per artifact. The evaluator now verifies the ranked snapshot using the same confined reader as ask. Changed or missing content receives no excerpt credit. RetrievalReport.outcomes records case IDs, ranks through ten, selected paths and excerpt hits for paired comparisons.

## Results

Windows, Python 3.15. The six new questions in each slice are reported separately from the existing baseline.

| Questions | Arm | Recall at 6 | MRR | Visible excerpt |
|---|---|---:|---:|---:|
| Original low overlap | Raw | 18/18 | 0.6259 | 16/18 |
| Original low overlap | Caller | 18/18 | 0.7361 | 17/18 |
| Original controls | Raw | 18/18 | 1.0000 | 17/18 |
| Original controls | Caller | 18/18 | 1.0000 | 18/18 |
| New limitations, low overlap | Raw | 4/6 | 0.3171 | 4/6 |
| New limitations, low overlap | Caller | 6/6 | 0.4000 | 5/6 |
| New limitations, controls | Raw | 6/6 | 0.9167 | 6/6 |
| New limitations, controls | Caller | 6/6 | 0.9167 | 6/6 |

The caller arm gained visible evidence for limit-editing-low and limit-distillation-low. It lost limit-adaptation-low despite retrieving the correct insight. The original auto-gda-low-2 remained a miss in both arms. The existing low-overlap baseline already exceeds the proposed 90% recall stop threshold. These small slices cannot justify expanding retrieval by default.

## Matched decision cases

The separate synthetic night bus fixture exercises the shipped ask gatherer through prompt assembly, including the nine-candidate search and six-excerpt budget. A pilot and an audit supply the two required spans. The audit span lies beyond the first 6,000 characters. A briefing repeats the pilot under the same source ID. A winter result reverses the finding only at icy hillside stops. Four other documents compete for slots. The matched collection omits only the audit.

| Collection | Arm | Both required spans visible | Pilot repeated | Winter result visible | Missing evidence |
|---|---|---|---|---|---|
| Complete | Raw | No | Yes | Yes | Audit missed |
| Complete | Caller | Yes | Yes | Yes | None |
| Audit unavailable | Raw | No | Yes | Yes | Audit absent |
| Audit unavailable | Caller | No | Yes | Yes | Audit absent |

The scorer requires the predeclared artifact path and the exact anchor with its text in the retrieved excerpt. A repeated source does not fill a missing slot. The synthetic case measures evidence availability only. It cannot establish independent confirmation, answer quality or whether an answer preserved the qualification.

## Reproduce offline

From the checkout run the focused tests and use this Python snippet in the frozen environment. It works entirely in temporary directories and uses no model, service, credentials or private library.

    uv run --frozen pytest -q tests/unit/eval/test_ask_retrieval.py

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from distill.eval.ask_decisions import evaluate_decision_retrieval
from distill.eval.ask_retrieval import (
    build_expanded_example_corpus,
    default_retrieval_cases,
    evaluate_retrieval,
    held_out_limit_cases,
)

with TemporaryDirectory() as root:
    config = build_expanded_example_corpus(Path(root))
    for cases in (default_retrieval_cases(), held_out_limit_cases()):
        for caller in (False, True):
            report = evaluate_retrieval(cases, config=config, use_caller_queries=caller)
            print(caller, report.low_overlap, report.high_overlap)
            print([r.case_id for r in report.outcomes if not r.evidence_visible])

for row in evaluate_decision_retrieval():
    print(row)
```

Issue 147 stays open. A 100-question low-overlap set, 50 controls, 20 human checks, independent expert judgments, and the stemming and model arms remain outstanding. This run made zero model calls in both arms and did not measure provider latency.

## Does order hide the exception?

[Issue 177](https://github.com/pueo-labs/distillr/issues/177) separates synthesis from retrieval. The [offline order experiment](../../distill/eval/ask_order.py) asks whether all night stops should adopt timed transfers. The fictional pilot excluded icy hillside stops. A second receipt paraphrases that pilot, while a separate trial disagrees. A matched control replaces the exception with a timetable detail under the same handle. All six blocks use 96 ASCII bytes each, including padding. The harness checks their hashes and multiplicity before scoring. Equal bytes do not guarantee equal token counts.

Each row below is the hand-written behavior of a scripted responder. No model, judge, external service or production prompt was involved. The screen rotates the baseline and its reverse. Every handle appears twice at every position.

| Scripted error | 12 orders | 120 orders | All 720 orders |
| --- | ---: | ---: | ---: |
| Omit the exception when it appears fourth | 2 | 20 | 120 |
| Omit it only between the pilot and the conflicting report, in that order | 0 | 4 | 24 |
| Cite the pilot for the winter exception | 12 | 120 | 720 |
| Drop the conflicting trial | 12 | 120 | 720 |
| Invent the exception on the matched control | 12 | 120 | 720 |
| Invariant control, either corpus | 0 | 0 | 0 |

The three adjacent blocks form one unit with three other blocks, giving 4! = 24 orders. None appears in the small screen. A valid citation without the exception also fails. Keep the production order unchanged. These checks establish what the experiment can detect. They give no estimate of model reliability. A model comparison would need repeated identical prompts, token accounting and independent review of the actual answers.

### A larger screen for adjacent receipts

The 120-order panel includes the first 12 orders and adds nine more circular arrangements, each rotated in both directions. The ten arrangements partition all 60 triples up to reversal. The test checks the expanded orders directly. Each of the 6 x 5 x 4 possible ordered triples appears once at each of the four starting positions. Every handle appears 20 times in each slot.

This is the smallest possible panel for that guarantee. There are 120 triples to cover at the first position alone. It reproduces every scripted error rate above with one sixth of the exhaustive orders. It can still miss longer interactions. For example, the consecutive sequence `pilot#count, lights#lamps, winter#ice, pilot#brief` occurs in six exhaustive orders and none of the 120.

Run the tests and save the paired Markdown receipt from the repository root.

```sh
uv run --frozen pytest -q tests/unit/eval/test_ask_order.py
uv run --frozen python -m distill.eval.ask_order > .agent/ask-order.md
```

Create the ignored `.agent` directory first if needed. Both tables start with the ranked order and use the same row order. The smallest panel column identifies membership in the nested samples. To reproduce the 120-order results, count rows labeled 12 or 120 together. SHA-256 digests include the trailing spaces used to pad each displayed block to 96 bytes. The scripted labels still need independent semantic review before any inference experiment.
