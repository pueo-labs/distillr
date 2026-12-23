# Issue #142 Parallel Source Readers Trial Receipt

Direct API spend: `$0.0000` (local Ollama `qwen3.6:27b`, `DISTILL_LOCAL_THINK=false`, `--cost-mode no-metered`).

## Arm Comparison Summary

| Fixture | Arm | Claims | Orig Inflations | Contradictions | Missed Exc. | Follow-up | Calls | Tokens (in/out) | Wall (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cross_domain_read_path` | `focused` | 4/5 | 0 | 1/1 | 1 | 0 | 1 | 669/900 | 114113.8 |
| `cross_domain_read_path` | `parallel_verifier` | 5/5 | 0 | 1/1 | 0 | 1 | 3 | 1482/1037 | 175763.0 |
| `narrow_control_billing` | `focused` | 2/2 | 0 | 0/0 | 0 | 0 | 1 | 356/339 | 61987.5 |
| `narrow_control_billing` | `parallel_verifier` | 2/2 | 0 | 0/0 | 0 | 0 | 3 | 771/407 | 74313.0 |

## Verdicts

- **`cross_domain_read_path`**: parallel earned complexity on this fixture (parallel verifier captured `5/5` claims and recovered `slice:b3:appendix-a` with `0` duplicate-origin inflations, vs `4/5` and `1` missed exception for focused).
- **`narrow_control_billing`**: keep focused default (focused single reader matched `2/2` claims with `1` call / `695` tokens vs `3` calls / `1,178` tokens).

## Honest Interpretation & Recommendation

Keep Distillr's **focused single-reader default** in production. In the cross-domain fixture, the parallel+verifier arm's advantage came specifically from recovering the deliberately withheld `slice:b3:appendix-a` slice via 1 follow-up fetch, at `1.61x` total tokens (`2,519` vs `1,569`) and `1.54x` wall time (`175.8s` vs `114.1s`). Also note `focused` hit its `900`-token output cap on `cross_domain_read_path` while `parallel_verifier` used `1,037` output tokens across 3 calls. The W3C PROV-inspired Markdown evidence table stays clean across both the 5-claim and dense 12-claim fixtures without adding any runtime dependency or dashboard.

### Evidence Projection: `cross_domain_read_path`

| Claim | Independent Origins | Derived Reports | Versions | Stance | Coverage | Status | Unobserved |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| `claim:leaf_reach` | 1 (origin:study-alpha-2026) | systems-note-a, policy-brief-b | v2 | support | `observed` | `verified` | - |
| `claim:cache_latency` | 2 (origin:bench-warm-2026, origin:bench-cold-2026) | - | 2026.11, 2026.12 | support, contradiction | `observed` | `contested` | - |
| `claim:html_headings` | 1 (origin:html-survey-2026) | - | v1.2 | support | `observed` | `verified` | - |
| `claim:refusal_audit` | 1 (origin:field-trial-2026) | - | v2.1 | support | `observed` | `verified` | - |
| `claim:scanned_pdf_exception` | 1 (origin:field-trial-2026) | - | v2.1 | qualification | `observed` | `verified` | - |

<details>
<summary>Expanded claim-to-origin provenance</summary>

- **`claim:leaf_reach`**: Leaf-section BM25 improved late-section reach from 5/20 to 20/20 (1 origin).
  - `origin:study-alpha-2026` via `systems-note-a` (derived, v2, section `2. Summary of Alpha Benchmark`, lane `lane_a`, stance `support`)
  - `origin:study-alpha-2026` via `policy-brief-b` (derived, v2, section `1. Evidence Quality Update`, lane `lane_b`, stance `support`)
- **`claim:cache_latency`**: Caching speeds up warm read-mostly (41%) but regresses cold write-heavy (7%).
  - `origin:bench-warm-2026` via `bench-warm-a` (primary, 2026.11, section `3. Warm Read-Mostly Workload`, lane `lane_a`, stance `support`)
  - `origin:bench-cold-2026` via `bench-cold-b` (primary, 2026.12, section `2. Cold Write-Heavy Workload`, lane `lane_b`, stance `contradiction`)
- **`claim:html_headings`**: 9/10 arXiv HTML papers preserve structural headings vs 0/10 flat PDFs.
  - `origin:html-survey-2026` via `parser-note-a` (primary, v1.2, section `4. Structural Headings`, lane `lane_a`, stance `support`)
- **`claim:refusal_audit`**: Typed MCP refusals cut operator audit time by 45% on structured sources.
  - `origin:field-trial-2026` via `field-trial-b` (primary, v2.1, section `1. Main Findings`, lane `lane_b`, stance `support`)
- **`claim:scanned_pdf_exception`**: Exception: 0% speedup on scanned non-HTML PDFs; manual fallback required.
  - `origin:field-trial-2026` via `field-trial-b` (primary, v2.1, section `Appendix A. Mandatory Exception Scope`, lane `lane_b`, stance `qualification`)

</details>

## Dense Table-vs-Graph Readability Comparison (Ghoniem et al. 2005)

- Fixture: `dense_12_claim_stress` (12 claims, 8 origins, 20 nodes, 18 edges, density `0.095`)
- Crossing risk: `high` | Preferred view: `table`
- Rationale: Dense multi-claim links create overlapping edges and slower duplicate/gap scans in a graph; the flat Markdown table keeps column alignment direct.

### Evidence Projection: `dense_12_claim_stress`

| Claim | Independent Origins | Derived Reports | Versions | Stance | Coverage | Status | Unobserved |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| `claim:dense-01` | 1 (origin:dense-1) | - | v1 | support | `observed` | `verified` | - |
| `claim:dense-02` | 1 (origin:dense-2) | digest-2 | v1 | support | `observed` | `verified` | - |
| `claim:dense-03` | 2 (origin:dense-3, origin:dense-4) | - | v1, v2 | support, contradiction | `observed` | `contested` | - |
| `claim:dense-04` | 1 (origin:dense-4) | - | v1 | support | `partial_unobserved` | `partial` | slice:dense-4:appendix |
| `claim:dense-05` | 1 (origin:dense-5) | digest-5 | v1 | support | `observed` | `verified` | - |
| `claim:dense-06` | 1 (origin:dense-6) | - | v1 | support | `observed` | `verified` | - |
| `claim:dense-07` | 2 (origin:dense-7, origin:dense-8) | - | v1, v2 | support, contradiction | `observed` | `contested` | - |
| `claim:dense-08` | 1 (origin:dense-8) | digest-8 | v1 | support | `observed` | `verified` | - |
| `claim:dense-09` | 1 (origin:dense-1) | - | v1 | support | `partial_unobserved` | `partial` | slice:dense-9:appendix |
| `claim:dense-10` | 1 (origin:dense-2) | - | v1 | support | `observed` | `verified` | - |
| `claim:dense-11` | 2 (origin:dense-3, origin:dense-4) | - | v1, v2 | support, contradiction | `observed` | `contested` | - |
| `claim:dense-12` | 1 (origin:dense-4) | - | v1 | support | `missing` | `missing` | slice:dense-12:source |

<details>
<summary>Expanded claim-to-origin provenance</summary>

- **`claim:dense-01`**: Dense claim 01 tied to origin:dense-1.
  - `origin:dense-1` via `src-1` (primary, v1, section `s2`, lane `lane_a`, stance `support`)
- **`claim:dense-02`**: Dense claim 02 tied to origin:dense-2.
  - `origin:dense-2` via `src-2` (primary, v1, section `s3`, lane `lane_a`, stance `support`)
  - `origin:dense-2` via `digest-2` (derived, v1, section `s1`, lane `lane_b`, stance `support`)
- **`claim:dense-03`**: Dense claim 03 tied to origin:dense-3.
  - `origin:dense-3` via `src-3` (primary, v1, section `s4`, lane `lane_a`, stance `support`)
  - `origin:dense-4` via `contra-3` (primary, v2, section `s2`, lane `lane_b`, stance `contradiction`)
- **`claim:dense-04`**: Dense claim 04 tied to origin:dense-4.
  - `origin:dense-4` via `src-4` (primary, v1, section `s1`, lane `lane_a`, stance `support`)
  - Unobserved: slice:dense-4:appendix
- **`claim:dense-05`**: Dense claim 05 tied to origin:dense-5.
  - `origin:dense-5` via `src-5` (primary, v1, section `s2`, lane `lane_a`, stance `support`)
  - `origin:dense-5` via `digest-5` (derived, v1, section `s1`, lane `lane_b`, stance `support`)
- **`claim:dense-06`**: Dense claim 06 tied to origin:dense-6.
  - `origin:dense-6` via `src-6` (primary, v1, section `s3`, lane `lane_a`, stance `support`)
- **`claim:dense-07`**: Dense claim 07 tied to origin:dense-7.
  - `origin:dense-7` via `src-7` (primary, v1, section `s4`, lane `lane_a`, stance `support`)
  - `origin:dense-8` via `contra-7` (primary, v2, section `s2`, lane `lane_b`, stance `contradiction`)
- **`claim:dense-08`**: Dense claim 08 tied to origin:dense-8.
  - `origin:dense-8` via `src-8` (primary, v1, section `s1`, lane `lane_a`, stance `support`)
  - `origin:dense-8` via `digest-8` (derived, v1, section `s1`, lane `lane_b`, stance `support`)
- **`claim:dense-09`**: Dense claim 09 tied to origin:dense-1.
  - `origin:dense-1` via `src-1` (primary, v1, section `s2`, lane `lane_a`, stance `support`)
  - Unobserved: slice:dense-9:appendix
- **`claim:dense-10`**: Dense claim 10 tied to origin:dense-2.
  - `origin:dense-2` via `src-2` (primary, v1, section `s3`, lane `lane_a`, stance `support`)
- **`claim:dense-11`**: Dense claim 11 tied to origin:dense-3.
  - `origin:dense-3` via `src-3` (primary, v1, section `s4`, lane `lane_a`, stance `support`)
  - `origin:dense-4` via `contra-11` (primary, v2, section `s2`, lane `lane_b`, stance `contradiction`)
- **`claim:dense-12`**: Dense claim 12 tied to origin:dense-4.
  - `origin:dense-4` via `src-4` (primary, v1, section `s1`, lane `lane_a`, stance `support`)
  - Unobserved: slice:dense-12:source

</details>
