# Web Desk Automated Accessibility and QA Review (0.20.15)

Date: 2026-12-07
Scope: Local web desk (`distill view`, 14 routes) and standalone HTML export
(`distill dashboard`, 1 file), audited in headless Chromium via Playwright on
Windows (`Python 3.15.2`, `playwright 1.65.3`).

This receipt records automated browser accessibility, keyboard, responsive,
print, contrast, and security-confinement checks. It does **not** replace live
manual screen-reader sessions (NVDA, VoiceOver, JAWS); those remain tracked
under the 1.0 operator-accessibility gate in [`ROADMAP.md`](../../ROADMAP.md).

## Routes audited (15 total)

- `/` (Dashboard)
- `/topics` (Topics index, including direct-ingested topics not registered in `library.json`)
- `/topics/ai` (Topic detail with Trust Strip, Evidence tab, CLI chips, verification pills)
- `/topics/papers-only` (Direct-ingested paper-only topic verifying smart default tab)
- `/topics/ai/papers/paper-alpha` (Paper detail reader, Split View toggle, Prev/Next pager)
- `/topics/ai/papers/paper-beta?split=1` (Paper detail direct Split View deep link)
- `/topics/ai/channels/Lab` (Channel detail with verification status filter pills)
- `/topics/ai/channels/Lab/videos/vid-01` (Video detail reader and transcript search)
- `/topics/ai/sites/docs.example.org` (Site overview with verification status filter pills)
- `/topics/ai/sites/docs.example.org/pages/guide?split=1` (Site page direct Split View deep link)
- `/evidence` (Evidence & Trust desk with contested credal bounds and flagged claims)
- `/search?q=credal&origin=source` (BM25 search with origin filter and `<mark>` highlights)
- `/costs` (Cost ledger and rollups)
- `/watchlist` (Channel and topic watches)
- Standalone `distill dashboard` HTML export (`file://.../dashboard.html`)

## Defects found and fixed during audit

1. **Duplicate `<h1>` elements from Markdown bodies (`distill/web/server.py`)**:
   Markdown `# Heading` lines inside rendered insights, syntheses, and papers
   produced extra `<h1>` elements alongside the page header `<h1>`. Fixed by
   demoting rendered Markdown `<h1>` tags to `<h2>` inside `md_filter` after
   `nh3.clean`.
2. **Skipped heading level `h1 -> h3` on verification callouts (`paper_detail.html`,
   `video_detail.html`, `site_page_detail.html`)**: changed `<h3>Flagged
   verification items</h3>` to `<h2>`.
3. **Keyboard chord collision (`g s` vs `s` Split View in `app.js`)**: on paper,
   video, and site page readers, pressing `g` then `s` toggled Split View
   instead of navigating to `/search`. Fixed by evaluating `g <key>` chords
   before single-key shortcuts.
4. **Shortcuts firing behind open dialogs (`app.js`)**: global shortcuts only
   checked `#command-palette.open` and could fire while Appearance Studio or
   Keyboard Shortcuts dialogs were open. Fixed by guarding on
   `document.querySelector("dialog[open]")`.
5. **Command Palette WAI-ARIA 1.2 combobox semantics (`base.html`, `app.js`)**:
   added `role="combobox"`, `aria-expanded`, `aria-controls="palette-results"`,
   `aria-autocomplete="list"`, option IDs with `aria-activedescendant`,
   synchronous reset on `cancel` (Escape) and `close`, focus restoration to the
   opening trigger, and `.palette-empty` so empty-state messages are never
   selectable options.
6. **Direct-ingested corpus visibility (`server.py`, `topics.py`, `search.py`,
   `evidence.py`)**: switched read-only web inventory routes from
   `Library.get_topics()` to `Library.get_corpus_topics()` so paper-only and
   site-only topics appear in the sidebar, `/topics`, `/search`, `/api/search`,
   and `/evidence` without requiring a YouTube channel in `library.json`.
7. **Per-segment route confinement and response headers (`topics.py`,
   `channels.py`, `papers.py`, `videos.py`, `sites.py`, `server.py`)**: added
   `confine_subdir` checks on `{topic}` and `{channel}` segments alongside
   existing leaf confinement, plus `X-Content-Type-Options: nosniff` and
   `X-Frame-Options: DENY`.
8. **Nested button and HTMX focus-disruption fixes (`theme-init.js`, `app.js`)**:
   prevented `attachCopyButtons` from injecting a duplicate `<button>` inside
   clickable CLI chips or fenced `<pre>` blocks, added `htmx:beforeRequest`
   suppression when editing an input or viewing an open `<dialog>`, and wired
   consistent focus restoration on close for Appearance Studio, Command Palette,
   and Keyboard Shortcuts modals.

## Verification summary (post-fix)

| Check | Result |
|---|---|
| Console errors across all 15 views | 0 |
| Uncaught page errors across all 15 views | 0 |
| Failed network requests across all 15 views | 0 |
| Strictly one `<h1>` and zero skipped heading levels | Pass (15/15) |
| `<main id="main-content" tabindex="-1">` and skip link | Pass (15/15) |
| Non-empty accessible names on visible buttons and links | Pass (15/15) |
| Visible tables carry `<caption>` and `<th scope="col">` | Pass (15/15) |
| Command Palette combobox (`aria-expanded`, `aria-activedescendant`, Escape reset) | Pass |
| Modal keyboard guard (Appearance Studio blocks `g e` chord) | Pass |
| Flagged claim `?split=1` deep link from `/evidence` opens Split View | Pass |
| `g s` chord on Split View reader navigates to `/search` | Pass |
| `s` toggles Split View and `[` / `]` navigates sibling sources | Pass |
| Verification filter pills and empty-filter status notice | Pass |
| Mobile viewport (`390x844`) zero horizontal overflow + slide-over drawer | Pass |
| `@media print` hides sidebar chrome | Pass |
| `forced-colors: active` and `prefers-reduced-motion: reduce` render cleanly | Pass |
| All 12 built-in themes WCAG 4.5:1 / 3:1 contrast validation (`test_themes.py`) | Pass (House Dark/Light: 0 repairs) |

## Remaining manual assistive-technology work before 1.0

- Manual screen-reader walkthrough with NVDA (Windows) and VoiceOver (macOS)
  covering live announcements, tab panels, and modal focus return.
- Live owner-authorized paper, video, and site operator journeys with recorded
  cost, retry, and resume receipts.
