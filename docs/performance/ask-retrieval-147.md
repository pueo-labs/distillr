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
