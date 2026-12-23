# pyright: strict
"""arXiv HTML capture with strict stdlib parsing and PDF fallback signaling.

Security and isolation decision:
- Downloads are bounded under the same guards as arXiv PDF fetches: host
  allowlist (``arxiv.org``, ``www.arxiv.org``), ``/html/`` path prefix, default
  ports only, HTTPS upgrade on every redirect hop, DNS pinning via
  ``resolve_public_ip`` + ``pin_host_to_ip``, ``trust_env=False``, empty
  proxies, at most 5 redirects, 20 MiB byte cap, and 60s timeout.
- Bounded HTML is parsed linearly in-process using stdlib ``html.parser`` (zero
  new dependencies, avoiding the ~215ms PDF child-process startup cost measured
  in #129), capped at 2,000,000 output chars and nesting depth 256.
- Page fetches (HTML and PDF alike) share ``_ARXIV_PAGE_PACER`` honoring
  ``arxiv.org/robots.txt`` (``Allow: /html``, ``Crawl-delay: 15``).
"""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from typing import Protocol

from distill.ingestors.net import NetworkDeadline, NetworkError, pin_host_to_ip, resolve_public_ip
from distill.parsing import parse_ascii_uint

logger = logging.getLogger(__name__)

__all__ = [
    "ARXIV_PAGE_SPACING_SECONDS",
    "ArxivHtmlResult",
    "arxiv_html_url",
    "convert_arxiv_html_to_markdown",
    "fetch_paper_html",
]

ARXIV_PAGE_SPACING_SECONDS = 15.0
_ARXIV_HTML_HOSTS = frozenset({"arxiv.org", "www.arxiv.org"})
_HTML_DOWNLOAD_CAP_BYTES = 20 * 1024 * 1024
_HTML_MAX_REDIRECTS = 5
_HTML_OUTPUT_CHAR_LIMIT = 2_000_000
_MAX_NESTING_DEPTH = 256
_MIN_BODY_CHARS = 500
_MAX_CONVERSION_ERRORS = 3
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_ARXIV_ID_RE = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.\-]*/\d{7})(?:v[1-9]\d*)?$")
_PARA_ID_RE = re.compile(r"^[SA]\d+(?:\.[A-Za-z0-9]+)*\.p\d+$")
_CONVERTER_VERSION_RE = re.compile(r"LaTeXML\s*(?:v?\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)
_FATAL_BANNER_RE = re.compile(
    r"(?:no html for this article|conversion failed|html conversion is not available)",
    re.IGNORECASE,
)


class _ArxivPagePacer:
    """Serialize arxiv.org HTML and PDF fetches with robots.txt Crawl-delay."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_request_at: float | None = None

    def reset(self) -> None:
        with self._lock:
            self._next_request_at = None

    @contextmanager
    def request(self, deadline: NetworkDeadline) -> Generator[None]:
        if not self._lock.acquire(timeout=deadline.remaining()):
            raise NetworkError("arXiv page fetch exceeded its deadline waiting for the page pacer")
        try:
            deadline.remaining()
            if self._next_request_at is not None:
                delay = self._next_request_at - time.monotonic()
                if delay > 0:
                    deadline.sleep(delay)
            try:
                yield
            finally:
                self._next_request_at = time.monotonic() + ARXIV_PAGE_SPACING_SECONDS
        finally:
            self._lock.release()


_ARXIV_PAGE_PACER = _ArxivPagePacer()


@dataclass(frozen=True, slots=True)
class ArxivHtmlResult:
    """Outcome of attempting to capture and convert an arXiv HTML rendition."""

    markdown: str
    converter_version: str = ""
    heading_count: int = 0
    table_count: int = 0
    reference_count: int = 0
    paragraph_id_count: int = 0
    fallback_reason: str = ""

    @property
    def usable(self) -> bool:
        """Whether conversion succeeded cleanly enough to replace flat PDF text."""
        return bool(self.markdown and not self.fallback_reason)


def arxiv_html_url(paper_id: str) -> str:
    """Return the canonical ``https://arxiv.org/html/<id>`` URL, or empty if invalid."""
    cleaned = paper_id.strip()
    if not _ARXIV_ID_RE.fullmatch(cleaned):
        return ""
    return f"https://arxiv.org/html/{cleaned}"


def _is_arxiv_html_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    allowed_port = (
        port is None
        or (parsed.scheme == "https" and port == 443)
        or (parsed.scheme == "http" and port == 80)
    )
    return (
        parsed.scheme in {"http", "https"}
        and allowed_port
        and not parsed.username
        and not parsed.password
        and (parsed.hostname or "").lower() in _ARXIV_HTML_HOSTS
        and parsed.path.startswith("/html/")
    )


def _https_arxiv_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "http":
        return parsed._replace(scheme="https", netloc=parsed.hostname or "").geturl()
    return url


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _format_gfm_table(rows: list[list[str]]) -> str:
    """Render rectangular Markdown pipe table rows, escaping internal pipes."""
    cleaned_rows = [[_collapse_ws(cell).replace("|", "\\|") for cell in row] for row in rows if row]
    if not cleaned_rows:
        return ""
    width = max(len(row) for row in cleaned_rows)
    padded = [row + [""] * (width - len(row)) for row in cleaned_rows]
    lines = ["| " + " | ".join(padded[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


class _ArxivHtmlParser(HTMLParser):
    """Linear stdlib HTML-to-Markdown walker tailored for LaTeXML arXiv articles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.generator = ""
        self.footer_parts: list[str] = []
        self.error_count = 0
        self.heading_count = 0
        self.table_count = 0
        self.paragraph_id_count = 0
        self.references: list[str] = []
        self.blocks: list[str] = []
        self.saw_references_heading = False

        self._depth = 0
        self._skip_depth = 0
        self._footer_skip_level: int | None = None
        self._article_depth = 0
        self._in_body = False
        self._saw_article = False

        self._heading_level = 0
        self._heading_buf: list[str] = []
        self._para_depth = 0
        self._para_id = ""
        self._para_buf: list[str] = []
        self._math_depth = 0
        self._math_display = False
        self._in_tex_annotation = False
        self._tex_buf: list[str] = []

        self._table_depth = 0
        self._table_rows: list[list[str]] = []
        self._cur_row: list[str] | None = None
        self._cell_buf: list[str] | None = None

        self._in_bib_depth = 0
        self._bibitem_depth = 0
        self._bibitem_skip_level: int | None = None
        self._bibitem_buf: list[str] = []

    def _active(self) -> bool:
        return self._skip_depth == 0 and (
            self._article_depth > 0 or (self._in_body and not self._saw_article)
        )

    def _emit_text(self, text: str) -> None:
        if self._heading_level > 0:
            self._heading_buf.append(text)
        elif self._cell_buf is not None:
            self._cell_buf.append(text)
        elif self._bibitem_depth > 0:
            self._bibitem_buf.append(text)
        elif self._para_depth > 0:
            self._para_buf.append(text)

    def _flush_paragraph(self) -> None:
        text = _collapse_ws("".join(self._para_buf))
        self._para_buf = []
        anchor = self._para_id
        self._para_id = ""
        if not text:
            return
        if anchor:
            self.paragraph_id_count += 1
            self.blocks.append(f"<!-- anchor: {anchor} -->\n{text}")
        else:
            self.blocks.append(text)

    def _handle_meta_or_skip(self, tag: str, cls: str, attrs: dict[str, str]) -> bool:
        is_footer = "ltx_page_footer" in cls or tag == "footer"
        if tag in {"script", "style", "nav", "dialog"} or any(
            token in cls
            for token in ("ltx_page_navbar", "ltx_page_footer", "ltx_abstract", "ltx_keywords")
        ):
            self._skip_depth += 1
            if is_footer and self._footer_skip_level is None:
                self._footer_skip_level = self._skip_depth
            return True
        if self._skip_depth > 0:
            self._skip_depth += 1
            return True
        return False

    def _handle_math_start(self, tag: str, attrs: dict[str, str]) -> bool:
        if tag == "math":
            if self._math_depth == 0:
                self._math_display = attrs.get("display", "") == "block"
                self._tex_buf = []
            self._math_depth += 1
            return True
        if self._math_depth > 0:
            if tag == "annotation" and attrs.get("encoding", "").lower() == "application/x-tex":
                self._in_tex_annotation = True
            return True
        return False

    def _handle_table_start(self, tag: str, cls: str) -> bool:
        if tag == "table" and "ltx_equation" not in cls:
            if self._table_depth == 0:
                self._table_rows = []
            self._table_depth += 1
            return True
        if self._table_depth > 0:
            if tag == "tr":
                self._cur_row = []
            elif tag in {"td", "th"}:
                self._cell_buf = []
            return True
        return False

    def _enter_document_region(self, tag: str, cls: str) -> bool:
        if tag == "body":
            self._in_body = True
        if tag == "article" and "ltx_document" in cls:
            self._saw_article = True
            self._article_depth += 1
        elif self._article_depth > 0:
            self._article_depth += 1
        return self._active()

    def _handle_content_start(self, tag: str, cls: str, el_id: str) -> None:
        if tag == "section" and "ltx_bibliography" in cls:
            self._in_bib_depth += 1
        elif self._in_bib_depth > 0 and (tag == "li" or "ltx_bibitem" in cls):
            if self._bibitem_skip_level is None:
                self._bibitem_skip_level = self._depth
            self._bibitem_depth += 1
        elif tag in {"h2", "h3", "h4", "h5", "h6"}:
            self._heading_level = min(int(tag[1]), 4)
            self._heading_buf = []
        elif tag == "div" and "ltx_para" in cls and _PARA_ID_RE.match(el_id):
            self._para_id = el_id
        elif tag == "p":
            if self._para_depth == 0 and _PARA_ID_RE.match(el_id):
                self._para_id = el_id
            self._para_depth += 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS:
            if tag == "meta":
                attr_map = {k.lower(): (v or "") for k, v in attrs}
                if attr_map.get("name", "").lower() == "generator":
                    self.generator = attr_map.get("content", "").strip()
            elif tag == "br" and self._active():
                self._emit_text(" ")
            return
        self._depth += 1
        if self._depth > _MAX_NESTING_DEPTH:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")
        el_id = attr_map.get("id", "")
        if self._handle_meta_or_skip(tag, cls, attr_map):
            return
        if not self._enter_document_region(tag, cls):
            return
        if "ltx_ERROR" in cls or "ltx_missing" in cls:
            self.error_count += 1
        if self._handle_math_start(tag, attr_map) or self._handle_table_start(tag, cls):
            return
        self._handle_content_start(tag, cls, el_id)

    def _handle_math_end(self, tag: str) -> bool:
        if tag == "annotation" and self._in_tex_annotation:
            self._in_tex_annotation = False
            return True
        if tag == "math" and self._math_depth > 0:
            self._math_depth -= 1
            if self._math_depth == 0:
                tex = _collapse_ws("".join(self._tex_buf))
                self._tex_buf = []
                if tex:
                    delim = "$$" if self._math_display else "$"
                    self._emit_text(f" {delim}{tex}{delim} ")
            return True
        return self._math_depth > 0

    def _handle_table_end(self, tag: str) -> bool:
        if self._table_depth == 0:
            return False
        if tag in {"td", "th"} and self._cell_buf is not None:
            if self._cur_row is not None:
                self._cur_row.append("".join(self._cell_buf))
            self._cell_buf = None
        elif tag == "tr" and self._cur_row is not None:
            if any(c.strip() for c in self._cur_row):
                self._table_rows.append(self._cur_row)
            self._cur_row = None
        elif tag == "table":
            self._table_depth -= 1
            if self._table_depth == 0 and self._table_rows:
                rendered = _format_gfm_table(self._table_rows)
                if rendered:
                    self.table_count += 1
                    self.blocks.append(rendered)
                self._table_rows = []
        return True

    def _handle_content_end(self, tag: str) -> None:
        if tag == "section" and self._in_bib_depth > 0:
            self._in_bib_depth -= 1
        elif self._bibitem_skip_level is not None and self._depth < self._bibitem_skip_level:
            self._bibitem_skip_level = None
            self._bibitem_depth = 0
            entry = _collapse_ws("".join(self._bibitem_buf))
            self._bibitem_buf = []
            if entry:
                self.references.append(entry)
        elif tag in {"h2", "h3", "h4", "h5", "h6"} and self._heading_level > 0:
            title = _collapse_ws("".join(self._heading_buf))
            level = self._heading_level
            self._heading_level = 0
            self._heading_buf = []
            if title:
                self.heading_count += 1
                if title.casefold() == "references":
                    self.saw_references_heading = True
                self.blocks.append(f"{'#' * level} {title}")
        elif tag == "p" and self._para_depth > 0:
            self._para_depth -= 1
            if self._para_depth == 0:
                self._flush_paragraph()

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if self._depth > _MAX_NESTING_DEPTH:
            self._depth -= 1
            return
        self._depth = max(0, self._depth - 1)
        if self._skip_depth > 0:
            self._skip_depth -= 1
            if self._footer_skip_level is not None and self._skip_depth < self._footer_skip_level:
                self._footer_skip_level = None
            return
        if self._article_depth > 0:
            self._article_depth -= 1
        if tag == "body":
            self._in_body = False
        if self._handle_math_end(tag) or self._handle_table_end(tag):
            return
        self._handle_content_end(tag)

    def handle_data(self, data: str) -> None:
        if self._footer_skip_level is not None:
            self.footer_parts.append(data)
        if not self._active():
            return
        if self._in_tex_annotation:
            self._tex_buf.append(data)
            return
        if self._math_depth > 0:
            return
        self._emit_text(data)


def convert_arxiv_html_to_markdown(html: str) -> ArxivHtmlResult:
    """Convert bounded arXiv LaTeXML HTML into structured Markdown with anchors."""
    if not html or not html.strip():
        return ArxivHtmlResult(markdown="", fallback_reason="no_sections")
    parser = _ArxivHtmlParser()
    parser.feed(html)
    parser.close()

    converter = parser.generator
    if not converter:
        footer_match = _CONVERTER_VERSION_RE.search(" ".join(parser.footer_parts))
        converter = _collapse_ws(footer_match.group(0)) if footer_match else ""

    if parser.error_count >= _MAX_CONVERSION_ERRORS:
        return ArxivHtmlResult(
            markdown="",
            converter_version=converter,
            heading_count=parser.heading_count,
            table_count=parser.table_count,
            reference_count=len(parser.references),
            paragraph_id_count=parser.paragraph_id_count,
            fallback_reason="conversion_errors",
        )

    blocks = list(parser.blocks)
    if parser.references:
        if not parser.saw_references_heading:
            blocks.append("## References")
        blocks.append("\n".join(f"- {ref}" for ref in parser.references))

    markdown = "\n\n".join(blocks).strip()
    markdown = markdown.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    if len(markdown) > _HTML_OUTPUT_CHAR_LIMIT:
        markdown = markdown[:_HTML_OUTPUT_CHAR_LIMIT]

    if _FATAL_BANNER_RE.search(html[:4000]) and parser.heading_count == 0:
        return ArxivHtmlResult(
            markdown="",
            converter_version=converter,
            fallback_reason="conversion_errors",
        )
    if parser.heading_count == 0:
        return ArxivHtmlResult(
            markdown="",
            converter_version=converter,
            reference_count=len(parser.references),
            fallback_reason="no_sections",
        )
    if len(markdown) < _MIN_BODY_CHARS:
        return ArxivHtmlResult(
            markdown="",
            converter_version=converter,
            heading_count=parser.heading_count,
            table_count=parser.table_count,
            reference_count=len(parser.references),
            paragraph_id_count=parser.paragraph_id_count,
            fallback_reason="too_short",
        )
    return ArxivHtmlResult(
        markdown=markdown,
        converter_version=converter,
        heading_count=parser.heading_count,
        table_count=parser.table_count,
        reference_count=len(parser.references),
        paragraph_id_count=parser.paragraph_id_count,
    )


class _StreamingResponse(Protocol):
    @property
    def status_code(self) -> int: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    def iter_content(self, chunk_size: int = ...) -> Iterable[bytes]: ...


def _read_bounded_html_response(response: _StreamingResponse) -> tuple[str, str]:
    """Read a streaming requests response up to ``_HTML_DOWNLOAD_CAP_BYTES``."""
    if response.status_code >= 400:
        return "", "http_error"
    declared = parse_ascii_uint(response.headers.get("Content-Length") or "")
    if declared is not None and declared > _HTML_DOWNLOAD_CAP_BYTES:
        return "", "oversized"
    buf = BytesIO()
    total = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > _HTML_DOWNLOAD_CAP_BYTES:
            return "", "oversized"
        buf.write(chunk)
    return buf.getvalue().decode("utf-8", errors="replace"), ""


def _resolve_html_redirect(current_url: str, location: str | None) -> str:
    if not location:
        return ""
    next_url = urllib.parse.urljoin(current_url, location)
    return next_url if _is_arxiv_html_url(next_url) else ""


def _download_arxiv_html_text(target_url: str) -> tuple[str, str]:
    """Fetch bounded HTML bytes with allowlist, HTTPS upgrade, DNS pinning, and pacing."""
    import requests

    current_url = target_url
    deadline = NetworkDeadline(
        60.0 + (_HTML_MAX_REDIRECTS + 1) * ARXIV_PAGE_SPACING_SECONDS,
        clock=time.monotonic,
        label="arXiv HTML fetch",
    )
    try:
        with requests.Session() as session:
            session.trust_env = False
            for _ in range(_HTML_MAX_REDIRECTS + 1):
                if not _is_arxiv_html_url(current_url):
                    return "", "invalid_url"
                current_url = _https_arxiv_url(current_url)
                host = urllib.parse.urlparse(current_url).hostname or ""
                pinned_ip = resolve_public_ip(current_url)
                if not host or pinned_ip is None:
                    return "", "network_error"
                with (
                    _ARXIV_PAGE_PACER.request(deadline),
                    pin_host_to_ip(host, pinned_ip),
                    session.get(
                        current_url,
                        timeout=60,
                        stream=True,
                        allow_redirects=False,
                        proxies={"http": "", "https": ""},
                    ) as response,
                ):
                    if 300 <= response.status_code < 400:
                        next_url = _resolve_html_redirect(
                            current_url, response.headers.get("Location")
                        )
                        if not next_url:
                            return "", "redirect_rejected"
                        current_url = next_url
                        continue
                    return _read_bounded_html_response(response)
        return "", "redirect_rejected"
    except Exception as exc:
        logger.debug("arXiv HTML fetch failed (%s): %s", type(exc).__name__, exc)
        return "", "network_error"
    finally:
        deadline.cancel()


def fetch_paper_html(paper_id: str, *, html_url: str = "") -> ArxivHtmlResult:
    """Fetch and convert an arXiv paper's HTML rendition, reporting fallback reasons."""
    target = html_url.strip() if html_url else arxiv_html_url(paper_id)
    if not target:
        return ArxivHtmlResult(markdown="", fallback_reason="invalid_id")
    if not _is_arxiv_html_url(target):
        return ArxivHtmlResult(markdown="", fallback_reason="invalid_url")
    raw_html, err = _download_arxiv_html_text(target)
    if err:
        return ArxivHtmlResult(markdown="", fallback_reason=err)
    return convert_arxiv_html_to_markdown(raw_html)
