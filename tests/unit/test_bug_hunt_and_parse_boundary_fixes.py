"""Regression tests for Wave 2 bug-hunt and parse-boundary audit fixes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st
from typer.testing import CliRunner

from distill.agent_skills import bundle as skill_bundle_mod
from distill.agent_skills import lifecycle as skill_lifecycle_mod
from distill.claims import extract as claims_extract_mod
from distill.commands import _json as json_cmd_mod
from distill.commands import _learning as learning_mod
from distill.commands import audit as audit_cmd_mod
from distill.commands import maintain as maintain_cmd_mod
from distill.commands import reprocess as reprocess_mod
from distill.concepts.normalize import canonicalize
from distill.config import DistillConfig
from distill.doctor import adapter_native_usage as usage_mod
from distill.eval import judge as judge_mod
from distill.ingestors import _transcribe_parent as transcribe_parent_mod
from distill.ingestors.sites import scraper as scraper_mod
from distill.library import claude_md as claude_md_mod
from distill.library import insights as insights_mod
from distill.library import links as links_mod
from distill.library import okf_v02 as okf_v02_mod
from distill.library import wikilinks as wikilinks_mod
from distill.llm import json_extract as json_extract_mod
from distill.llm.providers import _agent_submission as agent_sub_mod
from distill.llm.providers import _ollama_metadata as ollama_meta_mod
from distill.llm.providers import _ollama_stream as ollama_stream_mod
from distill.pipeline import _verify_numeric as verify_num_mod
from distill.pipeline import audit as audit_pipe_mod
from distill.pipeline import audit_reanalysis as reanalysis_mod
from distill.pipeline import goals as goals_mod
from distill.pipeline import preview_cache as preview_cache_mod
from distill.pipeline import profile_run as profile_run_mod
from distill.pipeline import search as search_mod
from distill.pipeline.analysis import chunk_selection as chunk_sel_mod
from distill.pipeline.analysis.chunking import Chunk
from distill.pipeline.synthesis import topic as synth_topic_mod
from distill.worker import _contracts as worker_contracts_mod

_HUGE_INT_JSON = '{"x": ' + ("9" * 5000) + "}"


class TestChannelSynthesisReceipts:
    def test_synthesize_channel_passes_per_video_receipts_not_characters(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = DistillConfig(distill_output_dir=str(tmp_path / "library"))
        channel_dir = cfg.channel_dir("ai", "chan")
        v1 = channel_dir / "videos" / "vid_one"
        v2 = channel_dir / "videos" / "vid_two"
        v1.mkdir(parents=True)
        v2.mkdir(parents=True)
        (channel_dir / "channel_context.md").write_text("Channel context notes.", encoding="utf-8")
        (v1 / "vid_one_Insights.md").write_text("First video insight body.", encoding="utf-8")
        (v2 / "vid_two_Insights.md").write_text("Second video insight body.", encoding="utf-8")

        captured_receipts: list[tuple[str, str]] = []

        def fake_llm_call(*_args, **_kwargs):
            return SimpleNamespace(text="Synthesized text.", model="test-model")

        def fake_write_verified(*_args, **kwargs):
            receipts = kwargs.get("source_receipts")
            assert receipts is not None
            captured_receipts.extend(receipts)
            out = channel_dir / "ai_chan_Synthesis.md"
            out.write_text("Synthesized text.", encoding="utf-8")
            return out

        monkeypatch.setattr(synth_topic_mod, "llm_call", fake_llm_call)
        monkeypatch.setattr("distill.pipeline.verify.write_verified_synthesis", fake_write_verified)

        result = synth_topic_mod.synthesize_channel("ai", "chan", cfg)
        assert result == "Synthesized text."
        assert len(captured_receipts) == 3
        assert captured_receipts[0] == ("chan:context", "Channel context notes.")
        assert captured_receipts[1][0] == "chan:vid_one"
        assert "First video insight body." in captured_receipts[1][1]
        assert captured_receipts[2][0] == "chan:vid_two"
        assert "Second video insight body." in captured_receipts[2][1]


class TestCanonicalizeIdempotence:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("HTTPSs", "https"),
            ("HTTPS", "https"),
            ("FLOPSs", "flops"),
            ("TFLOPSs", "tflops"),
            ("DBMSs", "dbms"),
            ("CORSs", "cors"),
            ("models_s", "model"),
            ("agents_s", "agent"),
            ("XYZSs", "xyz"),
            ("GPUs", "gpu"),
            ("___", ""),
        ],
    )
    def test_acronyms_and_underscores_are_idempotent(self, raw: str, expected: str) -> None:
        first = canonicalize(raw)
        assert first == expected
        assert canonicalize(first) == first

    @given(st.text(max_size=40))
    def test_canonicalize_is_always_idempotent(self, text: str) -> None:
        first = canonicalize(text)
        assert canonicalize(first) == first


class TestNumericVerifierFixes:
    def test_negative_currency_signs_are_preserved_in_source_and_claim(self) -> None:
        source = "Operating loss was -$200 million, or -$1,250.50 per unit, and $-300 total."
        ok_report = verify_num_mod.verify_insight(
            "Loss reached -$200 million (-$1,250.50 per unit, $-300 total).",
            source,
        )
        assert ok_report.ok is True
        assert ok_report.checked == 3

        wrong_sign = verify_num_mod.verify_insight(
            "Profit reached $200 million and $1,250.50 per unit.",
            source,
        )
        assert wrong_sign.ok is False
        assert len(wrong_sign.unsupported) == 2

    def test_negative_currency_unit_suffix_keeps_sign(self) -> None:
        source = "Cash burn was -$1.5 billion last year."
        assert verify_num_mod.verify_insight("Burn was -$1.5B.", source).ok is True
        assert verify_num_mod.verify_insight("Gain was $1.5B.", source).ok is False

    def test_year_shaped_number_with_scale_word_is_scaled_integer(self) -> None:
        claims = verify_num_mod.extract_numeric_claims("Trained on 2000 million tokens in 2026.")
        by_token = {c.token: c for c in claims}
        assert by_token["2000"].kind == "integer"
        assert by_token["2000"].scale_factor == 1_000_000
        assert by_token["2026"].kind == "year"
        assert by_token["2026"].scale_factor == 1

        report = verify_num_mod.verify_insight(
            "Trained on 2000 million tokens.",
            "Dataset size: 2,000,000,000 tokens.",
        )
        assert report.ok is True


class TestReanalysisLinksAndCoreLogic:
    def test_audit_reanalysis_resolves_topic_relative_and_legacy_paths(
        self, tmp_path: Path
    ) -> None:
        library_dir = tmp_path / "library"
        paper_insight = library_dir / "topics" / "ai" / "papers" / "p1" / "p1_Insights.md"
        paper_insight.parent.mkdir(parents=True)
        paper_insight.write_text(
            '---\nsource: arxiv\nurl: "https://arxiv.org/abs/2602.12670v1"\n---\nBody\n',
            encoding="utf-8",
        )
        stale_topic_rel = [{"insight": "papers/p1/p1_Insights.md", "recorded": "p1"}]
        argvs = reanalysis_mod.reanalysis_argvs(library_dir, "ai", stale_topic_rel)  # type: ignore[arg-type]
        assert argvs == [["distill", "papers", "2602.12670v1", "--topic", "ai", "--limit", "1"]]

        stale_lib_rel = [{"insight": "topics/ai/papers/p1/p1_Insights.md", "recorded": "p1"}]
        argvs_legacy = reanalysis_mod.reanalysis_argvs(library_dir, "ai", stale_lib_rel)  # type: ignore[arg-type]
        assert argvs_legacy == [
            ["distill", "papers", "2602.12670v1", "--topic", "ai", "--limit", "1"]
        ]

        empty_guidance = reanalysis_mod.reanalysis_guidance(
            library_dir,
            "ai",
            [{"insight": "", "recorded": "p1"}],  # type: ignore[list-item]
        )
        assert empty_guidance[0]["kind"] == "manual_review"

    def test_wikilinks_and_check_links_handle_blank_targets_and_bad_utf8(
        self, tmp_path: Path
    ) -> None:
        parsed = wikilinks_mod.parse_wiki_links(
            "[[ ]] [[   |title]] [[foo| ]] [[good_Insights|Good]]"
        )
        assert [(w.slug, w.suffix, w.display_title) for w in parsed] == [
            ("foo", "", "foo"),
            ("good", "Insights", "Good"),
        ]

        (tmp_path / "ok.md").write_text("Blank link [[ ]] here.\n", encoding="utf-8")
        (tmp_path / "binary.md").write_bytes(b"\xff\xfe\x00bad")
        result = links_mod.check_links(tmp_path)
        assert result.total_links == 0
        assert result.is_healthy is True

    def test_claims_extract_rejects_null_claim_text_and_cleans_null_optionals(self) -> None:
        assert (
            claims_extract_mod._row_to_claim(
                {"claim_text": None, "rhetorical_role": "result"},
                source_id="s1",
                artifact_path="p.md",
                extracted_at="2026-12-07T00:00:00Z",
            )
            is None
        )
        claim = claims_extract_mod._row_to_claim(
            {
                "claim_text": "Speed doubled.",
                "rhetorical_role": "result",
                "subject": None,
                "predicate": 123,
                "object": None,
                "dataset": None,
                "metric": None,
                "evidence_type": None,
            },
            source_id="s1",
            artifact_path="p.md",
            extracted_at="2026-12-07T00:00:00Z",
        )
        assert claim is not None
        assert claim.subject == ""
        assert claim.predicate == ""
        assert claim.object == ""
        assert claim.dataset == ""

    def test_bucket_broken_links_uses_relative_path_under_library(self, tmp_path: Path) -> None:
        library_dir = tmp_path / "topics" / "work" / "library"
        in_lib = library_dir / "topics" / "ai" / "note.md"
        outside = tmp_path / "topics" / "other" / "outside.md"
        broken = [
            links_mod.BrokenLink(in_lib, 1, "[[x]]", "x"),
            links_mod.BrokenLink(outside, 1, "[[y]]", "y"),
        ]
        bucketed = audit_cmd_mod._bucket_broken_links(broken, library_dir=library_dir)
        assert list(bucketed) == ["ai"]
        assert len(bucketed["ai"]) == 1

    def test_open_channel_without_topic_resolves_channel_topic(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import typer

        from distill.library import Library

        cfg = DistillConfig(distill_output_dir=str(tmp_path / "library"))
        ch_dir = cfg.channel_dir("ai", "mychan")
        ch_dir.mkdir(parents=True)
        Library(cfg).add_channel("ai", "https://www.youtube.com/@mychan", "mychan")

        opened: list[Path] = []
        monkeypatch.setattr(maintain_cmd_mod, "get_config", lambda: cfg)
        monkeypatch.setattr(
            maintain_cmd_mod.os, "startfile", lambda p: opened.append(Path(p)), raising=False
        )

        app = typer.Typer()
        app.command()(maintain_cmd_mod.open_cmd)
        runner = CliRunner()
        res = runner.invoke(app, ["--channel", "mychan"])
        assert res.exit_code == 0
        assert opened == [ch_dir]

    def test_preview_cache_truncate_and_chunk_bool_fixes(self) -> None:
        paper = preview_cache_mod._paper_from_payload(
            {
                "paper_id": "2602.12670v2",
                "title": "Test",
                "abstract": "Abs",
                "revision_status": "update",
                "captured_revisions": ["2602.12670v1"],
            }
        )
        assert paper is not None
        assert paper.revision_status == "update"
        assert paper.captured_revisions == ("2602.12670v1",)
        with pytest.raises(TypeError, match="revision status"):
            preview_cache_mod._paper_from_payload(
                {
                    "paper_id": "2602.12670v2",
                    "title": "Test",
                    "abstract": "Abs",
                    "revision_status": "invalid",
                }
            )

        for max_len in range(1, 25):
            out = search_mod._truncate_at_word("hello world foo bar baz", max_len)
            assert len(out) <= max_len

        chunks = [
            Chunk(text="zero", heading_context="", index=0, total_chunks=2),
            Chunk(text="one", heading_context="", index=1, total_chunks=2),
        ]
        scored = chunk_sel_mod._indices_to_scored_chunks(
            chunks, [True, False, 1], "core", context_window=100
        )
        assert [s.chunk.index for s in scored] == [1]


class TestParseBoundaryAuditFixes:
    def test_ollama_chat_frame_and_token_count_hardening(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert ollama_meta_mod.parse_chat_frame('{"done": true, "eval_count": NaN}') is None
        assert ollama_meta_mod.parse_chat_frame(_HUGE_INT_JSON) is None
        monkeypatch.setattr(
            ollama_meta_mod,
            "strict_json_loads",
            lambda _s: (_ for _ in ()).throw(RecursionError("depth")),
        )
        assert ollama_meta_mod.parse_chat_frame("{}") is None

        assert ollama_stream_mod._frame_token_count({"eval_count": True}, "eval_count") == 0
        assert ollama_stream_mod._frame_token_count({"eval_count": "bad"}, "eval_count") == 0
        assert ollama_stream_mod._frame_token_count({"eval_count": -5}, "eval_count") == 0
        assert ollama_stream_mod._frame_token_count({"eval_count": float("nan")}, "eval_count") == 0
        assert ollama_stream_mod._frame_token_count({"eval_count": 1.5}, "eval_count") == 0
        assert ollama_stream_mod._frame_token_count({"eval_count": 12.0}, "eval_count") == 12
        assert ollama_stream_mod._frame_token_count({"eval_count": 42}, "eval_count") == 42

    def test_json_extract_and_profile_run_handle_recursion_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            json_extract_mod.json,
            "loads",
            lambda *_a, **_kw: (_ for _ in ()).throw(RecursionError("depth")),
        )
        assert json_extract_mod.extract_json("[[[]]]") is None
        monkeypatch.setattr(
            profile_run_mod.json,
            "loads",
            lambda *_a, **_kw: (_ for _ in ()).throw(RecursionError("depth")),
        )
        total, verified = profile_run_mod._parse_cost_log_append(
            b"[[[]]]\n",
            receipt_id="0" * 64,
            require_receipt=True,
            append_complete=True,
        )
        assert total == 0.0
        assert verified is False

    def test_goals_store_hardening(self, tmp_path: Path) -> None:
        goals_path = tmp_path / ".distill" / "goals.json"
        goals_path.parent.mkdir(parents=True)
        goals_path.write_text('{"good": {"goal": "Track AI"}, "bad": "corrupt"}', encoding="utf-8")
        loaded = goals_mod.load_topic_goals(tmp_path)
        assert list(loaded) == ["good"]

        goals_path.write_text('{"ai": {"site_crawl_depth": Infinity}}', encoding="utf-8")
        assert goals_mod.load_topic_goals(tmp_path) == {}

        assert (
            goals_mod.goal_refresh_command("ai", {"goal": ""})
            == 'distill discover "" --topic ai --preview'
        )
        assert goals_mod._int_value(True, default=7) == 7
        assert goals_mod._int_value(float("inf"), default=7) == 7
        assert goals_mod._int_value(3.0, default=7) == 3
        assert goals_mod._int_value("bad", default=7) == 7
        assert goals_mod._int_value("5", default=7) == 5

        goals_mod.save_topic_goal(tmp_path, "ai", "Track local models", site_crawl_depth=1)
        assert "ai" in goals_mod.load_topic_goals(tmp_path)

    def test_claude_md_learning_reprocess_and_json_envelope_hardening(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert claude_md_mod._score_named_row('{"name": "x", "source_count": Infinity}') is None
        assert claude_md_mod._score_named_row('{"name": "x", "source_count": true}') is None
        assert claude_md_mod._score_named_row(_HUGE_INT_JSON) is None

        bad_utf8 = tmp_path / "concepts.jsonl"
        bad_utf8.write_bytes(b"\xff\xfe")
        assert claude_md_mod.top_named_things(bad_utf8, 5) == []

        assert learning_mod._query_strings_from_response_text("not json at all") == []
        monkeypatch.setattr(
            learning_mod,
            "strict_json_loads",
            lambda _s: (_ for _ in ()).throw(RecursionError("depth")),
        )
        assert learning_mod._query_strings_from_response_text("{}") == []

        assert reprocess_mod._metadata_int({"duration": float("nan")}, "duration", default=9) == 9
        assert reprocess_mod._metadata_int({"duration": float("inf")}, "duration", default=9) == 9
        assert reprocess_mod._metadata_int({"duration": 12.0}, "duration", default=9) == 12

        with pytest.raises(ValueError, match="JSON object"):
            json_cmd_mod.JsonEnvelope.from_json("[]")

    def test_json_valueerror_and_recursionerror_boundaries(self, tmp_path: Path) -> None:
        assert okf_v02_mod._parse_verification_payload(_HUGE_INT_JSON) == (None, None)
        assert judge_mod._winner(_HUGE_INT_JSON) is None
        assert judge_mod._rationale(_HUGE_INT_JSON) == ""
        assert judge_mod._parse_faithfulness(_HUGE_INT_JSON) is None

        with pytest.raises(worker_contracts_mod.WorkerTaskInvalid):
            worker_contracts_mod._json_mapping(_HUGE_INT_JSON, label="task")

        with pytest.raises(usage_mod.AdapterNativeUsageError):
            usage_mod._parse_codex_jsonl_event(_HUGE_INT_JSON, 1)
        with pytest.raises(usage_mod.AdapterNativeUsageError):
            usage_mod._parse_claude_json_events(_HUGE_INT_JSON)
        assert usage_mod._parse_generic_json_events(_HUGE_INT_JSON) == []

        with pytest.raises(skill_lifecycle_mod.SkillInstallError):
            skill_lifecycle_mod._parsed_install_manifest(_HUGE_INT_JSON.encode("utf-8"))

        manifest_file = tmp_path / "manifest.json"
        manifest_file.write_text(_HUGE_INT_JSON, encoding="utf-8")
        with pytest.raises(skill_bundle_mod.SkillBundleError):
            skill_bundle_mod._manifest_object(manifest_file)

        result_file = tmp_path / "result.json"
        result_file.write_text(_HUGE_INT_JSON, encoding="utf-8")
        with pytest.raises(transcribe_parent_mod._LocalUnavailable):
            transcribe_parent_mod.read_local_worker_result(
                result_file, tmp_path, expected_model="base"
            )
        with pytest.raises(ValueError, match="not valid JSON"):
            scraper_mod._read_browser_worker_result(result_file, tmp_path, max_pages=5)

        insight = tmp_path / "doc_Insights.md"
        insight.write_text("Body", encoding="utf-8")
        sidecar = tmp_path / "doc_Verify.json"
        sidecar.write_text(_HUGE_INT_JSON, encoding="utf-8")
        assert audit_pipe_mod._read_sidecar(sidecar, "doc", confinement_root=tmp_path) is None
        assert (
            insights_mod._verification_binding_is_valid_for_content(
                insight, "Body", required=True, root=tmp_path
            )
            is False
        )

        sub_dir = tmp_path / "pending"
        sub_dir.mkdir()
        task_file = sub_dir / "t_1.json"
        task_file.write_text("{}", encoding="utf-8")
        sub_file = task_file.with_suffix(".submission")
        sub_file.write_text(_HUGE_INT_JSON, encoding="utf-8")
        with pytest.raises(ValueError, match="not valid JSON"):
            agent_sub_mod.read_host_submission(
                task_file,
                "ok",
                "0" * 64,
                pending_dir=sub_dir,
                task_root=lambda d, _kind: d,
            )


def test_strict_json_boundaries_reject_non_finite_constants() -> None:
    """Skill manifests, discussion JSONL, and CLI envelopes reject NaN/Infinity."""
    from distill.agent_skills.lifecycle import SkillInstallError, _parsed_install_manifest
    from distill.commands._json import JsonEnvelope
    from distill.eval.discussion_discovery import _parse_item

    with pytest.raises(ValueError, match="non-finite"):
        JsonEnvelope.from_json('{"status": "ok", "data": NaN}')

    item, malformed = _parse_item('{"item_id": "1", "score": Infinity}', 1)
    assert item is None
    assert malformed is not None
    assert "non-finite" in malformed.reason

    with pytest.raises(SkillInstallError, match="invalid JSON"):
        _parsed_install_manifest(b'{"schema_version": NaN}')
