"""Tests for opt-in timed local ASR transcript segments (#67)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from distill.config import DistillConfig
from distill.ingestors import _transcribe_parent as parent
from distill.ingestors import _transcribe_worker as worker
from distill.ingestors._transcribe_types import (
    LocalTranscriptionUnavailable,
    TranscriptionResult,
    TranscriptSegment,
)
from distill.ingestors.transcribe import (
    _drain_segments,
    _drain_segments_with_timings,
    _run_transcription,
    _segment_ms,
    transcribe_local_core,
    transcribe_media,
)


class _RecordingTranscriber:
    def __init__(self, segments: list[SimpleNamespace]) -> None:
        self.segments = segments
        self.last_kwargs: dict[str, object] = {}

    def transcribe(self, _path: str, **kwargs: object) -> tuple[list[SimpleNamespace], object]:
        self.last_kwargs = kwargs
        return self.segments, SimpleNamespace(duration=12.5, language="en")


def test_run_transcription_toggles_without_timestamps() -> None:
    transcriber = _RecordingTranscriber([])
    _run_transcription(
        transcriber,
        "clip.wav",
        initial_prompt=None,
        batch_size=4,
        batched=True,
    )
    assert transcriber.last_kwargs["without_timestamps"] is True

    _run_transcription(
        transcriber,
        "clip.wav",
        initial_prompt=None,
        batch_size=None,
        batched=False,
        preserve_timestamps=True,
    )
    assert transcriber.last_kwargs["without_timestamps"] is False


def test_drain_segments_preserves_3_tuple_and_captures_clamped_timings() -> None:
    raw = [
        SimpleNamespace(start=0.25, end=1.75, text=" Hello world "),
        SimpleNamespace(start=2.0, end=2.0, text="   "),
        SimpleNamespace(start=float("nan"), end=float("inf"), text="Fallback"),
        SimpleNamespace(start=5.0, end=4.0, text="Clamped"),
        SimpleNamespace(start=True, end=-1.0, text="Invalid"),
    ]
    parts, words, last_end = _drain_segments(
        raw[:1], progress=None, progress_interval_s=30.0, total_audio_s=10.0
    )
    assert parts == ["Hello world"]
    assert words == 2
    assert last_end == 1.75

    parts2, words2, _, timed = _drain_segments_with_timings(
        raw,
        progress=None,
        progress_interval_s=30.0,
        total_audio_s=10.0,
        preserve_timestamps=True,
    )
    assert parts2 == ["Hello world", "Fallback", "Clamped", "Invalid"]
    assert words2 == 5
    assert timed == (
        TranscriptSegment(start_ms=250, end_ms=1750, text="Hello world"),
        TranscriptSegment(start_ms=0, end_ms=0, text="Fallback"),
        TranscriptSegment(start_ms=5000, end_ms=5000, text="Clamped"),
        TranscriptSegment(start_ms=0, end_ms=0, text="Invalid"),
    )
    assert timed[0].to_dict() == {"start_ms": 250, "end_ms": 1750, "text": "Hello world"}
    assert _segment_ms(None, fallback=7) == 7


def test_transcribe_local_core_and_transcribe_media_preserve_timestamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    segs = [SimpleNamespace(start=1.2, end=3.4, text="Sixty passed")]

    class _FakeModel:
        def __init__(self, _model_name: str, *, device: str, compute_type: str) -> None:
            self.device = device
            self.compute_type = compute_type

    class _FakeBatched:
        def __init__(self, *, model: object) -> None:
            self.model = model
            self.last_kwargs: dict[str, object] = {}

        def transcribe(self, _path: str, **kwargs: object) -> tuple[list[SimpleNamespace], object]:
            self.last_kwargs = kwargs
            return segs, SimpleNamespace(duration=4.0, language="en")

    fake_fw = SimpleNamespace(WhisperModel=_FakeModel, BatchedInferencePipeline=_FakeBatched)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr("distill.ingestors.transcribe._pick_device", lambda: ("cpu", "int8"))

    res_default = transcribe_local_core(Path("a.wav"), model_name="large-v3")
    assert res_default.segments == ()

    res_timed = transcribe_local_core(
        Path("a.wav"), model_name="large-v3", preserve_timestamps=True
    )
    assert res_timed.segments == (
        TranscriptSegment(start_ms=1200, end_ms=3400, text="Sixty passed"),
    )

    media = tmp_path / "clip.wav"
    media.write_bytes(b"RIFF")
    seen: list[dict[str, object]] = []

    def _fake_local(*_args: object, **kwargs: object) -> TranscriptionResult:
        seen.append(kwargs)
        return TranscriptionResult(
            text="Sixty passed",
            provider="faster-whisper",
            model="large-v3",
            duration_s=4.0,
            segments=res_timed.segments if kwargs.get("preserve_timestamps") else (),
        )

    cfg = DistillConfig(distill_output_dir=tmp_path / "lib")
    with patch("distill.ingestors.transcribe._transcribe_local", side_effect=_fake_local):
        out_default = transcribe_media(media, cfg, prefer="local", progress=None)
        out_timed = transcribe_media(
            media, cfg, prefer="local", progress=None, preserve_timestamps=True
        )
    assert "preserve_timestamps" not in seen[0]
    assert out_default.segments == ()
    assert seen[1]["preserve_timestamps"] is True
    assert out_timed.segments == res_timed.segments


def test_worker_and_parent_round_trip_segments_and_reject_malformed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = tmp_path / "media.wav"
    media.write_bytes(b"media")
    request_path = tmp_path / "request.json"
    result_path = tmp_path / "result.json"
    progress_path = tmp_path / "progress.json"
    request_path.write_text(
        json.dumps(
            {
                "media_path": str(media.resolve()),
                "model_name": "large-v3",
                "vocabulary_hint": "",
                "progress_interval_s": 30.0,
                "preserve_timestamps": True,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"1")))

    def _core(*_args: object, **kwargs: object) -> TranscriptionResult:
        assert kwargs["preserve_timestamps"] is True
        return TranscriptionResult(
            text="line one",
            provider="faster-whisper",
            model="large-v3",
            language="en",
            duration_s=2.0,
            notes=[],
            segments=(TranscriptSegment(start_ms=0, end_ms=2000, text="line one"),),
        )

    monkeypatch.setattr(worker, "_transcribe_local_core", _core)
    assert worker.main([str(request_path), str(result_path), str(progress_path)]) == 0
    parsed = parent.read_local_worker_result(result_path, tmp_path, expected_model="large-v3")
    assert parsed.segments == (TranscriptSegment(start_ms=0, end_ms=2000, text="line one"),)

    with pytest.raises(ValueError, match="preserve_timestamps"):
        worker._request_preserve_timestamps({"preserve_timestamps": "yes"})

    def _write_segments(segs: object) -> None:
        result_path.write_text(
            json.dumps(
                {
                    "text": "x",
                    "provider": "faster-whisper",
                    "model": "large-v3",
                    "segments": segs,
                }
            ),
            encoding="utf-8",
        )

    for bad_segments in (
        "not-a-list",
        ["not-a-dict"],
        [{"start_ms": -1, "end_ms": 10, "text": "neg"}],
        [{"start_ms": True, "end_ms": 10, "text": "bool"}],
        [{"start_ms": 20, "end_ms": 10, "text": "reversed"}],
        [{"start_ms": 0, "end_ms": 10, "text": 123}],
    ):
        _write_segments(bad_segments)
        with pytest.raises(LocalTranscriptionUnavailable):
            parent.read_local_worker_result(result_path, tmp_path, expected_model="large-v3")

    monkeypatch.setattr(parent, "_MAX_LOCAL_WORKER_SEGMENTS", 1)
    _write_segments(
        [
            {"start_ms": 0, "end_ms": 1, "text": "a"},
            {"start_ms": 1, "end_ms": 2, "text": "b"},
        ]
    )
    with pytest.raises(LocalTranscriptionUnavailable, match="too many"):
        parent.read_local_worker_result(result_path, tmp_path, expected_model="large-v3")
