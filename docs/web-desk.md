# Local Web Desk and Standalone Dashboard

`distill view` runs a read-only loopback web desk directly over your plain-Markdown
`library/` directory. `distill dashboard` writes a self-contained single-file HTML
snapshot sharing the same theme tokens, contrast checks, and layout styles.

Native files under `library/` remain the sole source of truth. Both views incur
`$0.00` model spend and never edit corpus files.

```bash
distill view                          # Start local server on 127.0.0.1:8899
distill view --port 9000 --no-browser # Bind custom loopback port without opening a tab
distill dashboard --output desk.html  # Write standalone HTML snapshot
```

## Core workflows

### 1. Triage and resume from Dashboard (`/`)

- **Hero Quick Search** runs deterministic whole-word BM25 search across every
  topic in `library/` (including direct-ingested paper-only and site-only topics
  not registered in `library.json`).
- **Jump Back In** surfaces the four most recently updated syntheses, reports,
  briefs, and papers with 1-click navigation.
- **Bento KPI header** summarizes topics, captured sources, compiled outputs, and
  30-day spend alongside Watchlist and Needs Attention queues.

### 2. Audit corpus trust and disagreement (`/evidence`, `g e`)

The Evidence & Trust desk reuses the deterministic audit rollups (`$0` spend):

- **Verified Insights %**: proportion of canonical insights with clean,
  content-bound verification sidecars.
- **Contested Concepts & Disagreement**: credal bounds separating `confirmed
  disagreement` from `possible disagreement` (neutral ambiguity).
- **Flagged Verification Claims**: every unsupported claim links straight into
  side-by-side **Split View** (`?split=1`) on the exact source paper, video, or
  site page so you can verify the receipt immediately.
- **Per-topic Trust Strip**: topic pages display verification coverage, flagged
  claims, contested concepts, and a dedicated `Evidence` tab (`#view=evidence`).

### 3. Read and verify receipts side by side

Paper, video, and site page detail views share an editorial reading shell:

- **Split View (`S`)**: compares Insights on the left against the verbatim Source
  Paper, Transcript, or Captured Content on the right without switching tabs.
- **Sequential Triage (`[` / `]`)**: move to the previous or next sibling paper,
  video, or captured page without bouncing back to the parent table.
- **Focus Mode (`F`)** and **Serif / Sans** prose toggle with a 68ch reading
  measure, 2px scroll progress hairline, sticky Table of Contents with scroll-spy,
  and 1-click Copy buttons on fenced code blocks.
- **CLI and agent handoff**: 1-click `Copy path` copies the corpus-relative
  artifact path (`library/...`) for immediate CLI or agent prompts, and topic
  headers offer clickable CLI command chips.
- **Verification status filters**: filter Topic Papers, Channel Videos, and Site
  Pages by `All`, `Verified`, `Flagged`, or `Unchecked` combined with live text
  filtering.

### 4. Instant BM25 search (`Ctrl+K`, `/`, `/search`)

- **Command Palette (`Ctrl+K` / `Cmd+K` / `/`)**: jump to views or topics, run
  quick actions (Dark/Light mode, Appearance Studio, Focus, Split View), or
  search the local corpus live via `GET /api/search`.
- **Full Search Workspace (`/search`)**: filter by topic, artifact type, and
  **origin** (`All origins`, `Source only`, `Derived only`) with safe
  HTML-escaped `<mark>` term highlighting in result previews.

## Keyboard shortcuts

Press `?` anywhere in the desk to open the shortcuts reference dialog.

| Shortcut | Action |
|---|---|
| `Ctrl K` / `Cmd K` / `/` | Open Command Palette and live BM25 search |
| `g d` | Go to Dashboard |
| `g t` | Go to Topics |
| `g e` | Go to Evidence & Trust |
| `g s` | Go to Corpus Search |
| `g c` | Go to Costs & Ledger |
| `g w` | Go to Watchlist |
| `s` | Toggle side-by-side Split View on source readers |
| `f` | Toggle Focus reading mode |
| `[` / `]` | Previous / next sibling source |
| `?` | Open Keyboard Shortcuts dialog |
| `Esc` | Close active dialog, mobile drawer, or Focus mode |

## Appearance, responsive layout, and print

- **Monochrome-first defaults**: House Dark (`#0c0d0f` obsidian canvas) and House
  Light (`#f8f8f7` alabaster canvas) reserve semantic color for verification
  statuses, flagged claims, contested bounds, and focus outlines. Ten additional
  built-in palettes and custom TOML themes are available in Appearance Studio.
  See [Appearance and themes](themes.md).
- **Responsive mobile drawer**: viewports at or below `860px` collapse the
  sidebar into a sticky header bar and slide-over drawer with backdrop and
  `Escape` focus restoration.
- **Editorial print stylesheet (`@media print`)**: printing or saving any
  synthesis, report, brief, paper reader, evidence desk, or standalone dashboard
  to PDF strips navigation chrome and renders clean black-on-white typography.

## Security and accessibility boundaries

- **Loopback-only binding and Host validation**: non-loopback `Host` headers are
  refused with HTTP 400 to prevent DNS rebinding.
- **Strict sanitization and CSP**: rendered Markdown passes through `nh3`
  stripping `<script>`, event handlers, and `<img>` tags (preventing zero-click
  exfiltration beacons). Responses enforce `script-src 'self'`,
  `object-src 'none'`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`,
  `X-Content-Type-Options: nosniff`, and `X-Frame-Options: DENY`.
- **Per-segment path confinement**: every dynamic route segment (`{topic}`,
  `{channel}`, `{slug}`, `{site}`, `{page}`) is resolved strictly inside its
  parent directory under `library/`.
- **Accessibility**: single `<h1>` per page (Markdown `#` headings demoted to
  `<h2>`), skip-to-content link, WAI-ARIA 1.2 combobox/listbox semantics with
  `aria-activedescendant` in the Command Palette, polite `aria-live` status
  announcements, keyboard-navigable tabs, `prefers-reduced-motion: reduce`, and
  Windows High Contrast `forced-colors: active` support. See the
  [automated accessibility review receipt](performance/accessibility-review-0.20.15.md).
