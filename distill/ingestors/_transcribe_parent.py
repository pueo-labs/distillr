"""Resource-bounded parent process for local transcription workers."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from distill.ingestors._transcribe_types import (
    LocalTranscriptionUnavailable as _LocalUnavailable,
)
from distill.ingestors._transcribe_types import (
    ProgressCallback,
    TranscriptionResult,
    TranscriptSegment,
)
from distill.library.confined import read_confined_text
from distill.process_resources import (
    ProcessBudgetExceeded,
    assign_windows_memory_job,
    close_windows_job,
    start_bounded_pipe_drain,
    terminate_isolated_process_tree,
    wait_for_process_budget,
)
from distill.process_security import package_install_context

_log = logging.getLogger("distill.ingestors.transcribe")

_LOCAL_WORKER_MEMORY_BYTES = 16 * 1024 * 1024 * 1024
_LOCAL_WORKER_MAX_SECONDS = 6 * 60 * 60
_LOCAL_WORKER_DIAGNOSTIC_BYTES = 32 * 1024
_LOCAL_WORKER_RESULT_BYTES = 20 * 1024 * 1024
_LOCAL_WORKER_PROGRESS_BYTES = 1024
_LOCAL_WORKER_POLL_SECONDS = 0.25
_MAX_LOCAL_WORKER_SEGMENTS = 100_000


def local_worker_timeout(duration_s: float) -> float:
    return min(
        float(_LOCAL_WORKER_MAX_SECONDS),
        max(600.0, 300.0 + (duration_s * 4.0)),
    )


_local_worker_timeout = local_worker_timeout


def _clean_worker_diagnostic(raw: bytes) -> str:
    decoded = raw.decode("utf-8", errors="replace")
    return " ".join(decoded.split())[-500:]


def forward_local_progress(
    progress_path: Path,
    root: Path,
    callback: ProgressCallback,
    previous: str,
) -> str:
    raw = read_confined_text(progress_path, root, max_bytes=_LOCAL_WORKER_PROGRESS_BYTES)
    if raw is None or raw == previous:
        return previous
    raw_payload: object = json.loads(raw)
    if not isinstance(raw_payload, dict):
        raise ValueError("local worker progress is not an object")
    payload = cast("dict[str, object]", raw_payload)
    audio_seconds = payload.get("audio_seconds")
    total_audio_s = payload.get("total_audio_s")
    words = payload.get("words")
    if (
        isinstance(audio_seconds, bool)
        or not isinstance(audio_seconds, int | float)
        or not math.isfinite(float(audio_seconds))
        or float(audio_seconds) < 0
        or isinstance(total_audio_s, bool)
        or not isinstance(total_audio_s, int | float)
        or not math.isfinite(float(total_audio_s))
        or float(total_audio_s) < 0
        or isinstance(words, bool)
        or not isinstance(words, int)
        or words < 0
    ):
        raise ValueError("local worker progress contains invalid counters")
    callback(float(audio_seconds), float(total_audio_s), words)
    return raw


_forward_local_progress = forward_local_progress


@dataclass(slots=True)
class _LocalProgressWatcher:
    stop: threading.Event
    errors: list[BaseException]
    thread: threading.Thread | None

    def close(self) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2)


def _start_local_progress_watcher(
    progress_path: Path,
    root: Path,
    callback: ProgressCallback | None,
) -> _LocalProgressWatcher:
    stop = threading.Event()
    errors: list[BaseException] = []
    if callback is None:
        return _LocalProgressWatcher(stop, errors, None)

    def watch() -> None:
        previous = ""
        try:
            while not stop.wait(_LOCAL_WORKER_POLL_SECONDS):
                previous = _forward_local_progress(
                    progress_path,
                    root,
                    callback,
                    previous,
                )
            _forward_local_progress(progress_path, root, callback, previous)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(
        target=watch,
        daemon=True,
        name="distill-local-transcription-progress",
    )
    thread.start()
    return _LocalProgressWatcher(stop, errors, thread)


def _parse_worker_segments(raw_segments: object) -> tuple[TranscriptSegment, ...]:
    if raw_segments is None:
        return ()
    if not isinstance(raw_segments, list):
        raise _LocalUnavailable("local transcription worker returned invalid segments")
    items = cast("list[object]", raw_segments)
    if len(items) > _MAX_LOCAL_WORKER_SEGMENTS:
        raise _LocalUnavailable("local transcription worker returned too many segments")
    parsed: list[TranscriptSegment] = []
    for item in items:
        if not isinstance(item, dict):
            raise _LocalUnavailable("local transcription worker returned invalid segment item")
        row = cast("dict[str, object]", item)
        start_ms = row.get("start_ms")
        end_ms = row.get("end_ms")
        seg_text = row.get("text")
        if (
            isinstance(start_ms, bool)
            or not isinstance(start_ms, int)
            or start_ms < 0
            or isinstance(end_ms, bool)
            or not isinstance(end_ms, int)
            or end_ms < start_ms
            or not isinstance(seg_text, str)
        ):
            raise _LocalUnavailable("local transcription worker returned invalid segment fields")
        parsed.append(TranscriptSegment(start_ms=start_ms, end_ms=end_ms, text=seg_text))
    return tuple(parsed)


def read_local_worker_result(
    result_path: Path,
    root: Path,
    *,
    expected_model: str,
) -> TranscriptionResult:
    raw = read_confined_text(result_path, root, max_bytes=_LOCAL_WORKER_RESULT_BYTES)
    if raw is None:
        raise _LocalUnavailable("local transcription worker returned no safe result")
    try:
        raw_payload: object = json.loads(raw)
    except (RecursionError, ValueError) as exc:
        raise _LocalUnavailable("local transcription worker returned invalid JSON") from exc
    if not isinstance(raw_payload, dict):
        raise _LocalUnavailable("local transcription worker returned an invalid result")
    payload = cast("dict[str, object]", raw_payload)
    text = payload.get("text")
    provider = payload.get("provider")
    model = payload.get("model")
    language = payload.get("language", "")
    duration = payload.get("duration_s", 0.0)
    raw_notes = payload.get("notes", [])
    if (
        not isinstance(text, str)
        or len(text.encode("utf-8")) > _LOCAL_WORKER_RESULT_BYTES
        or not isinstance(provider, str)
        or provider != "faster-whisper"
        or not isinstance(model, str)
        or model != expected_model
        or not isinstance(language, str)
        or len(language) > 32
        or isinstance(duration, bool)
        or not isinstance(duration, int | float)
        or not math.isfinite(float(duration))
        or float(duration) < 0
        or not isinstance(raw_notes, list)
    ):
        raise _LocalUnavailable("local transcription worker returned invalid fields")
    notes_items = cast("list[object]", raw_notes)
    if len(notes_items) > 32:
        raise _LocalUnavailable("local transcription worker returned invalid fields")
    notes: list[str] = []
    for note in notes_items:
        if not isinstance(note, str) or len(note) > 256:
            raise _LocalUnavailable("local transcription worker returned invalid fields")
        notes.append(note)
    segments = _parse_worker_segments(payload.get("segments"))
    return TranscriptionResult(
        text=text,
        provider=provider,
        model=model,
        language=language,
        duration_s=float(duration),
        notes=notes,
        segments=segments,
    )


_read_local_worker_result = read_local_worker_result


def run_local_worker_process(
    request_path: Path,
    result_path: Path,
    progress_path: Path,
    root: Path,
    *,
    timeout_seconds: float,
    progress: ProgressCallback | None,
) -> None:
    trusted_cwd, child_env = package_install_context()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process = subprocess.Popen(
        [
            str(Path(sys.executable).resolve(strict=True)),
            "-P",
            "-m",
            "distill.ingestors._transcribe_worker",
            str(request_path),
            str(result_path),
            str(progress_path),
        ],
        cwd=trusted_cwd,
        env=child_env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        start_new_session=os.name != "nt",
    )
    stderr_stream = process.stderr
    if stderr_stream is None:
        terminate_isolated_process_tree(process)
        raise _LocalUnavailable("local worker did not expose a diagnostic pipe")
    diagnostic_tail, diagnostic_thread = start_bounded_pipe_drain(
        stderr_stream,
        limit=_LOCAL_WORKER_DIAGNOSTIC_BYTES,
        thread_name="distill-local-transcription-diagnostics",
    )
    watcher = _start_local_progress_watcher(progress_path, root, progress)
    job_handle: int | None = None
    try:
        job_handle = assign_windows_memory_job(
            process,
            job_memory_bytes=_LOCAL_WORKER_MEMORY_BYTES,
        )
        worker_stdin = process.stdin
        if worker_stdin is None:
            raise _LocalUnavailable("local worker did not expose a control pipe")
        worker_stdin.write(b"1")
        worker_stdin.close()
        process.stdin = None
        wait_for_process_budget(
            process,
            timeout_seconds=timeout_seconds,
            memory_limit_bytes=_LOCAL_WORKER_MEMORY_BYTES,
        )
    except ProcessBudgetExceeded as exc:
        raise _LocalUnavailable(f"local transcription exceeded its {exc.kind} budget") from exc
    finally:
        terminate_isolated_process_tree(process)
        close_windows_job(job_handle)
        watcher.close()
        diagnostic_thread.join(timeout=1)
        with contextlib.suppress(OSError):
            stderr_stream.close()
        diagnostic_thread.join(timeout=1)
    if watcher.errors:
        raise watcher.errors[0]
    if process.returncode != 0:
        detail = _clean_worker_diagnostic(diagnostic_tail.bytes())
        if detail:
            _log.warning("local transcription worker failed: %s", detail)
        raise _LocalUnavailable(
            f"local transcription worker exited with status {process.returncode}"
        )


_run_local_worker_process = run_local_worker_process
