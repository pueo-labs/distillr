"""Tests for distill.pipeline.analysis.repo (GitHub repo ingest orchestration)."""

from __future__ import annotations

import pytest

from distill.config import DistillConfig
from distill.ingestors.github import RepoRecord
from distill.library.insights import discover_insights
from distill.library.paths import extract_frontmatter
from distill.llm.router import LLM_Response
from distill.pipeline.analysis import repo as repo_mod
from distill.pipeline.costs import CostTracker


def _record(**overrides) -> RepoRecord:
    base = {
        "full_name": "o/r",
        "url": "https://github.com/o/r",
        "description": "A research tool",
        "stars": 1234,
        "forks": 56,
        "open_issues": 7,
        "language": "Python",
        "license_name": "MIT",
        "topics": ["ai"],
        "created_at": "2025-01-02T00:00:00Z",
        "pushed_at": "2026-06-10T00:00:00Z",
        "archived": False,
        "default_branch": "main",
        "readme": "Reaches 72.6 accuracy on the benchmark with 1,234 users.",
        "releases": [{"tag": "v1.0", "name": "", "published_at": "2026-01-01", "body": ""}],
    }
    base.update(overrides)
    return RepoRecord(**base)


@pytest.fixture
def config(tmp_path):
    return DistillConfig(xai_api_key="t", distill_output_dir=tmp_path / "library")


def _patch(monkeypatch, *, insight_text: str):
    monkeypatch.setattr(repo_mod, "fetch_repo", lambda owner, repo: _record())
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text=insight_text, input_tokens=10, output_tokens=5, model="grok-4.3"
        ),
    )


def test_ingest_repo_writes_receipt_and_verified_insight(config, monkeypatch):
    _patch(monkeypatch, insight_text="## Summary\nReaches 72.6 accuracy; 1,234 users.")
    tracker = CostTracker()

    result = repo_mod.ingest_repo(
        "https://github.com/o/r", topic="tkg", config=config, tracker=tracker
    )

    assert result.repo_path.exists()
    receipt = result.repo_path.read_text(encoding="utf-8")
    assert "Stars: 1,234" in receipt and "README" in receipt
    assert result.insights_path is not None and result.insights_path.exists()
    insight = result.insights_path.read_text(encoding="utf-8")
    assert 'source_id: "o/r"' in insight
    assert 'prompt_id: "analysis.github_repo.v1"' in insight
    receipt_frontmatter = extract_frontmatter(receipt)
    insight_frontmatter = extract_frontmatter(insight)
    assert insight_frontmatter["source_receipt"] == result.repo_path.name
    assert insight_frontmatter["source_receipt_sha256"] == receipt_frontmatter["receipt_sha256"]
    # Verify hook ran and the claims ground in the receipt.
    sidecars = list(result.repo_path.parent.glob("*_Verify.json"))
    assert len(sidecars) == 1
    assert tracker.entries[0].call_type == "repo_analysis"


def test_ingest_repo_empty_analysis_keeps_receipt(config, monkeypatch):
    _patch(monkeypatch, insight_text="---\ntitle: x\n---\n\n")

    result = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)

    assert result.insights_path is None
    assert result.skipped_reasons == ["Empty analysis"]
    assert result.repo_path.exists()


def test_ingest_repo_strict_refuses_unsupported_insight(config, monkeypatch):
    _patch(monkeypatch, insight_text="## Summary\nClaims 99.99 accuracy.")
    config.distill_verify = "strict"

    result = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)

    assert result.insights_path is None
    assert result.skipped_reasons and "refused" in result.skipped_reasons[0]
    assert result.repo_path.exists()  # receipt kept


def test_repo_reingest_refusal_invalidates_prior_insight_generation(config, monkeypatch):
    records = iter(
        [
            _record(),
            _record(
                stars=2000,
                pushed_at="2026-07-14T00:00:00Z",
                readme="Now reaches 80.0 accuracy with 2,000 users.",
            ),
        ]
    )
    responses = iter(
        [
            "## Summary\nReaches 72.6 accuracy with 1,234 users.",
            "## Summary\nClaims unsupported 99.99 accuracy.",
        ]
    )
    monkeypatch.setattr(repo_mod, "fetch_repo", lambda owner, repo: next(records))
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text=next(responses),
            input_tokens=10,
            output_tokens=5,
            model="grok-4.3",
        ),
    )
    config.distill_verify = "strict"

    first = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)
    assert first.insights_path is not None
    prior_insight = first.insights_path.read_text(encoding="utf-8")

    second = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)

    assert second.insights_path is None
    assert "Stars: 2,000" in second.repo_path.read_text(encoding="utf-8")
    assert first.insights_path.read_text(encoding="utf-8") == prior_insight
    assert discover_insights(config.topic_dir("tkg")) == []


def test_repo_insight_discovery_rejects_modified_receipt_body(config, monkeypatch):
    _patch(monkeypatch, insight_text="## Summary\nReaches 72.6 accuracy; 1,234 users.")
    result = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)
    assert len(discover_insights(config.topic_dir("tkg"))) == 1

    receipt = result.repo_path.read_text(encoding="utf-8")
    result.repo_path.write_text(
        receipt.replace("Reaches 72.6 accuracy", "Reaches 80.0 accuracy"),
        encoding="utf-8",
    )

    assert discover_insights(config.topic_dir("tkg")) == []


def test_ingest_repo_no_analyze_captures_only(config, monkeypatch):
    monkeypatch.setattr(repo_mod, "fetch_repo", lambda owner, repo: _record())

    result = repo_mod.ingest_repo(
        "https://github.com/o/r", topic="tkg", config=config, analyze=False
    )

    assert result.repo_path.exists()
    assert result.insights_path is None


def test_repo_capture_only_reingest_invalidates_prior_insight_generation(config, monkeypatch):
    records = iter(
        [
            _record(),
            _record(
                stars=2000,
                pushed_at="2026-07-14T00:00:00Z",
                readme="Now reaches 80.0 accuracy with 2,000 users.",
            ),
        ]
    )
    monkeypatch.setattr(repo_mod, "fetch_repo", lambda owner, repo: next(records))
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text="## Summary\nReaches 72.6 accuracy with 1,234 users.",
            input_tokens=10,
            output_tokens=5,
            model="grok-4.3",
        ),
    )

    first = repo_mod.ingest_repo("https://github.com/o/r", topic="tkg", config=config)
    assert first.insights_path is not None
    assert len(discover_insights(config.topic_dir("tkg"))) == 1

    second = repo_mod.ingest_repo(
        "https://github.com/o/r",
        topic="tkg",
        config=config,
        analyze=False,
    )

    assert second.insights_path is None
    assert "Stars: 2,000" in second.repo_path.read_text(encoding="utf-8")
    assert first.insights_path.exists()
    assert discover_insights(config.topic_dir("tkg")) == []


def test_ingest_repo_rejects_bad_url(config):
    with pytest.raises(ValueError, match="GitHub repository URL"):
        repo_mod.ingest_repo("https://example.com/x", topic="tkg", config=config)


def test_ingest_command_routes_github(config, monkeypatch, tmp_path):
    """Dispatcher wiring: `distill ingest <github-url>` reaches the repo adapter."""
    from typer.testing import CliRunner

    from distill import _cli_impl, cli
    from distill.commands import ingest as ingest_cmd_mod

    monkeypatch.setattr(_cli_impl, "get_config", lambda: config)
    monkeypatch.setattr(ingest_cmd_mod, "get_config", lambda: config)
    monkeypatch.setattr(repo_mod, "fetch_repo", lambda owner, repo: _record())
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text="## Summary\nReaches 72.6 accuracy.", input_tokens=1, output_tokens=1, model="m"
        ),
    )

    result = CliRunner().invoke(cli.app, ["ingest", "https://github.com/o/r", "--topic", "tkg"])

    assert result.exit_code == 0, result.output
    assert "Repo" in result.output
    assert "1,234 stars" in result.output


_SHA = "0364b3e06d1c3b91010358658966a9ae79491f15"


def test_ingest_repo_pinned_blob_captures_exact_file_without_readme_downgrade(config, monkeypatch):
    from distill.ingestors.github import RepoBlobRecord

    readme_called = False

    def fail_if_root_fetch(*_args, **_kwargs):
        nonlocal readme_called
        readme_called = True
        raise AssertionError("deep link must never downgrade to fetch_repo")

    blob = RepoBlobRecord(
        full_name="openai/math",
        url=f"https://github.com/openai/math/blob/{_SHA}/papers/CAT%280%29/CONTENTS.md",
        requested_url=f"https://github.com/openai/math/blob/{_SHA}/papers/CAT%280%29/CONTENTS.md",
        ref=_SHA,
        commit_sha=_SHA,
        is_pinned_ref=True,
        path="papers/CAT(0)/CONTENTS.md",
        blob_sha="a" * 40,
        byte_sha256="b" * 64,
        size_bytes=52,
        media_type="text/markdown",
        license_name="MIT",
        content="# Catalogue\n\n764 manuscripts across 382 families.\n",
        locator=f"github:openai/math@{_SHA}:papers/CAT(0)/CONTENTS.md",
    )
    monkeypatch.setattr(repo_mod, "fetch_repo", fail_if_root_fetch)
    monkeypatch.setattr(repo_mod, "fetch_repo_blob", lambda target, requested_url="": blob)
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text="## Summary\nCatalogue lists 764 manuscripts across 382 families.",
            input_tokens=15,
            output_tokens=10,
            model="grok-4.3",
        ),
    )

    result = repo_mod.ingest_repo(
        f"https://github.com/openai/math/blob/{_SHA}/papers/CAT%280%29/CONTENTS.md",
        topic="math",
        config=config,
    )

    assert not readme_called
    assert result.kind == "blob"
    assert result.blob_record == blob
    assert result.repo_path.exists()
    assert result.insights_path is not None and result.insights_path.exists()
    receipt_fm = extract_frontmatter(result.repo_path.read_text(encoding="utf-8"))
    insight_fm = extract_frontmatter(result.insights_path.read_text(encoding="utf-8"))
    assert receipt_fm["github_kind"] == "blob"
    assert receipt_fm["github_commit_sha"] == _SHA
    assert receipt_fm["github_blob_sha"] == "a" * 40
    assert receipt_fm["byte_sha256"] == "b" * 64
    assert receipt_fm["github_path"] == "papers/CAT(0)/CONTENTS.md"
    assert insight_fm["prompt_id"] == "analysis.github_blob.v1"
    assert insight_fm["source_receipt_sha256"] == receipt_fm["receipt_sha256"]


def test_ingest_repo_pdf_preserves_raw_bytes_and_binary_holds_without_llm(config, monkeypatch):
    from distill.ingestors.github import RepoBlobRecord

    pdf_bytes = b"%PDF-1.4\nexact immutable pdf bytes\n"
    pdf_blob = RepoBlobRecord(
        full_name="openai/math",
        url=f"https://github.com/openai/math/blob/{_SHA}/paper.pdf",
        requested_url=f"https://github.com/openai/math/blob/{_SHA}/paper.pdf",
        ref=_SHA,
        commit_sha=_SHA,
        is_pinned_ref=True,
        path="paper.pdf",
        blob_sha="c" * 40,
        byte_sha256="d" * 64,
        size_bytes=len(pdf_bytes),
        media_type="application/pdf",
        license_name="MIT",
        content="Theorem 1 holds for 382 families.",
        raw_bytes=pdf_bytes,
        locator=f"github:openai/math@{_SHA}:paper.pdf",
    )
    monkeypatch.setattr(repo_mod, "fetch_repo_blob", lambda target, requested_url="": pdf_blob)
    pdf_res = repo_mod.ingest_repo(
        f"https://github.com/openai/math/blob/{_SHA}/paper.pdf",
        topic="math",
        config=config,
        analyze=False,
    )
    assert pdf_res.raw_artifact_path is not None
    assert pdf_res.raw_artifact_path.read_bytes() == pdf_bytes
    assert "Preserved raw bytes" in pdf_res.repo_path.read_text(encoding="utf-8")

    # Binary unsupported blob holds without calling llm_call.
    bin_blob = RepoBlobRecord(
        full_name="openai/math",
        url=f"https://github.com/openai/math/blob/{_SHA}/img.png",
        requested_url=f"https://github.com/openai/math/blob/{_SHA}/img.png",
        ref=_SHA,
        commit_sha=_SHA,
        is_pinned_ref=True,
        path="img.png",
        blob_sha="e" * 40,
        byte_sha256="f" * 64,
        size_bytes=12,
        media_type="application/octet-stream",
        license_name="MIT",
        content="",
        supported=False,
        limitations=("Unsupported binary file; raw bytes were held without text decoding.",),
        locator=f"github:openai/math@{_SHA}:img.png",
    )
    monkeypatch.setattr(repo_mod, "fetch_repo_blob", lambda target, requested_url="": bin_blob)
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("LLM must not run on binary blob")),
    )
    bin_res = repo_mod.ingest_repo(
        f"https://github.com/openai/math/blob/{_SHA}/img.png",
        topic="math",
        config=config,
        analyze=True,
    )
    assert bin_res.insights_path is None
    assert bin_res.skipped_reasons and "held without analysis" in bin_res.skipped_reasons[0]


def test_ingest_repo_tree_preview_is_readonly_and_bad_deeplink_writes_nothing(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import _cli_impl, cli
    from distill.commands import ingest as ingest_cmd_mod
    from distill.ingestors.github import GitHubFetchError, RepoTreeEntry, RepoTreeRecord

    # 1. Invalid traversal deep link refuses with zero disk writes.
    with pytest.raises(GitHubFetchError):
        repo_mod.ingest_repo(
            f"https://github.com/openai/math/blob/{_SHA}/../etc/passwd",
            topic="math",
            config=config,
        )
    assert not config.topic_dir("math").exists()

    # 2. Tree preview writes bounded collection receipt with zero LLM calls.
    tree = RepoTreeRecord(
        full_name="openai/math",
        url=f"https://github.com/openai/math/tree/{_SHA}",
        requested_url=f"https://github.com/openai/math/tree/{_SHA}",
        ref=_SHA,
        commit_sha=_SHA,
        is_pinned_ref=True,
        path="",
        tree_sha="",
        license_name="MIT",
        entries=(
            RepoTreeEntry(
                path="CONTENTS.md",
                name="CONTENTS.md",
                entry_type="file",
                size_bytes=4200,
                git_sha="1" * 40,
                media_type="text/markdown",
                supported=True,
                binary_or_unsupported=False,
            ),
            RepoTreeEntry(
                path="figure.png",
                name="figure.png",
                entry_type="file",
                size_bytes=900,
                git_sha="2" * 40,
                media_type="application/octet-stream",
                supported=False,
                binary_or_unsupported=True,
            ),
        ),
        total_entries=2,
        total_bytes=5100,
        truncated=False,
        limitations=(
            "Read-only single-level collection preview; child files were not downloaded.",
        ),
        locator=f"github:openai/math@{_SHA}:/",
    )
    monkeypatch.setattr(repo_mod, "fetch_repo_tree", lambda target, requested_url="": tree)
    monkeypatch.setattr(
        repo_mod,
        "llm_call",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("LLM must not run on tree preview")),
    )
    monkeypatch.setattr(_cli_impl, "get_config", lambda: config)
    monkeypatch.setattr(ingest_cmd_mod, "get_config", lambda: config)

    cli_res = CliRunner().invoke(
        cli.app,
        ["ingest", f"https://github.com/openai/math/tree/{_SHA}", "--topic", "math"],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert "Repo tree" in cli_res.output
    assert "2 entries" in cli_res.output
    receipts = list((config.topic_dir("math") / "repos").rglob("*_Repo.md"))
    assert len(receipts) == 1
    body = receipts[0].read_text(encoding="utf-8")
    assert "`CONTENTS.md`" in body
    assert "unsupported/binary" in body

    # 3. CLI blob ingest displays Repo file and handles empty supported file honestly.
    from distill.ingestors.github import RepoBlobRecord

    empty_blob = RepoBlobRecord(
        full_name="openai/math",
        url=f"https://github.com/openai/math/blob/{_SHA}/empty.md",
        requested_url=f"https://github.com/openai/math/blob/{_SHA}/empty.md",
        ref=_SHA,
        commit_sha=_SHA,
        is_pinned_ref=True,
        path="empty.md",
        blob_sha="9" * 40,
        byte_sha256="0" * 64,
        size_bytes=0,
        media_type="text/markdown",
        license_name="MIT",
        content="",
        supported=True,
        locator=f"github:openai/math@{_SHA}:empty.md",
    )
    monkeypatch.setattr(repo_mod, "fetch_repo_blob", lambda target, requested_url="": empty_blob)
    blob_cli = CliRunner().invoke(
        cli.app,
        [
            "ingest",
            f"https://github.com/openai/math/blob/{_SHA}/empty.md",
            "--topic",
            "math",
            "--no-analyze",
        ],
    )
    assert blob_cli.exit_code == 0, blob_cli.output
    assert "Repo file" in blob_cli.output
