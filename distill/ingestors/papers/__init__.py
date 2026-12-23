"""Papers ingestor — arXiv search and PDF extraction."""

from distill.ingestors.papers.arxiv import (
    ARXIV_API,
    PaperRecord,
    build_paper_document,
    fetch_arxiv_paper,
    fetch_paper_pdf_text,
    parse_arxiv_id,
    search_arxiv,
    search_arxiv_multi,
    search_arxiv_papers,
)
from distill.ingestors.papers.arxiv_html import (
    ArxivHtmlResult,
    arxiv_html_url,
    convert_arxiv_html_to_markdown,
    fetch_paper_html,
)

__all__ = [
    "ARXIV_API",
    "ArxivHtmlResult",
    "PaperRecord",
    "arxiv_html_url",
    "build_paper_document",
    "convert_arxiv_html_to_markdown",
    "fetch_arxiv_paper",
    "fetch_paper_html",
    "fetch_paper_pdf_text",
    "parse_arxiv_id",
    "search_arxiv",
    "search_arxiv_multi",
    "search_arxiv_papers",
]
