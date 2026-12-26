"""Paired synthetic evidence availability checks for the offline ask benchmark."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from distill.config import DistillConfig
from distill.pipeline.ask import (
    _gather_sources,  # pyright: ignore[reportPrivateUsage] -- replay production retrieval up to the model boundary
)

_TOPIC = "night-service"
_QUESTION = "Should night bus stops adopt timed transfers to reduce missed connections?"
_VARIANTS = ("interchange audit passenger arrivals", "interchange audit late boardings")


@dataclass(frozen=True, slots=True)
class _Span:
    source_id: str
    anchor: str
    text: str

    @property
    def key(self) -> str:
        return f"{self.source_id}#{self.anchor}"

    @property
    def path(self) -> str:
        return f"topics/{_TOPIC}/papers/{self.anchor}_Paper.md"

    @property
    def fragment(self) -> str:
        return f"<!-- anchor: {self.anchor} -->\n{self.text}"


# Labels and caller queries are fixed before either retrieval arm runs.
_PILOT = _Span(
    "pilot",
    "night-count",
    "Timed transfers cut missed connections from 21 to 12 on the night bus.",
)
_AUDIT = _Span(
    "audit",
    "boarding-count",
    "The interchange audit counted 14 late boardings among 230 passenger arrivals.",
)
_REPEAT = _Span(
    "pilot",
    "briefing",
    "The same night bus pilot reported nine fewer missed connections with timed transfers.",
)
_LIMIT = _Span(
    "winter",
    "weather",
    "At icy hillside stops only, timed transfers increased missed connections on the night bus.",
)
_REQUIRED = (_PILOT, _AUDIT)
_DISTRACTORS = (
    _Span("lighting", "lamps", "Lighting maintenance at bus stops."),
    _Span("fares", "tickets", "Fare transfers and ticket printing."),
    _Span("depots", "parking", "Night parking allocations for scheduled maintenance."),
    _Span("signs", "maps", "Map design for new stops."),
)


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """Availability in the actual prompt excerpts, with source and anchor identity."""

    case_id: str
    queries: tuple[str, ...]
    selected_paths: tuple[str, ...]
    visible_spans: tuple[str, ...]
    overlapping_sources: tuple[str, ...]
    contrary_visible: bool
    all_required_visible: bool
    absent_from_corpus: tuple[str, ...]
    missed_by_retrieval: tuple[str, ...]


def _evaluate(
    config: DistillConfig,
    case_id: str,
    spans: tuple[_Span, ...],
    queries: tuple[str, ...],
) -> DecisionResult:
    paths: dict[str, str] = {}
    receipts: list[tuple[str, str]] = []
    _gather_sources(
        config, _TOPIC, _QUESTION, extra_queries=queries, paths=paths, source_receipts=receipts
    )
    excerpts = {paths[handle]: body for handle, body in receipts}
    visible = tuple(span for span in spans if span.fragment in excerpts.get(span.path, ""))
    counts = Counter(span.source_id for span in visible)
    return DecisionResult(
        case_id=case_id,
        queries=(_QUESTION, *queries),
        selected_paths=tuple(excerpts),
        visible_spans=tuple(span.key for span in visible),
        overlapping_sources=tuple(source for source, count in counts.items() if count > 1),
        contrary_visible=_LIMIT in visible,
        all_required_visible=all(span in visible for span in _REQUIRED),
        absent_from_corpus=tuple(span.key for span in _REQUIRED if span not in spans),
        missed_by_retrieval=tuple(
            span.key for span in _REQUIRED if span in spans and span not in visible
        ),
    )


def evaluate_decision_retrieval() -> tuple[DecisionResult, ...]:
    """Compare raw and caller queries on two isolated corpora differing by one source."""
    rows: list[DecisionResult] = []
    for case_id, extra in (("complete", (_AUDIT,)), ("audit-unavailable", ())):
        spans = (_PILOT, _REPEAT, _LIMIT, *_DISTRACTORS, *extra)
        with TemporaryDirectory() as root:
            config = DistillConfig(distill_output_dir=Path(root))
            for span in spans:
                path = config.library_dir / span.path
                path.parent.mkdir(parents=True, exist_ok=True)
                intro = (
                    "## Notes\n\n" + "Background schedule entry. " * 250 if span == _AUDIT else ""
                )
                path.write_text(
                    f'---\ntype: "paper"\nsource_id: "{span.source_id}"\n---\n\n'
                    f"{intro}\n\n## {span.anchor}\n\n{span.fragment}\n",
                    encoding="utf-8",
                    newline="\n",
                )
            for queries in ((), _VARIANTS):
                rows.append(_evaluate(config, case_id, spans, queries))
    return tuple(rows)
