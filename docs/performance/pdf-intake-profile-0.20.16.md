# Local PDF Intake End-to-End Profile (0.20.16, Issue #129)

- **Date:** 2026-12-21
- **Environment:** Linux-7.3.10-4-omarchy-x86_64 (glibc 2.44), Python 3.15.2, `pypdf` 7.3.0
- **Scope:** Offline local CLI intake (`extract_local_document` and `ingest_local_file`) with zero provider calls and a stubbed LLM response on the initial analyzed capture.

## Measurements (3 trials each)

| Workload | Median wall time | Trial spread (ms) | Extracted chars | Outcome |
|---|---:|---|---:|---|
| `small_2p` (2 pages) | 215.9 ms | 213.8, 215.9, 230.0 | 71 | Extracted via bounded `_pdf_worker.py` |
| `long_40p` (40 pages, repeated font) | 221.3 ms | 215.6, 221.3, 222.0 | 2,818 | Extracted via bounded `_pdf_worker.py` |
| `blank_middle_3p` (blank page 2 control) | 213.7 ms | 211.6, 213.7, 217.8 | 41 | Non-blank pages joined; no inferred page numbers |
| `corrupt.pdf` (invalid PDF control) | - | - | - | Rejected cleanly with `LocalExtractionError` |
| `ingest_local_file(long_40p)` cold capture | 241.1 ms | 241.1 | 2,818 | `no_op=False`, verified numeric-only |
| `ingest_local_file(long_40p)` unchanged repeat | 226.5 ms | 225.7, 226.5, 229.0 | 2,818 | `no_op=True`, 1 parser worker start per repeat |

- **Parent peak RSS:** 81.3 MB.

## Findings and Decision

1. **Subprocess startup dominates cold PDF intake (~95% of wall time).** Scaling from 2 pages (215.9 ms) to 40 pages (221.3 ms) adds only ~5.4 ms (~0.14 ms/page) in `pypdf` 7.3.0. Nearly the entire ~215 ms cost is launching the memory-limited child Python interpreter and importing `pypdf`.
2. **Decision: keep `pypdf` (no native parser rewrite or new dependency).** Replacing `pypdf` inside the existing memory-confined subprocess would not produce a user-visible speedup on ordinary PDFs and would add cross-platform wheel/maintenance/license risk.
3. **Future repeat-ingest candidate (optional):** Unchanged analyzed repeats pay ~226.5 ms because `ingest_local_file()` runs extraction before checking reuse. If high-frequency repeat batches become a bottleneck, a validated extraction receipt keyed on exact input bytes, extractor version, and extraction settings can bypass the worker on cache hits while falling back to `_pdf_worker.py` on any miss or corruption.
