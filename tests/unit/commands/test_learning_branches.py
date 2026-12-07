"""Branch and boundary tests for distill.commands._learning."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from distill.commands import _learning as learning
from distill.config import DistillConfig
from distill.ingestors.youtube.discovery import VideoInfo
from distill.llm.router import LLM_Response
from distill.pipeline.costs import CostTracker
from distill.pipeline.ranking import RankedPaper


def _video(
    video_id: str,
    *,
    title: str = "Video",
    upload_date: str = "20260420",
    duration: int = 600,
    channel: str = "Channel",
    published_at: str = "",
    view_count: int = 100,
) -> VideoInfo:
    return VideoInfo(
        video_id=video_id,
        title=title,
        upload_date=upload_date,
        duration=duration,
        url=f"https://www.youtube.com/watch?v={video_id}",
        channel_name=channel,
        published_at=published_at,
        view_count=view_count,
    )


def _ranked_video(video: VideoInfo, score: float, rationale: str = "fit") -> SimpleNamespace:
    return SimpleNamespace(video=video, final_score=score, rationale=rationale)


def test_query_strings_from_response_text_handles_non_dict_non_list_and_blank_items() -> None:
    assert learning._query_strings_from_response_text('["not", "a", "dict"]') == []
    assert learning._query_strings_from_response_text('{"queries": "not-a-list"}') == []
    assert learning._query_strings_from_response_text(
        '{"queries": [" alpha ", "", "   ", 42, null, "beta"]}'
    ) == ["alpha", "beta"]


def test_expand_learning_queries_skips_llm_when_disabled_or_unavailable(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = False

    def fail_llm(*args: Any, **kwargs: Any) -> list[str]:
        nonlocal called
        called = True
        return ["should-not-run"]

    monkeypatch.setattr(learning, "_llm_expand_learning_queries", fail_llm)

    assert learning._expand_learning_queries("http://example.com/watch?v=1") == [
        "http://example.com/watch?v=1"
    ]
    disabled = learning._expand_learning_queries("rust async", config, expand=False)
    assert disabled == ["rust async"]
    assert called is False

    monkeypatch.setattr(learning, "model_available", lambda _tag: False)
    unavailable = learning._expand_learning_queries("rust async", config, expand=True)
    assert unavailable == ["rust async"]
    assert called is False


def test_expand_learning_queries_keeps_heuristics_when_llm_returns_empty(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(learning, "model_available", lambda _tag: True)
    monkeypatch.setattr(learning, "_llm_expand_learning_queries", lambda *a, **kw: [])

    result = learning._expand_learning_queries("sql indexing", config, expand=True)

    assert result == ["sql indexing"]


def test_heuristic_learning_queries_covers_singular_intent_only_and_plain_queries() -> None:
    singular = learning._heuristic_learning_queries("sqlite best practice", skeptical=False)
    assert "sqlite architecture best practices" in singular
    assert "sqlite architecture" in singular
    assert "sqlite walkthrough" in singular
    assert all("debunk" not in item for item in singular)

    intent_only = learning._heuristic_learning_queries("best practices guide", skeptical=False)
    assert intent_only[0] == "best practices guide"
    assert "architecture best practices guide" in intent_only
    assert " walkthrough" not in intent_only

    plain = learning._heuristic_learning_queries("wasm runtime", skeptical=False)
    assert plain == ["wasm runtime"]

    noise_only_skeptical = learning._heuristic_learning_queries("leak analysis", skeptical=True)
    assert "leak analysis source code" in noise_only_skeptical


def test_llm_expand_learning_queries_covers_no_tracker_empty_plain_and_unterminated_fence(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    responses = iter(
        [
            LLM_Response(text="", input_tokens=5, output_tokens=0, model="test"),
            LLM_Response(
                text='{"queries": ["plain-q"]}', input_tokens=5, output_tokens=4, model="test"
            ),
            LLM_Response(
                text='```json\n{"queries": ["open-fence-q"]}',
                input_tokens=5,
                output_tokens=4,
                model="test",
            ),
        ]
    )
    monkeypatch.setattr(learning, "llm_call", lambda *args, **kwargs: next(responses))

    assert learning._llm_expand_learning_queries("topic", config, tracker=None) == []
    assert learning._llm_expand_learning_queries("topic", config, tracker=None) == ["plain-q"]
    assert learning._llm_expand_learning_queries("topic", config, tracker=None) == ["open-fence-q"]


def test_dedupe_query_strings_skips_blanks_and_case_insensitive_duplicates() -> None:
    assert learning.dedupe_query_strings(["", "  ", "Rust Async", "rust async", "  Go  "]) == [
        "Rust Async",
        "Go",
    ]


def test_expand_paper_queries_handles_blank_and_disabled_expansion(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert learning.expand_paper_queries("   ", config) == []

    monkeypatch.setattr(
        learning,
        "_llm_expand_paper_queries",
        lambda *a, **kw: pytest.fail("LLM should not be invoked when expand=False"),
    )
    assert learning.expand_paper_queries("  graph   rag  ", config, expand=False) == ["graph rag"]


def test_llm_expand_paper_queries_covers_no_tracker_empty_and_fenced_variants(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    responses = iter(
        [
            LLM_Response(text="", input_tokens=4, output_tokens=0, model="test"),
            LLM_Response(
                text='```json\n{"queries": ["fenced-paper"]}\n```',
                input_tokens=4,
                output_tokens=3,
                model="test",
            ),
            LLM_Response(
                text='```json\n{"queries": ["unclosed-paper"]}',
                input_tokens=4,
                output_tokens=3,
                model="test",
            ),
        ]
    )
    monkeypatch.setattr(learning, "llm_call", lambda *args, **kwargs: next(responses))

    assert learning._llm_expand_paper_queries("rag", config, tracker=None) == []
    assert learning._llm_expand_paper_queries("rag", config, tracker=None) == ["fenced-paper"]
    assert learning._llm_expand_paper_queries("rag", config, tracker=None) == ["unclosed-paper"]


def test_replace_case_insensitive_returns_original_when_target_absent() -> None:
    assert learning._replace_case_insensitive("python async", "rust", "go") == "python async"


def test_window_helpers_and_default_report_focus() -> None:
    assert learning._effective_days(3, None) == 3
    assert learning._effective_days(1, 30) == 2
    assert learning._effective_days(5, 6) == 5
    assert learning._effective_days(0, 0) == 1

    assert learning._window_label(7, None) == "7 days"
    assert learning._window_label(7, 12) == "12 hours"

    assert learning._default_report_focus("ai", skeptical=False) is None
    focus = learning._default_report_focus("ai", skeptical=True)
    assert focus is not None
    assert "ai" in focus


def test_filter_recent_candidates_handles_stale_published_at_recent_upload_date_and_hours() -> None:
    now = datetime.now()
    stale_iso = (now - timedelta(days=30)).isoformat()
    recent_upload = (now - timedelta(days=1)).strftime("%Y%m%d")
    stale_upload = (now - timedelta(days=30)).strftime("%Y%m%d")

    stale_published = _video("stale-pub", published_at=stale_iso, upload_date=recent_upload)
    recent_date_only = _video("recent-date", published_at="", upload_date=recent_upload)
    stale_date_only = _video("stale-date", published_at="", upload_date=stale_upload)

    filtered = learning.filter_recent_candidates(
        [stale_published, recent_date_only, stale_date_only], days=7
    )
    assert [v.video_id for v in filtered] == ["recent-date"]

    recent_hours_vid = _video("recent-hr", published_at=(now - timedelta(hours=2)).isoformat())
    old_hours_vid = _video("old-hr", published_at=(now - timedelta(hours=10)).isoformat())
    filtered_hours = learning.filter_recent_candidates(
        [recent_hours_vid, old_hours_vid], days=7, hours=6
    )
    assert [v.video_id for v in filtered_hours] == ["recent-hr"]


def test_dedupe_candidates_removes_duplicate_video_ids_preserving_order() -> None:
    v1 = _video("id-1", title="First")
    v1_dup = _video("id-1", title="Duplicate")
    v2 = _video("id-2", title="Second")

    deduped = learning.dedupe_candidates([v1, v1_dup, v2])

    assert [v.video_id for v in deduped] == ["id-1", "id-2"]
    assert deduped[0].title == "First"


def test_format_metric_covers_zero_small_thousands_and_millions() -> None:
    assert learning._format_metric(0) == "-"
    assert learning._format_metric(42) == "42"
    assert learning._format_metric(1_500) == "1.5K"
    assert learning._format_metric(2_500_000) == "2.5M"


def test_select_learning_videos_top_by_date_uses_chronological_rank(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1 = _video("v1", channel="ChanA")
    v2 = _video("v2", channel="ChanB")
    v3 = _video("v3", channel="ChanC")
    chrono_calls: list[int] = []

    monkeypatch.setattr(learning, "_expand_learning_queries", lambda *a, **kw: ["q"])
    monkeypatch.setattr(learning, "search_youtube_results", lambda *a, **kw: [v1, v2, v3])
    monkeypatch.setattr(learning, "enrich_videos", lambda vids, max_videos=None: vids)
    monkeypatch.setattr(learning, "_filter_recent_candidates", lambda vids, d, hours=None: vids)
    monkeypatch.setattr(
        learning,
        "rerank_videos",
        lambda *a, **kw: pytest.fail("rerank_videos must not run under top_by_date"),
    )

    def fake_chrono(vids: list[VideoInfo], top_n: int = 10) -> list[Any]:
        chrono_calls.append(top_n)
        return [_ranked_video(v, 1.0) for v in vids]

    monkeypatch.setattr(learning, "chronological_rank", fake_chrono)

    enriched, selected = learning._select_learning_videos(
        "query",
        config,
        CostTracker(),
        days=7,
        limit=2,
        sort="date",
        per_channel_cap=2,
        shorts=True,
        rerank=True,
        top_by_date=True,
    )

    assert chrono_calls == [10]
    assert [v.video_id for v in enriched] == ["v1", "v2", "v3"]
    assert [item.video.video_id for item in selected] == ["v1", "v2"]


def test_apply_ranked_channel_cap_stops_at_limit() -> None:
    items = [
        _ranked_video(_video("v1", channel="A"), 0.9),
        _ranked_video(_video("v2", channel="B"), 0.8),
        _ranked_video(_video("v3", channel="C"), 0.7),
    ]

    selected = learning._apply_ranked_channel_cap(items, limit=2, per_channel_cap=2)

    assert [item.video.video_id for item in selected] == ["v1", "v2"]


def test_apply_source_rigor_covers_off_no_rerank_partial_all_kept_and_none_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printed: list[str] = []
    monkeypatch.setattr(learning.console, "print", lambda msg: printed.append(str(msg)))

    high = _ranked_video(_video("high"), 0.95)
    low = _ranked_video(_video("low"), 0.10)

    assert learning.apply_source_rigor(
        [high, low], source="video", rigor="off", rerank_on=True, limit=1
    ) == [high]

    no_rerank = learning.apply_source_rigor(
        [high, low], source="video", rigor="strict", rerank_on=False, limit=2
    )
    assert no_rerank == [high, low]
    assert any("ignoring it under --no-rerank" in line for line in printed)

    monkeypatch.setattr(
        "distill.pipeline.discovery.source_rigor_threshold",
        lambda _source, _rigor: 0.75,
    )

    partial = learning.apply_source_rigor(
        [high, low], source="video", rigor="strict", rerank_on=True, limit=5
    )
    assert partial == [high]
    assert any("kept 1/2 candidate(s)" in line for line in printed)

    printed.clear()
    all_kept = learning.apply_source_rigor(
        [high], source="video", rigor="strict", rerank_on=True, limit=5
    )
    assert all_kept == [high]
    assert printed == []

    none_kept = learning.apply_source_rigor(
        [low], source="video", rigor="strict", rerank_on=True, limit=5
    )
    assert none_kept == []
    assert any("No candidates clear" in line for line in printed)


def test_public_command_seams_delegate_cleanly(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert learning._learning_command_from_header("Learning") == "learn"
    assert learning._learning_command_from_header("Briefing") == "brief"
    assert learning._learning_command_from_header("Discover") == "discover"

    calls: list[str] = []
    monkeypatch.setattr(learning, "get_config", lambda: config)
    monkeypatch.setattr(learning, "_preflight", lambda: calls.append("preflight"))
    monkeypatch.setattr(
        learning._learning_flow_support,
        "preview_learning_selection",
        lambda query, **kwargs: (
            calls.append(f"preview:{query}"),
            kwargs["cost_tracker_factory"](),
            (config, CostTracker(), []),
        )[-1],
    )
    monkeypatch.setattr(
        learning._learning_flow_support,
        "run_learning_command",
        lambda query, **kwargs: (
            calls.append(f"run:{query}"),
            kwargs["cost_tracker_factory"](),
        ),
    )
    monkeypatch.setattr(
        learning._learning_flow_support,
        "process_learning_selection",
        lambda topic, *args, **kwargs: calls.append(f"process:{topic}"),
    )
    monkeypatch.setattr(
        learning._learning_flow_support,
        "generate_and_export_topic_brief",
        lambda topic, *args, **kwargs: calls.append(f"brief:{topic}"),
    )
    monkeypatch.setattr(learning.console, "print", lambda obj: calls.append("print"))

    preview_res = learning.preview_learning_selection(
        "topic",
        days=7,
        limit=3,
        sort="date",
        per_channel_cap=2,
        shorts=False,
        rerank=True,
        header="Learning",
        table_title="Title",
    )
    assert preview_res[0] is config

    learning.run_learning_command(
        "topic",
        topic="ai",
        days=7,
        limit=3,
        sort="date",
        per_channel_cap=2,
        shorts=False,
        rerank=True,
        save=True,
        report=False,
        test=False,
        generate_brief=False,
        header="Briefing",
    )
    learning.process_learning_selection(
        "ai",
        config,
        CostTracker(),
        [],
        save=True,
        report=False,
        test=False,
        generate_brief=False,
    )
    learning.generate_and_export_topic_brief("ai", config, CostTracker())

    paper = SimpleNamespace(
        title="Paper",
        authors=["Alice"],
        categories=["cs.AI"],
        published_at="2026-04-20",
    )
    learning.display_ranked_papers(
        [
            RankedPaper(
                paper=paper,  # type: ignore[arg-type]
                final_score=0.9,
                relevance_score=0.9,
                depth_score=0.8,
                novelty_score=0.7,
                credibility_score=0.8,
                rationale="good",
                selected_by="heuristic",
            )
        ],
        title="Papers",
    )

    assert "preview:topic" in calls
    assert "preflight" in calls
    assert "run:topic" in calls
    assert "process:ai" in calls
    assert "brief:ai" in calls
    assert "print" in calls
