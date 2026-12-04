"""OpenAI file-transcription client.

Lives under ``distill/llm/`` because the architectural test
``test_no_openai_construction_outside_llm`` enforces that direct
``OpenAI()`` construction stays in the LLM layer. Transcription is a
different OpenAI API surface than chat completions, but the same
client-construction discipline applies.

The ingestion layer (``distill/ingestors/transcribe.py``) imports and
calls :func:`transcribe_with_openai`; it does not construct the client
itself.
"""

from __future__ import annotations

from pathlib import Path

from openai import OpenAI

from distill.llm.metadata import OPENAI_TRANSCRIPTION_MODEL

__all__ = ["transcribe_with_openai"]


_OPENAI_TRANSCRIPTION_MAX_BYTES = 25 * 1024 * 1024  # 25 MB upload cap per OpenAI's docs


def _transcription_text(result: object) -> str:
    """Accept a transcript string or the SDK's structured response."""
    response_text: object = result if isinstance(result, str) else getattr(result, "text", None)
    if not isinstance(response_text, str) or not response_text.strip():
        raise RuntimeError("OpenAI returned no usable transcript")
    return response_text


def transcribe_with_openai(
    media_path: Path,
    api_key: str,
    *,
    model: str = OPENAI_TRANSCRIPTION_MODEL,
    vocabulary_hint: str = "",
) -> str:
    """Transcribe *media_path* via the OpenAI file-transcription API.

    ``vocabulary_hint`` becomes the ``prompt`` parameter, which supplies context such as
    proper nouns. The caller bounds the hint. Use the default JSON format.

    Raises :class:`ValueError` if *media_path* exceeds OpenAI's
    documented 25 MB upload cap, surfacing the limit upfront instead of
    waiting for the API's HTTP 413. Callers that need to handle longer
    audio should chunk the file or use ``distill.llm.grok_stt`` instead
    (Grok STT supports up to 500 MB per call).
    """
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not configured")
    size_bytes = media_path.stat().st_size
    if size_bytes > _OPENAI_TRANSCRIPTION_MAX_BYTES:
        raise ValueError(
            f"OpenAI transcription rejects files larger than 25 MB; "
            f"{media_path.name} is {size_bytes / 1_000_000:.1f} MB. "
            "Use Grok STT (500 MB cap) or local faster-whisper instead."
        )

    client = OpenAI(api_key=api_key, max_retries=0)
    with media_path.open("rb") as fh:
        if vocabulary_hint:
            result = client.audio.transcriptions.create(
                file=fh,
                model=model,
                prompt=vocabulary_hint,
            )
        else:
            result = client.audio.transcriptions.create(
                file=fh,
                model=model,
            )
    return _transcription_text(result)
