# Paper paragraph-precision citations (design note)

Status: design note only -- not implemented. Companion to #143 and
[`evidence-anchors-and-claim-handoff.md`](evidence-anchors-and-claim-handoff.md)
(Phase P1).

## Goal

Move paper citations from artifact-level wiki-links (`[[paper_slug]]`) to
exact, digest-bound paragraph-level receipts without inventing coordinates
that capture did not preserve.

## What Phases 1-4 now make possible

- **#146 (arXiv HTML capture, PR #154):** HTML receipts now preserve section
  headings (`##` / `###` / `####`), GFM pipe tables, `## References` lists, and
  source-native LaTeXML paragraph IDs emitted as HTML comments
  (`<!-- anchor: S1.p1 -->`, `<!-- anchor: S2.SS1.p1 -->`) directly above each
  paragraph. PDF fallbacks remain honest (`source_capture: full_pdf`, optional
  `html_fallback_reason`).
- **#145 (leaf-section BM25 excerpts, PR #152):** `ask` selects populated leaf
  sections via shared `distill/pipeline/_section_rank.py` and records
  `citation_sections` in answer frontmatter, surfacing `"document head"` when
  no section matches.
- **#144 (typed MCP results, PR #151):** every MCP tool returns a concrete
  `MCPToolEnvelope` with a Draft 2020-12 `outputSchema`, closed `outcome`, and
  `isError`. Paragraph anchors can therefore be added as typed optional fields
  on `read_insight` / `ask` payloads rather than encoded into prose strings.

## Proposed additive contract (future work)

1. Bind every anchor to the normalized UTF-8 LF receipt SHA-256 and exact
   Unicode code-point offsets `(start, end)` plus an exact quote (`quote`).
   Never substitute a paragraph ID alone for the quote + digest check.
2. Add optional `native_anchor` metadata when `source_capture == "full_html"`
   (for example `{"scheme": "arxiv-latexml-id", "id": "S2.SS1.p1", "heading_path": [...]}`).
   When `source_capture == "full_pdf"`, omit `native_anchor` and rely strictly
   on the receipt-bound quote and code-point offsets.
3. Fail closed on digest mismatch: if a paper receipt is refreshed or
   re-rendered by a newer LaTeXML version, treat existing anchors as stale
   rather than silently relocating them onto changed bytes.
4. Keep HTML comment anchors (`<!-- anchor: ... -->`) out of visible prose
   while letting Python strip/map them deterministically when validating spans.

## Non-goals and risks

- Do not fabricate paragraph IDs for PDF-only papers.
- Do not treat a valid anchor or matching paragraph ID as semantic entailment;
  semantic verification remains a separate model/checker gate.
- Do not add an external vector store or database; anchors live in plain
  Markdown or companion JSON sidecars under `library/`.
