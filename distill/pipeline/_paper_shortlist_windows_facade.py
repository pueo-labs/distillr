# pyright: strict
"""Windows shortlist facade over the qualified handle-relative storage backend."""

from __future__ import annotations

from pathlib import PurePath

from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_native import component, split_absolute
from distill.pipeline._paper_shortlist_windows_storage import (
    WindowsObservation,
    WindowsShortlistBackend,
)

__all__ = [
    "append_cost_row",
    "preflight",
    "publish",
    "read",
    "read_observation",
    "require_native",
]


def _backend() -> WindowsShortlistBackend:
    try:
        return WindowsShortlistBackend()
    except (OSError, AttributeError) as exc:
        raise PaperShortlistError("Safe native Windows shortlist storage is unavailable") from exc


def require_native() -> None:
    """Probe actual native architecture and API admission, not just platform name."""
    _backend()


def _check_library(library: PurePath, observation: WindowsObservation) -> None:
    drive, names = split_absolute(str(library))
    if observation.drive != drive or observation.names != names:
        raise PaperShortlistError("Windows shortlist admission does not match configured library")


def _complete(observation: WindowsObservation) -> bool:
    return len(observation.prefix) == len(observation.names) + 1


def _directory(topic: str) -> tuple[str, ...]:
    return ("topics", component(topic), ".distill", "shortlists")


def preflight(library: PurePath, topic: str) -> WindowsObservation:
    """Observe the full existing prefix before any discovery, and check pointers."""
    directory = _directory(topic)
    backend = _backend()
    observation = backend.observe(str(library))
    if _complete(observation):
        with backend.open_library(observation) as opened:
            opened.inspect_pointer((*directory, "latest"))
            opened.inspect_pointer((".distill", "last-paper-shortlist.json"))
    return observation


def read_observation(library: PurePath) -> WindowsObservation:
    observation = _backend().observe(str(library))
    if not _complete(observation):
        raise FileNotFoundError("Windows shortlist library does not exist")
    return observation


def read(library: PurePath, observation: WindowsObservation, path: PurePath, cap: int) -> bytes:
    _check_library(library, observation)
    try:
        relative = path.relative_to(library).parts
    except ValueError as exc:
        raise PaperShortlistError("Shortlist path escapes the library root") from exc
    if not relative:
        raise PaperShortlistError("Shortlist path is the library root")
    try:
        with _backend().open_library(observation) as opened:
            return opened.read(relative, cap)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PaperShortlistError(f"Could not securely read Windows shortlist {path.name}") from exc


def publish(
    library: PurePath,
    observation: WindowsObservation,
    topic: str,
    shortlist_id: str,
    content: bytes,
    topic_pointer: bytes,
    library_pointer: bytes,
) -> WindowsObservation:
    """Publish through one held chain; return the exact admitted *current* chain."""
    _check_library(library, observation)
    directory = _directory(topic)
    try:
        with _backend().open_library(observation, create=not _complete(observation)) as opened:
            opened.publish_immutable((*directory, f"{shortlist_id}.json"), content)
            opened.publish_pointer((*directory, "latest"), topic_pointer)
            opened.publish_pointer((".distill", "last-paper-shortlist.json"), library_pointer)
            return opened.observation()
    except OSError as exc:
        raise PaperShortlistError("Could not securely publish Windows shortlist") from exc


def append_cost_row(library: PurePath, observation: WindowsObservation, serialized: str) -> None:
    _check_library(library, observation)
    if not _complete(observation):
        raise PaperShortlistError("No admitted library root for the preview cost ledger")
    try:
        with _backend().open_library(observation) as opened:
            opened.append_cost_row(serialized)
    except OSError as exc:
        raise PaperShortlistError("Could not safely record Windows preview cost ledger") from exc
