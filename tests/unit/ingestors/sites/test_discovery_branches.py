"""Branch-coverage unit tests for distill.ingestors.sites.discovery."""

from __future__ import annotations

import io

import pytest

from distill.ingestors.net import NetworkDeadline, NetworkError
from distill.ingestors.sites import discovery as discovery_mod
from distill.ingestors.sites.discovery import (
    LandingParseLimit,
    _AnchorParser,
    _candidate_urls_from_landing,
    _candidate_urls_from_sitemaps,
    _clean_lastmod,
    _dedupe_landing_candidates,
    _fetch_text,
    _label_from_url,
    _LandingPageCandidate,
    _normalize_source,
    _parse_sitemap,
    _try_fetch,
    discover_trusted_site_seeds,
)


class _FakeHttpResponse:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


@pytest.mark.parametrize(
    ("kwargs", "expected_fragment"),
    [
        ({"max_events": 0}, "event budget"),
        ({"max_depth": 0}, "nesting depth budget"),
        ({"max_anchors": -1}, "anchor budget"),
        ({"max_anchor_text_chars": 0}, "anchor text budget"),
        ({"max_attributes": 0}, "attribute budget"),
        ({"max_href_chars": -5}, "href budget"),
    ],
)
def test_anchor_parser_rejects_non_positive_budgets(
    kwargs: dict[str, int],
    expected_fragment: str,
) -> None:
    with pytest.raises(ValueError, match=expected_fragment):
        _AnchorParser(**kwargs)


def test_anchor_parser_enforces_attribute_and_href_budgets() -> None:
    attr_parser = _AnchorParser(max_attributes=1)
    with pytest.raises(LandingParseLimit, match="attribute budget"):
        attr_parser.feed('<a href="/ok" class="extra">link</a>')

    href_parser = _AnchorParser(max_href_chars=5)
    with pytest.raises(LandingParseLimit, match="href budget"):
        href_parser.feed('<a href="/too-long">link</a>')


def test_anchor_parser_handles_empty_href_stray_endtag_and_text_cap() -> None:
    parser = _AnchorParser(max_anchor_text_chars=5)
    parser.feed(
        "</a>"
        '<a class="nav" title="no-href">Ignored</a>'
        '<a href="">Empty href</a>'
        '<div><div><a href="/a">12345<span>67890</span></a></div></div>'
    )
    parser.close()

    assert parser.links == [("/a", "12345", False)]


def test_discover_trusted_site_seeds_zero_max_candidates() -> None:
    result = discover_trusted_site_seeds(
        ["https://example.com/docs"],
        topic="agents",
        max_candidates=0,
        fetch_text=lambda _url: pytest.fail("fetch_text must not run when max_candidates <= 0"),
    )

    assert result.seeds == []
    assert result.source_count == 0
    assert result.fetched_sitemaps == 0
    assert result.fetched_landing_pages == 0


def test_discover_trusted_site_seeds_default_fetch_uses_deadline_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancelled: list[bool] = []
    seen_deadlines: list[NetworkDeadline | None] = []

    class _TrackedDeadline(NetworkDeadline):
        def cancel(self) -> None:
            cancelled.append(True)
            super().cancel()

    def fake_safe_urlopen(
        req: object,
        *,
        timeout: float,
        retries: int,
        deadline: NetworkDeadline | None,
    ) -> _FakeHttpResponse:
        seen_deadlines.append(deadline)
        url = getattr(req, "full_url", "")
        if url.endswith("/sitemap.xml"):
            body = b"<urlset><url><loc>https://example.com/docs/intro</loc></url></urlset>"
        else:
            body = b""
        return _FakeHttpResponse(body)

    monkeypatch.setattr(discovery_mod, "NetworkDeadline", _TrackedDeadline)
    monkeypatch.setattr(discovery_mod, "safe_urlopen", fake_safe_urlopen)
    monkeypatch.setattr(
        discovery_mod,
        "is_public_web_url",
        lambda url: url.startswith("https://example.com"),
    )

    result = discover_trusted_site_seeds(
        ["https://example.com/docs"],
        topic="agents",
        max_candidates=1,
    )

    assert [seed.url for seed in result.seeds] == ["https://example.com/docs/intro"]
    assert result.fetched_sitemaps == 1
    assert result.fetched_landing_pages == 0
    assert seen_deadlines and all(d is not None for d in seen_deadlines)
    assert cancelled == [True]


def test_discover_trusted_site_seeds_stops_across_sources_and_skips_seen_source_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        discovery_mod,
        "is_public_web_url",
        lambda url: url.startswith("https://"),
    )
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        if url == "https://first.example.com/sitemap.xml":
            return (
                "<urlset>"
                "<url><loc>https://first.example.com/docs</loc></url>"
                "<url><loc>https://first.example.com/docs/a</loc></url>"
                "</urlset>"
            )
        return ""

    result_cap = discover_trusted_site_seeds(
        ["https://first.example.com/docs", "https://second.example.com/docs"],
        topic="agents",
        max_candidates=2,
        fetch_text=fetch,
    )
    assert [seed.url for seed in result_cap.seeds] == [
        "https://first.example.com/docs",
        "https://first.example.com/docs/a",
    ]
    assert not any("second.example.com" in url for url in fetched)

    # When source_url is already present from sitemap and remaining is not reached,
    # landing is fetched (empty) and source_url is not duplicated in fallback.
    result_no_dup = discover_trusted_site_seeds(
        ["https://first.example.com/docs"],
        topic="agents",
        max_candidates=5,
        fetch_text=fetch,
    )
    assert [seed.url for seed in result_no_dup.seeds] == [
        "https://first.example.com/docs",
        "https://first.example.com/docs/a",
    ]
    assert result_no_dup.fetched_landing_pages == 0


def test_candidate_urls_from_sitemaps_skips_untrusted_and_duplicate_nested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reject sitemap_index.xml via is_public_web_url to exercise the untrusted-sitemap skip.
    monkeypatch.setattr(
        discovery_mod,
        "is_public_web_url",
        lambda url: (
            url.startswith("https://example.com/") and not url.endswith("/sitemap_index.xml")
        ),
    )
    sitemap_index = """
    <sitemapindex>
      <sitemap><loc>https://other.example.com/foreign.xml</loc></sitemap>
      <sitemap><loc>https://example.com/sitemap.xml</loc></sitemap>
      <sitemap><loc>https://example.com/child.xml</loc></sitemap>
      <sitemap><loc>https://example.com/child.xml</loc></sitemap>
    </sitemapindex>
    """
    child_sitemap = "<urlset><url><loc>https://example.com/docs/page</loc></url></urlset>"
    responses = {
        "https://example.com/sitemap.xml": sitemap_index,
        "https://example.com/child.xml": child_sitemap,
    }

    urls, fetched = _candidate_urls_from_sitemaps(
        "https://example.com/docs",
        fetch_text=lambda url: responses.get(url, ""),
        max_sitemaps=4,
    )

    assert [candidate.url for candidate in urls] == ["https://example.com/docs/page"]
    assert fetched == 2


def test_candidate_urls_from_landing_returns_empty_on_empty_fetch() -> None:
    result = _candidate_urls_from_landing(
        "https://example.com/docs",
        fetch_text=lambda _url: "",
    )
    assert result.urls == []
    assert result.landing_fetches == 0


def test_dedupe_landing_candidates_keeps_existing_toc_over_duplicate_landing() -> None:
    candidates = [
        _LandingPageCandidate("https://example.com/docs/a", "TOC A", "toc link"),
        _LandingPageCandidate("https://example.com/docs/a?utm_source=x", "Body A", "landing link"),
        _LandingPageCandidate("https://example.com/docs/b", "Body B1", "landing link"),
        _LandingPageCandidate("https://example.com/docs/b", "Body B2", "landing link"),
    ]
    deduped = _dedupe_landing_candidates(candidates)

    assert [(c.url, c.label, c.source_hint) for c in deduped] == [
        ("https://example.com/docs/a", "TOC A", "toc link"),
        ("https://example.com/docs/b", "Body B1", "landing link"),
    ]


def test_parse_sitemap_handles_zero_limit_non_url_children_missing_loc_and_cap() -> None:
    assert _parse_sitemap("<urlset></urlset>", max_entries=0) == ([], [])

    xml = """
    <urlset>
      <note>ignored child</note>
      <url>
        <changefreq>daily</changefreq>
      </url>
      <url>
        <loc>https://example.com/one</loc>
        <priority>0.8</priority>
        <lastmod>June 2026 release notes with extra trailing metadata text</lastmod>
      </url>
      <url>
        <loc>https://example.com/two</loc>
      </url>
    </urlset>
    """
    nested, entries = _parse_sitemap(xml, max_entries=1)

    assert nested == []
    assert len(entries) == 1
    assert entries[0].url == "https://example.com/one"
    assert entries[0].freshness_hint == "June 2026 release notes with ext"


def test_clean_lastmod_non_iso_truncates_at_32_chars() -> None:
    assert _clean_lastmod("   ") == ""
    assert _clean_lastmod("2026-07-04T10:00:00Z") == "2026-07-04"
    assert _clean_lastmod("  " + "x" * 40) == "x" * 32


def test_normalize_source_and_label_from_url_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        discovery_mod,
        "is_public_web_url",
        lambda url: url.startswith("https://example.com"),
    )

    assert _normalize_source("   ") == ""
    assert _normalize_source("ftp://example.com/docs") == ""
    assert _normalize_source("https:///no-host") == ""
    assert _normalize_source("http://example.com/docs/") == "https://example.com/docs"
    assert _label_from_url("https://example.com/") == "example.com"


def test_fetch_text_and_try_fetch_enforce_byte_cap_and_handle_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(discovery_mod, "_MAX_FETCH_BYTES", 8)

    monkeypatch.setattr(
        discovery_mod,
        "safe_urlopen",
        lambda req, timeout, retries, deadline: _FakeHttpResponse(b"hello!"),
    )
    assert _fetch_text("https://example.com/ok") == "hello!"

    monkeypatch.setattr(
        discovery_mod,
        "safe_urlopen",
        lambda req, timeout, retries, deadline: _FakeHttpResponse(b"0123456789"),
    )
    with pytest.raises(ValueError, match="exceeds"):
        _fetch_text("https://example.com/too-big")

    for exc in (
        NetworkError("offline", url="https://example.com"),
        OSError("io"),
        UnicodeError("bad encoding"),
        ValueError("too big"),
    ):

        def _boom(_url: str, err: Exception = exc) -> str:
            raise err

        assert _try_fetch(_boom, "https://example.com") == ""

    deadline = NetworkDeadline(5.0, label="test")
    try:
        monkeypatch.setattr(
            discovery_mod,
            "safe_urlopen",
            lambda req, timeout, retries, deadline: _FakeHttpResponse(b"ok"),
        )
        assert _fetch_text("https://example.com/ok", deadline=deadline) == "ok"
    finally:
        deadline.cancel()
