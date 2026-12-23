# Bounded agent search loop over lexical search (design note)

Status: design note only -- not implemented. Companion to #143,
[`ask-loop.md`](ask-loop.md), and the agentic master plan's bounded
reconciliation pattern (P4).

## Goal

Let `distill ask` optionally run a small, auditable multi-step search loop
over the existing whole-word BM25 corpus search when a single query pass
misses relevant evidence, while keeping the product promise unchanged: one
question in, one grounded answer artifact out, no chat loop, no embeddings,
and no vector index.

## What Phases 1-4 now make possible

- **#147 (retrieval benchmark + RRF query variants, PR #153):**
  `distill/eval/ask_retrieval.py` gives a regression-tested 36-case known-item
  benchmark (`R@1`, `R@6`, `MRR`, `nDCG@10`, `sec@6`) across real and expanded
  corpora. `fuse_search_results_rrf()` (`k=60`, original weighted `2.0`,
  variants `1.0`) and `retrieval_queries` frontmatter already exist in
  `distill/pipeline/ask.py`, with opt-in `queries` in MCP `ask` and `--query`
  in CLI `ask`.
- **#145 (leaf-section BM25 excerpts, PR #152):** focused section excerpts
  prevent wasted loop turns reading the document head of long receipts, and
  `citation_sections` makes `"document head"` fallbacks observable to the
  stopping rule.
- **#146 (arXiv HTML capture, PR #154):** sectioned paper receipts give later
  iterations real `##`/`###` headings and tables to pull on follow-up queries.
- **#144 (typed MCP results, PR #151):** closed `outcome` (`ok`, `empty`,
  `refused`, `degraded`, `error`), `retryable`, `requires_approval`, and
  `isError` let an agent caller loop deterministically over `find_insights`,
  `read_insight`, and `ask` without scraping text.

## Proposed bounded P4 shape (future work)

1. Hard deterministic limits owned by Python:
   - max search rounds (for example `<= 3`),
   - max unique queries per round (reuse `MAX_ASK_EXTRA_QUERIES`),
   - max total retrieved excerpts and total prompt chars (`<= 6 x 6,000`),
   - hard wall-clock and dollar budget authorization via the existing
     `ask` workflow budget and `CostTracker`.
2. Each round lets the model return structured JSON only: either
   `{"action": "answer"}` or `{"action": "search", "queries": [...], "reason": "..."}`
   grounded strictly in what was already observed. Python validates, caps,
   deduplicates, refuses over-budget steps, and fuses via
   `fuse_search_results_rrf()`.
3. Record the full step ledger (`round`, `queries`, `artifact_paths`,
   `sections_seen`, `stop_reason`) in the answer artifact receipt so every
   extra lookup is inspectable.
4. Keep the existing single-pass `ask` as the default until a loop arm clearly
   beats Arm 2 (caller-supplied RRF variants) on the `#147` benchmark plus a
   harder multi-hop corpus without exceeding acceptable local latency.

## Non-goals and risks

- Local latency matters: our `#147` probe showed a single extra `qwen3.6:27b`
  query-variant pass took >17s/call on the test host, so any multi-round loop
  must be strictly opt-in and benchmarked with `distill bench`.
- Guard against spurious expansion terms diluting BM25 scores (keep the
  original question weighted 2x in RRF and preserve exact phrase/`-exclude`
  syntax).
- Not a persistent chat session, not an embedding index, and not permission to
  promote answers without invariant 8 strict verification.
