"""Tests for distill.ingestors.github.fetch (URL parsing + REST capture)."""

from __future__ import annotations

import base64
import hashlib
import io
import json

import pytest

from distill.ingestors.github import fetch as fetch_mod
from distill.ingestors.github import fetch_repo, parse_github_url
from distill.ingestors.net import NetworkError


class TestParseGitHubUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/blisspixel/distillr",
            "https://www.github.com/blisspixel/distillr",
            "https://github.com:443/blisspixel/distillr",
            "github.com/blisspixel/distillr",
            "https://github.com/blisspixel/distillr.git",
            "https://github.com/blisspixel/distillr/tree/main/docs",
        ],
    )
    def test_accepts_repo_url_shapes(self, url):
        assert parse_github_url(url) == ("blisspixel", "distillr")

    @pytest.mark.parametrize(
        "url",
        [
            "https://gist.github.com/karpathy/442a6bf",
            "https://github.com/blisspixel",  # owner only
            "https://github.com/orgs/anthropics/repositories",  # reserved path
            "https://example.com/blisspixel/distillr",
            "https://user@github.com/blisspixel/distillr",
            "https://github.com.evil.example/blisspixel/distillr",
            "https://github.com/bad owner/repo",
        ],
    )
    def test_rejects_non_repo_urls(self, url):
        assert parse_github_url(url) is None


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_api(monkeypatch, responses: dict[str, object]):
    """Map api path suffixes to JSON payloads (or HTTP status codes).

    Status codes surface as ``NetworkError`` carrying ``status_code`` — the way
    the real ``safe_urlopen`` wraps every HTTP/network failure. (It never lets a
    raw ``urllib.error.HTTPError`` escape, so mocking that would test a path that
    cannot occur in production.)
    """

    def fake_urlopen(request, timeout=30):
        path = request.full_url.removeprefix("https://api.github.com")
        for suffix, payload in responses.items():
            if path == suffix:
                if isinstance(payload, int):
                    raise NetworkError(f"HTTP {payload} from {path}: err", status_code=payload)
                return _FakeResponse(json.dumps(payload).encode("utf-8"))
        raise NetworkError(f"HTTP 404 from {path}: not found", status_code=404)

    monkeypatch.setattr(fetch_mod, "safe_urlopen", fake_urlopen)


_META = {
    "full_name": "o/r",
    "html_url": "https://github.com/o/r",
    "description": "A tool",
    "stargazers_count": 1234,
    "forks_count": 56,
    "open_issues_count": 7,
    "language": "Python",
    "license": {"spdx_id": "MIT"},
    "topics": ["ai", "research"],
    "created_at": "2025-01-02T00:00:00Z",
    "pushed_at": "2026-06-10T00:00:00Z",
    "archived": False,
    "default_branch": "main",
}


class TestFetchRepo:
    def test_happy_path_assembles_record(self, monkeypatch):
        readme_b64 = base64.b64encode(b"# Title\n\nDoes 3 things.").decode()
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                "/repos/o/r/readme": {"content": readme_b64},
                "/repos/o/r/releases?per_page=5": [
                    {
                        "tag_name": "v1.0",
                        "name": "First",
                        "published_at": "2026-01-01T00:00:00Z",
                        "body": "notes",
                    }
                ],
            },
        )

        record = fetch_repo("o", "r")

        assert record.full_name == "o/r"
        assert record.stars == 1234
        assert record.license_name == "MIT"
        assert "Does 3 things" in record.readme
        assert record.releases[0]["tag"] == "v1.0"
        assert "Stars: 1,234" in record.metadata_block()
        assert "v1.0 First" in record.releases_block()

    def test_missing_readme_and_releases_are_not_fatal(self, monkeypatch):
        _fake_api(monkeypatch, {"/repos/o/r": _META, "/repos/o/r/readme": 404})
        record = fetch_repo("o", "r")
        assert record.readme == ""
        assert record.releases == []

    def test_missing_repo_raises_clean_error(self, monkeypatch):
        _fake_api(monkeypatch, {"/repos/o/r": 404})
        with pytest.raises(fetch_mod.GitHubFetchError, match="Not found"):
            fetch_repo("o", "r")

    def test_rate_limit_suggests_token(self, monkeypatch):
        _fake_api(monkeypatch, {"/repos/o/r": 403})
        with pytest.raises(fetch_mod.GitHubFetchError, match="GITHUB_TOKEN"):
            fetch_repo("o", "r")

    def test_token_header_attached_when_env_set(self, monkeypatch):
        seen = {}

        def fake_urlopen(request, timeout=30):
            seen["auth"] = request.headers.get("Authorization", "")
            return _FakeResponse(json.dumps(_META).encode("utf-8"))

        monkeypatch.setattr(fetch_mod, "safe_urlopen", fake_urlopen)
        monkeypatch.setenv("GITHUB_TOKEN", "tok123")
        fetch_repo("o", "r")
        assert seen["auth"] == "Bearer tok123"

    def test_malformed_counts_do_not_crash(self, monkeypatch):
        meta = dict(_META)
        meta["stargazers_count"] = "1,234"
        meta["forks_count"] = True
        meta["open_issues_count"] = -3
        _fake_api(monkeypatch, {"/repos/o/r": meta})

        record = fetch_repo("o", "r")

        assert record.stars == 0
        assert record.forks == 0
        assert record.open_issues == 0


_PINNED_SHA = "0364b3e06d1c3b91010358658966a9ae79491f15"
_ALT_SHA = "1111111111111111111111111111111111111111"


def _git_blob_oid(raw: bytes) -> str:
    framed = b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw
    return hashlib.sha1(framed, usedforsecurity=False).hexdigest()


class TestParseGitHubTarget:
    def test_preserves_repo_blob_and_tree_intent(self):
        root = fetch_mod.parse_github_target("https://github.com/openai/math")
        assert root.kind == "repo"
        assert (root.owner, root.repo) == ("openai", "math")
        assert root.ref == "" and root.path == ""

        blob = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/CONTENTS.md"
        )
        assert blob.kind == "blob"
        assert blob.ref == _PINNED_SHA
        assert blob.is_pinned_commit is True
        assert blob.path == "CONTENTS.md"

        nested = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/blob/{_PINNED_SHA.upper()}/papers/CAT%280%29_groups/family026/corollary.lean"
        )
        assert nested.kind == "blob"
        assert nested.ref == _PINNED_SHA
        assert nested.is_pinned_commit is True
        assert nested.path == "papers/CAT(0)_groups/family026/corollary.lean"

        literal_parens = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/papers/CAT(0)/paper.pdf"
        )
        assert literal_parens.path == "papers/CAT(0)/paper.pdf"

        tree_root = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/tree/{_PINNED_SHA}"
        )
        assert tree_root.kind == "tree"
        assert tree_root.path == ""
        assert tree_root.is_pinned_commit is True

        tree_sub = fetch_mod.parse_github_target(
            "https://github.com/openai/math/tree/main/papers/CAT%280%29"
        )
        assert tree_sub.kind == "tree"
        assert tree_sub.ref == "main"
        assert tree_sub.is_pinned_commit is False
        assert tree_sub.path == "papers/CAT(0)"

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/openai/math",
            "https://github.com/openai",
            "https://github.com/openai/math\n",
        ],
    )
    def test_rejects_non_github_urls_with_value_error(self, url):
        with pytest.raises(ValueError, match="GitHub repository URL"):
            fetch_mod.parse_github_target(url)

    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/openai/math/issues/1",
            "https://github.com/openai/math/pull/2",
            "https://github.com/openai/math/blob",
            "https://github.com/openai/math/tree",
            "https://github.com/openai/math/blob/main",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/../secret.txt",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/%2e%2e/secret.txt",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/a%2fb.txt",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/a%5cb.txt",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/./file.md",
            "https://github.com/openai/math/blob/bad~ref/file.md",
            "https://github.com/openai/math/blob/bad.lock/file.md",
            "https://github.com/openai/math/blob/feat%2Fbranch/file.md",
            "https://github.com/openai/math/blob/" + ("a" * 257) + "/file.md",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/" + ("a/" * 65) + "file.md",
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/" + ("x" * 1025),
        ],
    )
    def test_refuses_malformed_traversal_and_oversized_deep_links(self, url):
        with pytest.raises(fetch_mod.GitHubFetchError):
            fetch_mod.parse_github_target(url)


class TestFetchRepoBlobAndTree:
    def test_fetch_pinned_blob_markdown_and_nested_lean(self, monkeypatch):
        import hashlib

        raw = b"# Catalogue\n\n764 manuscripts across 382 families.\n"
        blob_oid = _git_blob_oid(raw)
        _fake_api(
            monkeypatch,
            {
                "/repos/openai/math": _META,
                f"/repos/openai/math/contents/papers/CAT%280%29/corollary.lean?ref={_PINNED_SHA}": {
                    "type": "file",
                    "sha": blob_oid,
                    "size": len(raw),
                    "encoding": "base64",
                    "content": base64.b64encode(raw).decode("ascii"),
                },
            },
        )
        target = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/blob/{_PINNED_SHA}/papers/CAT%280%29/corollary.lean"
        )
        blob = fetch_mod.fetch_repo_blob(target)

        assert blob.commit_sha == _PINNED_SHA
        assert blob.is_pinned_ref is True
        assert blob.blob_sha == blob_oid
        assert blob.byte_sha256 == hashlib.sha256(raw).hexdigest()
        assert blob.size_bytes == len(raw)
        assert blob.media_type == "text/x-lean"
        assert blob.license_name == "MIT"
        assert blob.supported is True
        assert blob.truncated is False
        assert blob.limitations == ()
        assert blob.content == raw.decode("utf-8")
        assert blob.locator == f"github:openai/math@{_PINNED_SHA}:papers/CAT(0)/corollary.lean"
        assert blob.byte_sha256 in blob.metadata_block()

    def test_fetch_blob_resolves_branch_and_tag_and_refuses_ambiguous_ref(self, monkeypatch):
        raw = b"theorem foo : True := trivial\n"
        encoded = base64.b64encode(raw).decode("ascii")

        # 1. Ambiguous ref matches both branch and tag -> explicit refusal.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/git/ref/heads/v1": {"object": {"sha": _PINNED_SHA, "type": "commit"}},
                "/repos/o/r/git/ref/tags/v1": {"object": {"sha": _ALT_SHA, "type": "commit"}},
            },
        )
        ambig = fetch_mod.parse_github_target("https://github.com/o/r/blob/v1/doc.md")
        with pytest.raises(fetch_mod.GitHubFetchError, match="Ambiguous GitHub ref"):
            fetch_mod.fetch_repo_blob(ambig)

        # 2. Branch ref resolves cleanly and records mutable-ref limitation.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/git/ref/heads/main": {"object": {"sha": _PINNED_SHA, "type": "commit"}},
                "/repos/o/r": _META,
                f"/repos/o/r/contents/doc.md?ref={_PINNED_SHA}": {
                    "type": "file",
                    "sha": _git_blob_oid(raw),
                    "size": len(raw),
                    "encoding": "base64",
                    "content": encoded,
                },
            },
        )
        branch_target = fetch_mod.parse_github_target("https://github.com/o/r/blob/main/doc.md")
        blob = fetch_mod.fetch_repo_blob(branch_target)
        assert blob.commit_sha == _PINNED_SHA
        assert blob.is_pinned_ref is False
        assert any("mutable" in note for note in blob.limitations)

        # 3. Annotated tag dereferences through commits API.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/git/ref/tags/v2": {"object": {"sha": "c" * 40, "type": "tag"}},
                "/repos/o/r/commits/v2": {"sha": _ALT_SHA},
                "/repos/o/r": _META,
                f"/repos/o/r/contents/doc.md?ref={_ALT_SHA}": {
                    "type": "file",
                    "sha": _git_blob_oid(raw),
                    "size": len(raw),
                    "encoding": "base64",
                    "content": encoded,
                },
            },
        )
        tag_target = fetch_mod.parse_github_target("https://github.com/o/r/blob/v2/doc.md")
        assert fetch_mod.fetch_repo_blob(tag_target).commit_sha == _ALT_SHA

        # 4. Lightweight tag resolves directly.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/git/ref/tags/v3": {"object": {"sha": _ALT_SHA, "type": "commit"}},
                "/repos/o/r": _META,
                f"/repos/o/r/contents/doc.md?ref={_ALT_SHA}": {
                    "type": "file",
                    "sha": _git_blob_oid(raw),
                    "size": len(raw),
                    "encoding": "base64",
                    "content": encoded,
                },
            },
        )
        light_tag = fetch_mod.parse_github_target("https://github.com/o/r/blob/v3/doc.md")
        assert fetch_mod.fetch_repo_blob(light_tag).commit_sha == _ALT_SHA

        # 5. Short SHA falls back to commits API; invalid commit SHA raises.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/commits/0364b3e": {"sha": "not-a-sha"},
            },
        )
        short_target = fetch_mod.parse_github_target("https://github.com/o/r/blob/0364b3e/doc.md")
        with pytest.raises(fetch_mod.GitHubFetchError, match="exact commit SHA"):
            fetch_mod.fetch_repo_blob(short_target)

    def test_fetch_blob_pdf_binary_git_blob_fallback_and_errors(self, monkeypatch):
        pdf_bytes = b"%PDF-1.4\nfake pdf payload\n"
        blob_oid = _git_blob_oid(pdf_bytes)
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                f"/repos/o/r/contents/paper.pdf?ref={_PINNED_SHA}": {
                    "type": "file",
                    "sha": blob_oid,
                    "size": len(pdf_bytes),
                    "encoding": "none",
                    "content": "",
                },
                f"/repos/o/r/git/blobs/{blob_oid}": {
                    "content": base64.b64encode(pdf_bytes).decode("ascii"),
                    "encoding": "base64",
                },
            },
        )
        monkeypatch.setattr(
            fetch_mod,
            "extract_pdf_text_bounded",
            lambda path, *, max_chars, max_pages: "Extracted Theorem 1 from PDF.",
        )
        pdf_target = fetch_mod.parse_github_target(
            f"https://github.com/o/r/blob/{_PINNED_SHA}/paper.pdf"
        )
        pdf_blob = fetch_mod.fetch_repo_blob(pdf_target)
        assert pdf_blob.media_type == "application/pdf"
        assert pdf_blob.raw_bytes == pdf_bytes
        assert pdf_blob.content == "Extracted Theorem 1 from PDF."
        assert pdf_blob.supported is True

        # PDF extraction failure holds raw PDF without inventing content.
        monkeypatch.setattr(
            fetch_mod,
            "extract_pdf_text_bounded",
            lambda path, *, max_chars, max_pages: (_ for _ in ()).throw(RuntimeError("corrupt")),
        )
        failed_pdf = fetch_mod.fetch_repo_blob(pdf_target)
        assert failed_pdf.supported is False
        assert failed_pdf.content == ""
        assert failed_pdf.raw_bytes == pdf_bytes
        assert any("PDF text extraction failed" in note for note in failed_pdf.limitations)

        # Binary file is held without decoding.
        bin_bytes = b"\x89PNG\r\n\x1a\n\x00\x00binary"
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                f"/repos/o/r/contents/img.png?ref={_PINNED_SHA}": {
                    "type": "file",
                    "sha": _git_blob_oid(bin_bytes),
                    "size": len(bin_bytes),
                    "encoding": "base64",
                    "content": base64.b64encode(bin_bytes).decode("ascii"),
                },
            },
        )
        bin_target = fetch_mod.parse_github_target(
            f"https://github.com/o/r/blob/{_PINNED_SHA}/img.png"
        )
        bin_blob = fetch_mod.fetch_repo_blob(bin_target)
        assert bin_blob.supported is False
        assert bin_blob.content == ""
        assert bin_blob.media_type == "application/octet-stream"

        # Directory at /blob URL, symlink entry, and oversized file all fail explicitly.
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                f"/repos/o/r/contents/dir?ref={_PINNED_SHA}": [
                    {"type": "file", "path": "dir/a.md"}
                ],
                f"/repos/o/r/contents/link?ref={_PINNED_SHA}": {"type": "symlink", "sha": blob_oid},
                f"/repos/o/r/contents/huge.md?ref={_PINNED_SHA}": {
                    "type": "file",
                    "sha": blob_oid,
                    "size": 5_000_000,
                    "encoding": "base64",
                    "content": "",
                },
            },
        )
        with pytest.raises(fetch_mod.GitHubFetchError, match="directory, not a file"):
            fetch_mod.fetch_repo_blob(
                fetch_mod.parse_github_target(f"https://github.com/o/r/blob/{_PINNED_SHA}/dir")
            )
        with pytest.raises(fetch_mod.GitHubFetchError, match="Unsupported GitHub entry type"):
            fetch_mod.fetch_repo_blob(
                fetch_mod.parse_github_target(f"https://github.com/o/r/blob/{_PINNED_SHA}/link")
            )
        with pytest.raises(fetch_mod.GitHubFetchError, match="safety limit"):
            fetch_mod.fetch_repo_blob(
                fetch_mod.parse_github_target(f"https://github.com/o/r/blob/{_PINNED_SHA}/huge.md")
            )

    def test_fetch_tree_returns_bounded_collection_preview_and_refuses_file(self, monkeypatch):
        _fake_api(
            monkeypatch,
            {
                "/repos/openai/math": _META,
                f"/repos/openai/math/contents?ref={_PINNED_SHA}": [
                    {
                        "path": "CONTENTS.md",
                        "name": "CONTENTS.md",
                        "type": "file",
                        "size": 4200,
                        "sha": "1" * 40,
                    },
                    {"path": "papers", "name": "papers", "type": "dir", "size": 0, "sha": "2" * 40},
                    {
                        "path": "logo.png",
                        "name": "logo.png",
                        "type": "file",
                        "size": 900,
                        "sha": "3" * 40,
                    },
                    {"path": "ext", "name": "ext", "type": "submodule", "size": 0, "sha": "4" * 40},
                ],
                f"/repos/openai/math/contents/CONTENTS.md?ref={_PINNED_SHA}": {
                    "type": "file",
                    "path": "CONTENTS.md",
                },
            },
        )
        tree_target = fetch_mod.parse_github_target(
            f"https://github.com/openai/math/tree/{_PINNED_SHA}"
        )
        tree = fetch_mod.fetch_repo_tree(tree_target)
        assert tree.commit_sha == _PINNED_SHA
        assert tree.total_entries == 4
        assert tree.total_bytes == 5100
        assert tree.truncated is False
        assert [e.path for e in tree.entries] == ["CONTENTS.md", "ext", "logo.png", "papers"]
        by_path = {e.path: e for e in tree.entries}
        assert by_path["CONTENTS.md"].supported is True
        assert by_path["papers"].entry_type == "dir"
        assert by_path["logo.png"].binary_or_unsupported is True
        assert by_path["ext"].binary_or_unsupported is True
        assert "Unsupported/binary: 2" in tree.metadata_block()

        with pytest.raises(fetch_mod.GitHubFetchError, match="file, not a directory"):
            fetch_mod.fetch_repo_tree(
                fetch_mod.parse_github_target(
                    f"https://github.com/openai/math/tree/{_PINNED_SHA}/CONTENTS.md"
                )
            )

    def test_fetch_blob_and_tree_edge_cases(self, monkeypatch):
        # Wrong target kind guards.
        root = fetch_mod.parse_github_target("https://github.com/o/r")
        with pytest.raises(fetch_mod.GitHubFetchError, match="/blob/"):
            fetch_mod.fetch_repo_blob(root)
        with pytest.raises(fetch_mod.GitHubFetchError, match="/tree/"):
            fetch_mod.fetch_repo_tree(root)

        # Oversized API response rejected.
        monkeypatch.setattr(
            fetch_mod,
            "safe_urlopen",
            lambda req, timeout=30: _FakeResponse(b"x" * 20),
        )
        with pytest.raises(fetch_mod.GitHubFetchError, match="safety cap"):
            fetch_mod._get_json("/repos/o/r", max_bytes=10)

        # Non-dict metadata raises cleanly.
        _fake_api(monkeypatch, {"/repos/o/r": []})
        with pytest.raises(fetch_mod.GitHubFetchError, match="Unexpected metadata shape"):
            fetch_mod._fetch_repo_license("o", "r")

        # Invalid base64, missing content, empty git blob, decoded size overflow.
        with pytest.raises(fetch_mod.GitHubFetchError, match="invalid base64"):
            fetch_mod._decode_base64_payload("!!!not-base64", "a.md")
        with pytest.raises(fetch_mod.GitHubFetchError, match="decodable content"):
            fetch_mod._acquire_blob_bytes(
                "o", "r", {"size": 10}, rel_path="a.md", blob_sha="", max_bytes=100
            )
        _fake_api(monkeypatch, {"/repos/o/r/git/blobs/abc": {"content": ""}})
        with pytest.raises(fetch_mod.GitHubFetchError, match="had no content"):
            fetch_mod._acquire_blob_bytes(
                "o", "r", {"size": 10}, rel_path="a.md", blob_sha="abc", max_bytes=100
            )
        big = base64.b64encode(b"a" * 20).decode("ascii")
        with pytest.raises(fetch_mod.GitHubFetchError, match="safety limit"):
            fetch_mod._acquire_blob_bytes(
                "o",
                "r",
                {"size": 5, "encoding": "base64", "content": big},
                rel_path="a.md",
                blob_sha="",
                max_bytes=10,
            )

        # Media type inference and text extraction edge cases.
        assert fetch_mod._infer_media_type("unknown.dat", None) == ("text/plain", True)
        assert fetch_mod._infer_media_type("unknown.dat", b"a\x00b") == (
            "application/octet-stream",
            False,
        )
        assert fetch_mod._infer_media_type("unknown.dat", b"\xff\xfe") == (
            "application/octet-stream",
            False,
        )
        assert fetch_mod._infer_media_type("unknown.dat", b"plain utf-8") == ("text/plain", True)

        # NUL and non-UTF-8 on known text extension, plus text and PDF truncation.
        assert (
            fetch_mod._extract_blob_content(
                "a.md", b"hi\x00there", media_type="text/markdown", is_supported=True
            )[1]
            is False
        )
        assert (
            fetch_mod._extract_blob_content(
                "a.md", b"\xff\xfe", media_type="text/markdown", is_supported=True
            )[1]
            is False
        )
        monkeypatch.setattr(fetch_mod, "_MAX_BLOB_TEXT_CHARS", 10)
        txt, ok, trunc, lims = fetch_mod._extract_blob_content(
            "a.md", b"0123456789abcdef", media_type="text/markdown", is_supported=True
        )
        assert ok and trunc and txt == "0123456789" and lims
        monkeypatch.setattr(
            fetch_mod,
            "extract_pdf_text_bounded",
            lambda path, *, max_chars, max_pages: "0123456789abcdef",
        )
        ptxt, pok, ptrunc, plims = fetch_mod._extract_blob_content(
            "a.pdf", b"%PDF-1.4\n", media_type="application/pdf", is_supported=True
        )
        assert pok and ptrunc and ptxt == "0123456789" and plims

        # Mutable tree + capped tree entries.
        monkeypatch.setattr(fetch_mod, "_MAX_TREE_ENTRIES", 2)
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r/git/ref/heads/main": {"object": {"sha": _PINNED_SHA, "type": "commit"}},
                "/repos/o/r": _META,
                f"/repos/o/r/contents/sub?ref={_PINNED_SHA}": [
                    {
                        "path": f"sub/f{i}.md",
                        "name": f"f{i}.md",
                        "type": "file",
                        "size": 10,
                        "sha": "1" * 40,
                    }
                    for i in range(3)
                ],
            },
        )
        tree_target = fetch_mod.parse_github_target("https://github.com/o/r/tree/main/sub")
        tree = fetch_mod.fetch_repo_tree(tree_target)
        assert tree.truncated is True
        assert len(tree.entries) == 2
        assert tree.total_entries == 3
        assert any("mutable" in note for note in tree.limitations)
        assert any("capped" in note for note in tree.limitations)
        assert fetch_mod._extract_ref_object_sha(None) == ("", "")
        assert fetch_mod._extract_ref_object_sha({"object": "bad"}) == ("", "")


class TestBlobIdentityBinding:
    @pytest.mark.parametrize(
        ("overlay", "reason"),
        [
            ({"sha": "../elsewhere"}, "valid Git blob OID"),
            ({"sha": "a" * 40}, "does not match its Git blob OID"),
            ({"size": True}, "valid declared byte size"),
            ({"size": "12"}, "valid declared byte size"),
            ({"size": -1}, "valid declared byte size"),
            ({"size": None}, "valid declared byte size"),
            ({"size": 1}, "does not match its declared byte size"),
        ],
    )
    def test_invalid_inline_identity_is_refused(self, monkeypatch, overlay, reason):
        raw = b"exact source\n"
        payload = {
            "type": "file",
            "sha": _git_blob_oid(raw),
            "size": len(raw),
            "encoding": "base64",
            "content": base64.b64encode(raw).decode("ascii"),
        }
        payload.update(overlay)
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                f"/repos/o/r/contents/source.md?ref={_PINNED_SHA}": payload,
            },
        )
        target = fetch_mod.parse_github_target(
            f"https://github.com/o/r/blob/{_PINNED_SHA}/source.md"
        )
        with pytest.raises(fetch_mod.GitHubFetchError, match=reason):
            fetch_mod.fetch_repo_blob(target)

    def test_fallback_identity_and_empty_blob(self, monkeypatch):
        raw = b"exact source\n"
        oid = _git_blob_oid(raw)
        path = f"/repos/o/r/contents/source.md?ref={_PINNED_SHA}"
        fallback = f"/repos/o/r/git/blobs/{oid}"
        payload = {"type": "file", "sha": oid, "size": len(raw), "encoding": "none"}
        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                path: payload,
                fallback: {"content": base64.b64encode(b"wrong source\n").decode("ascii")},
            },
        )
        target = fetch_mod.parse_github_target(
            f"https://github.com/o/r/blob/{_PINNED_SHA}/source.md"
        )
        with pytest.raises(fetch_mod.GitHubFetchError, match="does not match its Git blob OID"):
            fetch_mod.fetch_repo_blob(target)

        _fake_api(
            monkeypatch,
            {
                "/repos/o/r": _META,
                path: payload,
                fallback: {"content": base64.b64encode(raw).decode("ascii")},
            },
        )
        assert fetch_mod.fetch_repo_blob(target).content == raw.decode("ascii")

        for encoding in ("base64", "none"):
            empty_oid = _git_blob_oid(b"")
            _fake_api(
                monkeypatch,
                {
                    "/repos/o/r": _META,
                    path: {
                        "type": "file",
                        "sha": empty_oid,
                        "size": 0,
                        "encoding": encoding,
                        "content": "",
                    },
                    f"/repos/o/r/git/blobs/{empty_oid}": {"content": ""},
                },
            )
            result = fetch_mod.fetch_repo_blob(target)
            assert result.size_bytes == 0
            assert result.blob_sha == empty_oid
            assert result.byte_sha256 == hashlib.sha256(b"").hexdigest()
