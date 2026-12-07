"""Branch coverage tests for distill.pipeline.analysis.tweet."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from distill.config import DistillConfig
from distill.ingestors.transcribe import TranscriptionResult
from distill.ingestors.x.syndication import TweetRecord
from distill.library.paths import apply_frontmatter, write_markdown_artifact
from distill.llm.router import LLM_Response
from distill.pipeline.analysis import tweet as tweet_mod
from distill.pipeline.analysis.tweet import (
    _commit_completed_tweet_receipt,
    _completed_tweet_replay,
    _existing_tweet_receipt,
    _expanded_vocabulary_hint,
    _legacy_pair_order_is_safe,
    _link_preview_context,
    _migrate_legacy_completed_tweet,
    _quoted_post_context,
    _stable_media_url,
    _tweet_markdown,
    _tweet_source_content_hash,
    _verified_insights_write,
    ingest_tweet,
)
from distill.pipeline.costs import CostTracker


def _tweet(**overrides: Any) -> TweetRecord:
    defaults: dict[str, Any] = {
        "tweet_id": "12345",
        "url": "https://x.com/alice/status/12345",
        "author_name": "Alice",
        "author_handle": "alice",
        "author_verified": True,
        "created_at": "2026-05-16T12:00:00.000Z",
        "text": "Anthropic dropped a Claude workshop",
        "language": "en",
        "like_count": 100,
        "reply_count": 5,
    }
    defaults.update(overrides)
    return TweetRecord(**defaults)


def _fake_llm(text: str = "body", model: str = "grok-4.3"):
    def _call(config: Any, workload_tag: str, prompt: str, **kwargs: Any) -> LLM_Response:
        return LLM_Response(text=text, input_tokens=12, output_tokens=8, model=model)

    return _call


@pytest.mark.parametrize(
    "url",
    [
        "ftp://video.twimg.com/a.mp4",
        "https:///no-host.mp4",
        "https://user@video.twimg.com/a.mp4",
        "https://user:pass@video.twimg.com/a.mp4",
        "https://video.twimg.com:443/a.mp4",
    ],
)
def test_stable_media_url_rejects_disallowed_url_components(url: str) -> None:
    assert _stable_media_url(url) == ""


def test_existing_tweet_receipt_skips_non_matching_source_id(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")
    other_dir = config.topic_dir("ai") / "x" / "bob" / "posts" / "bob-99999"
    other_dir.mkdir(parents=True)
    write_markdown_artifact(
        other_dir,
        "tweet",
        "# Bob\n",
        identity="bob_99999",
        frontmatter={"source_id": "99999"},
    )
    assert _existing_tweet_receipt(config, "ai", "12345") is None


def test_completed_tweet_replay_handles_unreadable_receipt_and_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tweet = _tweet()
    content_hash = _tweet_source_content_hash(tweet)
    post_dir = tmp_path / "post"
    post_dir.mkdir()
    receipt = post_dir / "alice_12345_Tweet.md"
    receipt.write_bytes(b"\xff\xfe")

    assert (
        _completed_tweet_replay(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=False,
            force=False,
        )
        is None
    )

    receipt.write_text(
        apply_frontmatter("# Receipt\n", {"content_hash": content_hash}),
        encoding="utf-8",
    )

    def _raise_oserror(_text: str) -> dict[str, Any]:
        raise OSError("disk read failed")

    monkeypatch.setattr(tweet_mod, "extract_frontmatter", _raise_oserror)
    assert (
        _completed_tweet_replay(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=False,
            force=False,
        )
        is None
    )


def test_completed_tweet_replay_analyze_missing_oserror_and_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tweet = _tweet()
    content_hash = _tweet_source_content_hash(tweet)
    post_dir = tmp_path / "post"
    post_dir.mkdir()
    receipt = write_markdown_artifact(
        post_dir,
        "tweet",
        _tweet_markdown(tweet, ""),
        identity="alice_12345",
        frontmatter={"content_hash": content_hash},
    )

    # Missing insights file returns None.
    assert (
        _completed_tweet_replay(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=True,
            force=False,
        )
        is None
    )

    # Valid insights matching content_hash succeeds and reuses.
    insights = write_markdown_artifact(
        post_dir,
        "insights",
        "Key insight body\n",
        identity="alice_12345",
        frontmatter={"content_hash": content_hash},
    )
    replayed = _completed_tweet_replay(
        tweet,
        post_dir,
        "alice_12345",
        receipt,
        content_hash,
        transcribe=False,
        analyze=True,
        force=False,
    )
    assert replayed is not None
    assert replayed.reused is True
    assert replayed.insights_path == insights

    # OSError while parsing insights frontmatter returns None.
    real_extract = tweet_mod.extract_frontmatter
    calls = {"count": 0}

    def _fail_second_extract(text: str) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("insights read error")
        return real_extract(text)

    monkeypatch.setattr(tweet_mod, "extract_frontmatter", _fail_second_extract)
    assert (
        _completed_tweet_replay(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=True,
            force=False,
        )
        is None
    )


def test_legacy_pair_order_is_safe_checks_readability_timestamps_and_stat_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipt = tmp_path / "receipt.md"
    insights = tmp_path / "insights.md"

    # Missing files return False.
    assert _legacy_pair_order_is_safe(receipt, insights) is False

    # Insights generated_at strictly newer than receipt -> True.
    receipt.write_text(
        apply_frontmatter("body", {"generated_at": "2026-05-01T10:00:00Z"}),
        encoding="utf-8",
    )
    insights.write_text(
        apply_frontmatter("insight", {"generated_at": "2026-05-01T10:05:00Z"}),
        encoding="utf-8",
    )
    assert _legacy_pair_order_is_safe(receipt, insights) is True

    # Insights generated_at older than receipt -> False.
    insights.write_text(
        apply_frontmatter("insight", {"generated_at": "2026-05-01T09:00:00Z"}),
        encoding="utf-8",
    )
    assert _legacy_pair_order_is_safe(receipt, insights) is False

    # OSError while checking stat when generated_at matches -> False.
    insights.write_text(
        apply_frontmatter("insight", {"generated_at": "2026-05-01T10:00:00Z"}),
        encoding="utf-8",
    )
    real_stat = Path.stat

    def _fail_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == insights:
            raise OSError("stat failed")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _fail_stat)
    assert _legacy_pair_order_is_safe(receipt, insights) is False


def test_migrate_legacy_completed_tweet_branches(tmp_path: Path) -> None:
    tweet = _tweet()
    content_hash = _tweet_source_content_hash(tweet)
    post_dir = tmp_path / "post"
    post_dir.mkdir()
    receipt = post_dir / "alice_12345_Tweet.md"

    # 1. Unreadable receipt bytes returns None.
    receipt.write_bytes(b"\xff")
    assert (
        _migrate_legacy_completed_tweet(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=False,
            force=False,
        )
        is None
    )

    # 2. Video tweet with transcribe=True and missing transcript returns None.
    video_tweet = _tweet(video_url="https://video.twimg.com/v/clip.mp4", video_duration_ms=5000)
    receipt.write_text(_tweet_markdown(video_tweet, ""), encoding="utf-8")
    assert (
        _migrate_legacy_completed_tweet(
            video_tweet,
            post_dir,
            "alice_12345",
            receipt,
            _tweet_source_content_hash(video_tweet),
            transcribe=True,
            analyze=False,
            force=False,
        )
        is None
    )

    # 3. Legacy receipt with changed body returns None without stamping hash.
    receipt.write_text(
        apply_frontmatter("# Different body\n", {"source_id": "12345"}),
        encoding="utf-8",
    )
    assert (
        _migrate_legacy_completed_tweet(
            tweet,
            post_dir,
            "alice_12345",
            receipt,
            content_hash,
            transcribe=False,
            analyze=False,
            force=False,
        )
        is None
    )

    # 4. Raw-only (analyze=False) unchanged legacy receipt stamps hash on receipt only.
    receipt.write_text(
        apply_frontmatter(_tweet_markdown(tweet, ""), {"source_id": "12345"}),
        encoding="utf-8",
    )
    migrated = _migrate_legacy_completed_tweet(
        tweet,
        post_dir,
        "alice_12345",
        receipt,
        content_hash,
        transcribe=False,
        analyze=False,
        force=False,
    )
    assert migrated is not None
    assert migrated.reused is True
    assert migrated.insights_path is None
    assert (
        tweet_mod.extract_frontmatter(receipt.read_text(encoding="utf-8")).get("content_hash")
        == content_hash
    )


def test_link_preview_context_handles_untyped_untitled_preview() -> None:
    tweet = _tweet(
        link_preview_type="custom",
        link_preview_title="",
        link_preview_domain="example.com",
        link_preview_url="https://example.com/post",
    )
    rendered = _link_preview_context(tweet)
    assert "- Type:" not in rendered
    assert "- Title:" not in rendered
    assert "- Domain: example.com" in rendered
    assert "- URL: https://example.com/post" in rendered


def test_quoted_post_context_handles_partial_author_and_missing_id_and_url() -> None:
    name_only = _tweet(
        quoted_tweet_status="available",
        quoted_tweet_author_name="Bob",
        quoted_tweet_author_handle="",
        quoted_tweet_id="",
        quoted_tweet_url="",
        quoted_tweet_text="Quoted body",
    )
    rendered_name = _quoted_post_context(name_only)
    assert "- Author: Bob" in rendered_name
    assert "- Post ID:" not in rendered_name
    assert "- Source:" not in rendered_name

    handle_only = _tweet(
        quoted_tweet_status="available",
        quoted_tweet_author_name="",
        quoted_tweet_author_handle="bob_h",
        quoted_tweet_id="",
        quoted_tweet_url="",
        quoted_tweet_text="Quoted body",
    )
    assert "- Author: @bob_h" in _quoted_post_context(handle_only)


def test_tweet_markdown_renders_video_poster() -> None:
    tweet = _tweet(
        video_url="https://video.twimg.com/v/clip.mp4",
        video_poster="https://pbs.twimg.com/poster.jpg",
        video_duration_ms=12500,
    )
    md = _tweet_markdown(tweet, "")
    assert "- Poster: https://pbs.twimg.com/poster.jpg" in md
    assert "- Duration: 12.5s" in md


def test_expanded_vocabulary_hint_records_usage_on_tracker() -> None:
    tracker = CostTracker()
    with patch("distill.pipeline.analysis.tweet.llm_call", _fake_llm("Claude Code, MCP")):
        out = _expanded_vocabulary_hint(_tweet(), tracker=tracker)
    assert out == "Claude Code, MCP"
    assert len(tracker.entries) == 1
    assert tracker.entries[0].call_type == "x_vocab_expand"


def test_verified_insights_write_handles_off_and_strict_refusal(tmp_path: Path) -> None:
    config_off = DistillConfig(distill_output_dir=tmp_path / "lib_off", distill_verify="off")
    post_dir = tmp_path / "post"
    post_dir.mkdir()
    skipped: list[str] = []

    written = _verified_insights_write(
        post_dir,
        "## Summary\n\nVerified body.\n",
        "# Tweet\n",
        config=config_off,
        identity="alice_12345",
        source_name="alice_12345_Tweet.md",
        skipped=skipped,
    )
    assert written is not None and written.exists()
    assert skipped == []

    config_strict = DistillConfig(
        distill_output_dir=tmp_path / "lib_strict", distill_verify="strict"
    )
    post_dir_refused = tmp_path / "post_refused"
    post_dir_refused.mkdir()
    skipped_refused: list[str] = []
    refused = _verified_insights_write(
        post_dir_refused,
        "## Summary\n\nModel achieved 99.9% accuracy on 42 benchmarks.\n",
        "# Tweet\n\nNo numbers in this receipt.\n",
        config=config_strict,
        identity="alice_12345",
        source_name="alice_12345_Tweet.md",
        skipped=skipped_refused,
    )
    assert refused is None
    assert len(skipped_refused) == 1
    assert "refused" in skipped_refused[0]


def test_commit_completed_tweet_receipt_skips_hash_when_video_transcript_missing(
    tmp_path: Path,
) -> None:
    tweet = _tweet(video_url="https://video.twimg.com/v/clip.mp4", video_duration_ms=5000)
    post_dir = tmp_path / "post"
    post_dir.mkdir()
    tweet_md = _tweet_markdown(tweet, "")
    initial_path = write_markdown_artifact(
        post_dir,
        "tweet",
        tweet_md,
        identity="alice_12345",
        frontmatter={"content_hash": ""},
    )
    returned = _commit_completed_tweet_receipt(
        initial_path,
        None,
        None,
        post_dir,
        "alice_12345",
        tweet_md,
        {"content_hash": ""},
        "abc123",
        tweet=tweet,
        transcribe=True,
        analyze=False,
    )
    assert returned == initial_path
    assert not tweet_mod.extract_frontmatter(returned.read_text(encoding="utf-8")).get(
        "content_hash"
    )


def test_ingest_tweet_video_empty_vocab_hint_and_unexpected_video_error_and_no_transcribe(
    tmp_path: Path,
) -> None:
    video_tweet = _tweet(
        tweet_id="55555",
        url="https://x.com/alice/status/55555",
        video_url="https://video.twimg.com/v/clip.mp4",
        video_duration_ms=4000,
    )

    # 1. Empty vocabulary hint still proceeds through transcription.
    config_ok = DistillConfig(distill_output_dir=tmp_path / "lib_ok")

    def _fake_download(_url: str, dest: Path) -> Path:
        dest.write_bytes(b"mp4-bytes")
        return dest

    with (
        patch("distill.pipeline.analysis.tweet.fetch_tweet", return_value=video_tweet),
        patch("distill.pipeline.analysis.tweet.is_reusable_video", return_value=False),
        patch("distill.pipeline.analysis.tweet.download_video", side_effect=_fake_download),
        patch("distill.pipeline.analysis.tweet._vocabulary_hint", return_value=""),
        patch(
            "distill.pipeline.analysis.tweet.transcribe_media",
            return_value=TranscriptionResult(
                text="hello from video",
                provider="local",
                model="whisper-base",
            ),
        ),
    ):
        res_ok = ingest_tweet(
            video_tweet.url,
            "ai",
            config_ok,
            transcribe=True,
            analyze=False,
        )
    assert res_ok.transcript_text == "hello from video"
    assert res_ok.skipped_reasons == []

    # 2. Unexpected error during download_video is caught and recorded in skipped_reasons.
    config_err = DistillConfig(distill_output_dir=tmp_path / "lib_err")
    with (
        patch("distill.pipeline.analysis.tweet.fetch_tweet", return_value=video_tweet),
        patch("distill.pipeline.analysis.tweet.is_reusable_video", return_value=False),
        patch(
            "distill.pipeline.analysis.tweet.download_video",
            side_effect=RuntimeError("network reset"),
        ),
    ):
        res_err = ingest_tweet(
            video_tweet.url,
            "ai",
            config_err,
            transcribe=True,
            analyze=False,
        )
    assert any("video: network reset" in reason for reason in res_err.skipped_reasons)

    # 3. transcribe=False on a video tweet records skip reason.
    config_skip = DistillConfig(distill_output_dir=tmp_path / "lib_skip")
    with patch("distill.pipeline.analysis.tweet.fetch_tweet", return_value=video_tweet):
        res_skip = ingest_tweet(
            video_tweet.url,
            "ai",
            config_skip,
            transcribe=False,
            analyze=False,
        )
    assert "video present but --no-transcribe set" in res_skip.skipped_reasons
