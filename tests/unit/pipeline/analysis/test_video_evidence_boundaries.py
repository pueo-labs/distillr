# pyright: strict
"""Whole-route local privacy and visual metric-scope boundary tests (Issue #67)."""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import zlib
from pathlib import Path

import pytest

from distill.config import DistillConfig
from distill.ingestors.youtube.local_frames import LocalVideoFrames, SampledFrame
from distill.llm.router import RouterConfig
from distill.llm.types import LLM_Response
from distill.pipeline.analysis.video_evidence import analyze_local_video_evidence
from distill.pipeline.costs import CostTracker


def _minimal_png(pixel: bytes = b"\x00\xff\x00\x00\xff") -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixel))
        + chunk(b"IEND", b"")
    )


def _frames_fixture(tmp_path: Path) -> LocalVideoFrames:
    source = b"synthetic-mp4-bytes-for-boundary-test"
    (tmp_path / "clip.mp4").write_bytes(source)
    frame_bytes = _minimal_png()
    (tmp_path / "f0.png").write_bytes(frame_bytes)
    (tmp_path / "f1.png").write_bytes(frame_bytes)
    frame_hash = hashlib.sha256(frame_bytes).hexdigest()
    return LocalVideoFrames(
        source_sha256=hashlib.sha256(source).hexdigest(),
        source_relative_path="clip.mp4",
        duration_ms=4_000,
        frames=(
            SampledFrame(500, "f0.png", frame_hash),
            SampledFrame(2_500, "f1.png", frame_hash),
        ),
        blind_intervals_ms=((0, 499), (501, 2_499), (2_501, 3_999)),
    )


def test_local_only_video_evidence_denies_outbound_transport_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = _frames_fixture(tmp_path)
    config = DistillConfig(distill_output_dir=tmp_path / "library")

    # Fallback configured on a local-only route must refuse immediately as incomplete.
    with_fallback = RouterConfig(
        provider="ollama",
        model="gemma4:26b",
        cost_mode="no-metered",
        fallback_provider="gemini",
        fallback_model="gemini-3.8-flash",
    )
    refused = analyze_local_video_evidence(
        "Private clip",
        "Sensitive local transcript.",
        frames,
        tmp_path,
        config,
        router_config=with_fallback,
    )
    assert refused.status == "incomplete"
    assert "fallback" in refused.reason.lower()

    # Cloud route cannot sneak into analyze_local_video_evidence.
    cloud_router = RouterConfig(
        provider="gemini",
        model="gemini-3.8-flash",
        cost_mode="paid-ok",
    )
    refused_cloud = analyze_local_video_evidence(
        "Private clip",
        "Sensitive local transcript.",
        frames,
        tmp_path,
        config,
        router_config=cloud_router,
    )
    assert refused_cloud.status == "incomplete"
    assert "no-metered" in refused_cloud.reason.lower()

    # Even with all outbound network sockets blocked, a local-only transport completes cleanly
    # and never leaks payloads to a non-loopback endpoint.
    outbound_attempts: list[object] = []

    def deny_socket_connect(self: socket.socket, address: object) -> None:
        del self
        outbound_attempts.append(address)
        raise OSError("Outbound network denied for local-only sensitive media test.")

    monkeypatch.setattr(socket.socket, "connect", deny_socket_connect)

    prompts_seen: list[tuple[str, str]] = []

    def local_stub(
        router: RouterConfig,
        *,
        prompt: str,
        call_type: str,
        **kwargs: object,
    ) -> LLM_Response:
        del router
        prompts_seen.append((call_type, prompt))
        images = kwargs.get("images", ())
        hashes = (
            tuple(getattr(img, "sha256", "") for img in images) if isinstance(images, tuple) else ()
        )
        if call_type == "video_visual_review":
            text = json.dumps(
                {
                    "source_fidelity": {"verdict": "pass", "reason": "Unlabeled tally preserved."},
                    "material_qualifications": {
                        "verdict": "pass",
                        "reason": "Pilot scope preserved.",
                    },
                    "disagreement": {"verdict": "pass", "reason": "No unsupported contradiction."},
                    "coverage_disclosure": {"verdict": "pass", "reason": "Sampled-only disclosed."},
                    "detail_and_citations": {"verdict": "pass", "reason": "Anchors cited."},
                }
            )
        else:
            text = (
                "Frame shows '5 OF 12 SITES' (unlabeled count, meaning unknown) and 'PILOT ONLY'. "
                "Captured duration is 4000ms; original source completeness is not established; "
                "identical frames at 500ms and 2500ms share one payload and do not prove continuity."
            )
        return LLM_Response(
            text=text,
            model="gemma4:26b",
            input_tokens=25,
            output_tokens=30,
            provider_name="ollama",
            provider_type="local",
            finish_reason="stop",
            input_image_hashes=hashes,
        )

    monkeypatch.setattr("distill.pipeline.analysis.video_evidence.llm_call", local_stub)
    monkeypatch.setattr("distill.pipeline.analysis.video.llm_call", local_stub)

    tracker = CostTracker()
    result = analyze_local_video_evidence(
        "Unlabeled Tally Case",
        "Supplied script: all 12 sites completed the pilot.",
        frames,
        tmp_path,
        config,
        router_config=RouterConfig(provider="ollama", model="gemma4:26b", cost_mode="no-metered"),
        tracker=tracker,
        question="Did all 12 sites complete the pilot?",
        transcript_origin="provided_text",
        transcript_source_sha256=frames.source_sha256,
    )
    assert outbound_attempts == []
    assert result.status == "model_review_passed"
    assert result.route_policy == "local_only"
    assert tracker.total_cost == 0.0

    # Verify unlabeled-tally, captured-duration, and duplicate-frame guardrails reached prompts.
    stage_prompts = dict(prompts_seen)
    assert "captured_duration_ms" in stage_prompts["video_visual_observation"]
    assert (
        "repetition is not independent corroboration" in stage_prompts["video_visual_observation"]
    )
    assert (
        "bare tally or ratio does not establish what was counted"
        in stage_prompts["video_visual_review"]
    )
    assert "not established as verbatim primary evidence" in stage_prompts["pass1"]
    assert "blind intervals" in stage_prompts["pass1"].lower()


def test_unlabeled_tally_failed_review_keeps_result_incomplete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = _frames_fixture(tmp_path)
    config = DistillConfig(distill_output_dir=tmp_path / "library")

    def failing_review_stub(
        router: RouterConfig,
        *,
        prompt: str,
        call_type: str,
        **kwargs: object,
    ) -> LLM_Response:
        del router, prompt
        images = kwargs.get("images", ())
        hashes = (
            tuple(getattr(img, "sha256", "") for img in images) if isinstance(images, tuple) else ()
        )
        if call_type == "video_visual_review":
            text = json.dumps(
                {
                    "source_fidelity": {
                        "verdict": "fail",
                        "reason": "Candidate inferred completion progress from an unlabeled 5 OF 12 tally.",
                    },
                    "material_qualifications": {"verdict": "pass", "reason": "Pilot scope noted."},
                    "disagreement": {
                        "verdict": "fail",
                        "reason": "Unmatched metric treated as contradiction.",
                    },
                    "coverage_disclosure": {"verdict": "pass", "reason": "Sampled-only disclosed."},
                    "detail_and_citations": {"verdict": "pass", "reason": "Anchors cited."},
                }
            )
        else:
            text = "Only 5 of 12 sites completed the pilot, contradicting the speaker."
        return LLM_Response(
            text=text,
            model="gemma4:26b",
            input_tokens=20,
            output_tokens=25,
            provider_name="ollama",
            provider_type="local",
            finish_reason="stop",
            input_image_hashes=hashes,
        )

    monkeypatch.setattr("distill.pipeline.analysis.video_evidence.llm_call", failing_review_stub)
    monkeypatch.setattr("distill.pipeline.analysis.video.llm_call", failing_review_stub)

    result = analyze_local_video_evidence(
        "Unlabeled Tally Overclaim",
        "Supplied script: all 12 sites completed the pilot.",
        frames,
        tmp_path,
        config,
        router_config=RouterConfig(provider="ollama", model="gemma4:26b", cost_mode="no-metered"),
    )
    assert result.status == "incomplete"
    assert result.review is not None
    assert not result.review.all_pass()
    assert result.review.source_fidelity.verdict == "fail"
    assert result.review.disagreement.verdict == "fail"
