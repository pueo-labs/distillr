# pyright: strict
"""Offline known-item retrieval benchmark for ``distill ask`` (Issue #147).

Measures ``recall@1``, ``recall@6``, ``MRR``, ``nDCG@10``, and ``section_hit@6``
against real paper insight artifacts under
``examples/library/topics/claim-verification/`` (note: the example corpus ships
6 paper insights and 1 paper synthesis, with no ``claims.jsonl``).

Also provides:
- an expanded 19-artifact temporary corpus adding 12 domain-adjacent distractor
  notes so ``recall@6`` discriminates rather than saturating on 7 artifacts;
- a deterministic before-vs-after excerpt-reach comparison replaying the
  pre-#145 enclosing-section overlap selector against the shipped #145
  leaf-section BM25 selector on long titled sectioned receipts.
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from distill.config import DistillConfig
from distill.library.paths import strip_frontmatter
from distill.pipeline.ask import (
    _select_ask_results,  # pyright: ignore[reportPrivateUsage] -- eval measures exact production selector
    _select_source_excerpt_with_section,  # pyright: ignore[reportPrivateUsage] -- eval measures exact production excerpt scorer
    fuse_search_results_rrf,
)
from distill.pipeline.search import (
    SearchResult,
    extract_section_with_xrefs,
    read_search_result,
    search_corpus,
    search_corpus_queries,
)

__all__ = [
    "EXAMPLE_LIBRARY_ROOT",
    "EXAMPLE_TOPIC",
    "ExcerptReachComparison",
    "LongReceiptProbe",
    "RetrievalCase",
    "RetrievalMetrics",
    "RetrievalOutcome",
    "RetrievalReport",
    "build_expanded_example_corpus",
    "default_long_receipt_probes",
    "default_retrieval_cases",
    "evaluate_excerpt_reach_comparison",
    "evaluate_retrieval",
    "fuse_rrf",
    "held_out_limit_cases",
    "legacy_enclosing_select_excerpt",
]

EXAMPLE_LIBRARY_ROOT = Path(__file__).resolve().parents[2] / "examples" / "library"
EXAMPLE_TOPIC = "claim-verification"

_AUTO_GDA = (
    "topics/claim-verification/papers/"
    "auto-gda-automatic-domain-adaptation-for-efficient-grounding-verificat_2410034/"
    "auto_gda_automatic_domain_adaptation_for_efficient_grounding_verificat_2410034_Insights.md"
)
_CLAIM_DECOMP = (
    "topics/claim-verification/papers/"
    "generating-literal-and-implied-subquestions-to-fact-check-complex-clai_2205069/"
    "generating_literal_and_implied_subquestions_to_fact_check_complex_clai_2205069_Insights.md"
)
_QUANTEMP = (
    "topics/claim-verification/papers/"
    "quantemp-a-real-world-open-domain-benchmark-for-fact-checking-numerica_2403171/"
    "quantemp_a_real_world_open_domain_benchmark_for_fact_checking_numerica_2403171_Insights.md"
)
_SUCEA = (
    "topics/claim-verification/papers/"
    "sucea-reasoning-intensive-retrieval-for-adversarial-fact-checking-thro_2506045/"
    "sucea_reasoning_intensive_retrieval_for_adversarial_fact_checking_thro_2506045_Insights.md"
)
_GEOM_TRUTH = (
    "topics/claim-verification/papers/"
    "the-geometry-of-truth-layer-wise-semantic-dynamics-for-hallucination-d_2510049/"
    "the_geometry_of_truth_layer_wise_semantic_dynamics_for_hallucination_d_2510049_Insights.md"
)
_WEAK_DISTILL = (
    "topics/claim-verification/papers/"
    "weakly-supervised-distillation-of-hallucination-signals-into-transform_2604062/"
    "weakly_supervised_distillation_of_hallucination_signals_into_transform_2604062_Insights.md"
)


@dataclass(frozen=True, slots=True)
class RetrievalCase:
    """One known-item retrieval case bound to a real example-corpus section."""

    case_id: str
    question: str
    expected_source: str
    expected_section: str
    expected_evidence: str
    overlap: Literal["high", "low"]
    caller_queries: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RetrievalMetrics:
    """Summary ranking and section-reach metrics for one slice of cases."""

    case_count: int
    recall_at_1: float
    recall_at_6: float
    mrr: float
    ndcg_at_10: float
    section_hit_at_6: float


@dataclass(frozen=True, slots=True)
class RetrievalOutcome:
    """One query's raw ranking and selected evidence, without document text."""

    case_id: str
    rank_at_10: int | None
    selected_paths: tuple[str, ...]
    evidence_visible: bool


@dataclass(frozen=True, slots=True)
class RetrievalReport:
    """Overall plus high-overlap control and low-overlap query metrics."""

    overall: RetrievalMetrics
    high_overlap: RetrievalMetrics
    low_overlap: RetrievalMetrics
    outcomes: tuple[RetrievalOutcome, ...] = ()


@dataclass(frozen=True, slots=True)
class LongReceiptProbe:
    """One long titled sectioned receipt with evidence sitting beyond char 6,000."""

    probe_id: str
    question: str
    markdown: str
    expected_evidence: str


@dataclass(frozen=True, slots=True)
class ExcerptReachComparison:
    """Before-vs-after excerpt reach comparing pre-#145 and shipped #145 selectors."""

    total: int
    before_hits: int
    after_hits: int


def held_out_limit_cases() -> tuple[RetrievalCase, ...]:
    """Separate questions and target spans on the six existing public insights."""
    pairs = (
        (
            "adaptation",
            _AUTO_GDA,
            "passage clustering/summarization",
            "What could stand in for missing reference material during transfer?",
            "What surrogates replace unavailable evidence passages in Auto-GDA?",
            "grounding verification domain adaptation",
        ),
        (
            "decomposition",
            _CLAIM_DECOMP,
            "18% recall on implied subquestions",
            "How often can a bare assertion recover unstated lines of inquiry?",
            "What recall on implied subquestions is possible from the claim alone?",
            "literal implied questions generation",
        ),
        (
            "numerical",
            _QUANTEMP,
            "over-represent refuted claims",
            "Which verdict occurs disproportionately often in the collection of figures?",
            "Which claims do fact-checker distributions over-represent in QuanTemp?",
            "numerical benchmark class imbalance",
        ),
        (
            "editing",
            _SUCEA,
            "200 + 358 instances",
            "How big were the two pools affordable for testing corrections?",
            "How many instances fit the SUCEA test sets under budget limits?",
            "adversarial fact checking segmentation editing",
        ),
        (
            "geometry",
            _GEOM_TRUTH,
            "all-MiniLM-L6-v2",
            "Which component defines the reference space for detecting invented answers?",
            "Which truth encoder determines the quality of the geometry analysis?",
            "hallucination semantic alignment layer",
        ),
        (
            "distillation",
            _WEAK_DISTILL,
            "SQuAD v2 Wikipedia passages, and greedy decoding",
            "Where did the reading material come from and how were completions sampled?",
            "What passages and decoding policy restrict the weakly supervised experiments?",
            "hidden states distillation hallucination labels",
        ),
    )
    return tuple(
        RetrievalCase(
            case_id=f"limit-{label}-{'low' if is_low else 'high'}",
            question=low if is_low else high,
            expected_source=source,
            expected_section="Limits and Open Questions",
            expected_evidence=evidence,
            overlap="low" if is_low else "high",
            caller_queries=(variant,),
        )
        for label, source, evidence, low, high, variant in pairs
        for is_low in (True, False)
    )


def default_retrieval_cases() -> tuple[RetrievalCase, ...]:
    """Return 36 curated known-item cases (6 per paper: 3 high, 3 low overlap)."""
    return (
        # Auto-GDA (2410.03461v2)
        RetrievalCase(
            case_id="auto-gda-high-1",
            question="How does Auto-GDA adapt DeBERTaV2 and FLAN-T5 using Optuna tuning?",
            expected_source=_AUTO_GDA,
            expected_section="Methods and Evidence",
            expected_evidence="Optuna (50 trials)",
            overlap="high",
            caller_queries=("Auto-GDA DeBERTaV2 FLAN-T5 Optuna", "unsupervised domain adaptation"),
        ),
        RetrievalCase(
            case_id="auto-gda-high-2",
            question="What ROC-AUC improvement did Auto-GDA achieve on DeBERTaV2 across RAGTruth and SummEdits?",
            expected_source=_AUTO_GDA,
            expected_section="Methods and Evidence",
            expected_evidence="0.708 avg to 0.878",
            overlap="high",
            caller_queries=("Auto-GDA ROC-AUC DeBERTaV2 RAGTruth", "0.878 SummEdits"),
        ),
        RetrievalCase(
            case_id="auto-gda-high-3",
            question="What are the inference times of DeBERTaV2 versus GPT-4o and AlignScore in Table 3?",
            expected_source=_AUTO_GDA,
            expected_section="Methods and Evidence",
            expected_evidence="2.12 sec/50 samples",
            overlap="high",
            caller_queries=("DeBERTaV2 GPT-4o AlignScore inference times",),
        ),
        RetrievalCase(
            case_id="auto-gda-low-1",
            question="Which method creates synthetic labeled examples without human annotation to specialize compact entailment models?",
            expected_source=_AUTO_GDA,
            expected_section="Summary",
            expected_evidence="unsupervised domain adaptation framework",
            overlap="low",
            caller_queries=(
                "synthetic training data NLI entailment",
                "domain adaptation grounding verification",
            ),
        ),
        RetrievalCase(
            case_id="auto-gda-low-2",
            question="How does a student verifier outscore the weak judge that initially supplied its certainty estimates?",
            expected_source=_AUTO_GDA,
            expected_section="Core Contribution",
            expected_evidence="surpass their teacher",
            overlap="low",
            caller_queries=(
                "teacher model uncertainty estimation",
                "Beta hyperprior label correctness",
            ),
        ),
        RetrievalCase(
            case_id="auto-gda-low-3",
            question="What prevents the adaptive pipeline from handling several subject areas inside a single fine-tuned checkpoint?",
            expected_source=_AUTO_GDA,
            expected_section="Limits and Open Questions",
            expected_evidence="separate adapted model per domain",
            overlap="low",
            caller_queries=(
                "multi-domain adaptation degradation",
                "separate adapted model per domain",
            ),
        ),
        # CLAIMDECOMP (2205.06938v3)
        RetrievalCase(
            case_id="claimdecomp-high-1",
            question="How many subquestions does CLAIMDECOMP collect from PolitiFact political claims?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Methods and Evidence",
            expected_evidence="6,555 subquestions",
            overlap="high",
            caller_queries=("CLAIMDECOMP PolitiFact 6,555",),
        ),
        RetrievalCase(
            case_id="claimdecomp-high-2",
            question="How do QG-MULTIPLE and QG-NUCLEUS compare on human recall for literal and implied questions?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Methods and Evidence",
            expected_evidence="recovers 0.58 overall",
            overlap="high",
            caller_queries=("QG-MULTIPLE QG-NUCLEUS recall",),
        ),
        RetrievalCase(
            case_id="claimdecomp-high-3",
            question="What is the implied subquestion typology breakdown across domain knowledge and context?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Methods and Evidence",
            expected_evidence="domain knowledge 38.8%",
            overlap="high",
            caller_queries=("implied subquestion typology domain knowledge",),
        ),
        RetrievalCase(
            case_id="claimdecomp-low-1",
            question="How can breaking an intricate assertion into binary yes-no prompts uncover unstated background requirements?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Core Contribution",
            expected_evidence="yes-no subquestions",
            overlap="low",
            caller_queries=(
                "literal implied subquestions decomposition",
                "explicit implicit reasoning",
            ),
        ),
        RetrievalCase(
            case_id="claimdecomp-low-2",
            question="Why do automated text-overlap metrics fall short when deciding whether two generated probes mean the same thing?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Limits and Open Questions",
            expected_evidence="Pearson 0.21",
            overlap="low",
            caller_queries=(
                "ROUGE BERTScore question equivalence",
                "automatic metrics human judgments",
            ),
        ),
        RetrievalCase(
            case_id="claimdecomp-low-3",
            question="Which earlier briefing framework should be contrasted on identical assertions to check missing coverage?",
            expected_source=_CLAIM_DECOMP,
            expected_section="Follow-Up Research",
            expected_evidence="QABriefs",
            overlap="low",
            caller_queries=(
                "briefing dataset coverage comparison",
                "claim decomposition follow-up",
            ),
        ),
        # QuanTemp (2403.17169v3)
        RetrievalCase(
            case_id="quantemp-high-1",
            question="How many real-world numerical claims and snippets are in the QuanTemp benchmark?",
            expected_source=_QUANTEMP,
            expected_section="Summary",
            expected_evidence="15,514 real-world numerical claims",
            overlap="high",
            caller_queries=("QuanTemp 15,514 numerical claims",),
        ),
        RetrievalCase(
            case_id="quantemp-high-2",
            question="How does QuanTemp split claims across statistical, temporal, interval, and comparison categories?",
            expected_source=_QUANTEMP,
            expected_section="Core Contribution",
            expected_evidence="statistical (47%)",
            overlap="high",
            caller_queries=("QuanTemp statistical temporal interval comparison",),
        ),
        RetrievalCase(
            case_id="quantemp-high-3",
            question="What macro-F1 did QuanTemp report for NumT5 and FinQA-Roberta-Large on numerical claims?",
            expected_source=_QUANTEMP,
            expected_section="Practical Implications",
            expected_evidence="11.78% macro-F1",
            overlap="high",
            caller_queries=("NumT5 FinQA-Roberta-Large macro-F1",),
        ),
        RetrievalCase(
            case_id="quantemp-low-1",
            question="Which corpus prevents test-time cheating by stripping out more than a hundred-fifty debunking websites?",
            expected_source=_QUANTEMP,
            expected_section="Methods and Evidence",
            expected_evidence=">150 fact-checking domains",
            overlap="low",
            caller_queries=("fact-checking domains leakage filtering", "evidence corpus benchmark"),
        ),
        RetrievalCase(
            case_id="quantemp-low-2",
            question="Why do statements mixing contradictory evidence stay the toughest outcome category to classify accurately?",
            expected_source=_QUANTEMP,
            expected_section="Limits and Open Questions",
            expected_evidence="Conflicting-class F1 reaches only 47.33",
            overlap="low",
            caller_queries=(
                "conflicting class F1 numerical claims",
                "comparison interval difficulty",
            ),
        ),
        RetrievalCase(
            case_id="quantemp-low-3",
            question="How are quantitative noun phrases isolated during candidate statement curation?",
            expected_source=_QUANTEMP,
            expected_section="Summary",
            expected_evidence="constituency parsing",
            overlap="low",
            caller_queries=("POS tags constituency parsing numerical", "claim curation filtering"),
        ),
        # SUCEA (2506.04583v1)
        RetrievalCase(
            case_id="sucea-high-1",
            question="How does SUCEA perform on FOOLMETWICE with Contriever and GPT-4o-mini versus RALM?",
            expected_source=_SUCEA,
            expected_section="Methods and Evidence",
            expected_evidence="75.0% vs. RALM 67.5%",
            overlap="high",
            caller_queries=("SUCEA FOOLMETWICE Contriever RALM",),
        ),
        RetrievalCase(
            case_id="sucea-high-2",
            question="What qualitative error types did SUCEA find across 50 samples including overgeneration?",
            expected_source=_SUCEA,
            expected_section="Methods and Evidence",
            expected_evidence="too fine-grained segmentation 22/50",
            overlap="high",
            caller_queries=("SUCEA segmentation overgeneration 22/50",),
        ),
        RetrievalCase(
            case_id="sucea-high-3",
            question="What hallucination rate does SUCEA report for constrained evidence-grounded editing?",
            expected_source=_SUCEA,
            expected_section="Methods and Evidence",
            expected_evidence="6.0% under constrained prompts",
            overlap="high",
            caller_queries=("SUCEA hallucination rate editing 6.0%",),
        ),
        RetrievalCase(
            case_id="sucea-low-1",
            question="How does rewriting a standalone statement using hints from an initial missed lookup boost passage recall?",
            expected_source=_SUCEA,
            expected_section="Core Contribution",
            expected_evidence="evidence-grounded claim-editing",
            overlap="low",
            caller_queries=("paraphrasing retrieval failures hint", "claim decomposition editing"),
        ),
        RetrievalCase(
            case_id="sucea-low-2",
            question="What causes a backbone model's memorized beliefs to overpower the retrieved encyclopedic snippets?",
            expected_source=_SUCEA,
            expected_section="Limits and Open Questions",
            expected_evidence="parametric knowledge overriding evidence",
            overlap="low",
            caller_queries=(
                "parametric knowledge overriding evidence",
                "adversarial fact-checking Wikipedia",
            ),
        ),
        RetrievalCase(
            case_id="sucea-low-3",
            question="Which standalone step fixes dangling pronouns before looking up Wikipedia passages?",
            expected_source=_SUCEA,
            expected_section="Summary",
            expected_evidence="decontextualization",
            overlap="low",
            caller_queries=(
                "segmentation decontextualization pronouns",
                "atomic sub-claims retrieval",
            ),
        ),
        # The Geometry of Truth (2510.04933v1)
        RetrievalCase(
            case_id="geom-truth-high-1",
            question="How does Layer-wise Semantic Dynamics compute trajectory alignment, velocity, and acceleration?",
            expected_source=_GEOM_TRUTH,
            expected_section="Methods and Evidence",
            expected_evidence="layer-wise alignment A(",
            overlap="high",
            caller_queries=("LSD Layer-wise Semantic Dynamics alignment velocity",),
        ),
        RetrievalCase(
            case_id="geom-truth-high-2",
            question="What Cohen's d effect size did alignment metrics achieve on GPT-2 in Geometry of Truth?",
            expected_source=_GEOM_TRUTH,
            expected_section="Methods and Evidence",
            expected_evidence="2.8",
            overlap="high",
            caller_queries=("Geometry of Truth GPT-2 Cohen",),
        ),
        RetrievalCase(
            case_id="geom-truth-high-3",
            question="What speedup does single-forward-pass LSD report compared to sampling baselines like SelfCheckGPT?",
            expected_source=_GEOM_TRUTH,
            expected_section="Practical Implications",
            expected_evidence="single-forward-pass design",
            overlap="high",
            caller_queries=("LSD SelfCheckGPT speedup",),
        ),
        RetrievalCase(
            case_id="geom-truth-low-1",
            question="Which approach treats truthful versus fabricated outputs as converging or drifting curves through transformer depth?",
            expected_source=_GEOM_TRUTH,
            expected_section="Core Contribution",
            expected_evidence="semantic manifold",
            overlap="low",
            caller_queries=(
                "semantic trajectory hallucination detection",
                "hidden-state contrastive loss",
            ),
        ),
        RetrievalCase(
            case_id="geom-truth-low-2",
            question="Why might results drawn strictly from a tiny 117-million-parameter decoder fail to carry over to modern giants?",
            expected_source=_GEOM_TRUTH,
            expected_section="Limits and Open Questions",
            expected_evidence="only GPT-2 (117M parameters)",
            overlap="low",
            caller_queries=(
                "small decoder transformer encoder dependence",
                "hallucination generalization",
            ),
        ),
        RetrievalCase(
            case_id="geom-truth-low-3",
            question="Which rate-of-change statistics barely separated fabricated responses from factual ones?",
            expected_source=_GEOM_TRUTH,
            expected_section="Methods and Evidence",
            expected_evidence="negligible separation",
            overlap="low",
            caller_queries=("velocity acceleration metrics separation", "layer-wise hallucination"),
        ),
        # Weakly Supervised Distillation (2604.06277v1)
        RetrievalCase(
            case_id="weak-distill-high-1",
            question="What held-out test AUC, PR-AUC, F1, and ECE did hierarchical probe M3 reach on LLaMA-2-7B?",
            expected_source=_WEAK_DISTILL,
            expected_section="Methods and Evidence",
            expected_evidence="AUC 0.8577, PR-AUC 0.7057",
            overlap="high",
            caller_queries=("M3 probe LLaMA-2-7B AUC 0.8577",),
        ),
        RetrievalCase(
            case_id="weak-distill-high-2",
            question="What tensor shape and dataset split are used in the 15,000-sample LLaMA-2-7B SQuAD v2 corpus?",
            expected_source=_WEAK_DISTILL,
            expected_section="Methods and Evidence",
            expected_evidence="10,500-row train/development pool",
            overlap="high",
            caller_queries=("LLaMA-2-7B SQuAD v2 15,000-sample",),
        ),
        RetrievalCase(
            case_id="weak-distill-high-3",
            question="What probe-only latency range and Mistral-7B-Instruct judge signal are used in weak supervision?",
            expected_source=_WEAK_DISTILL,
            expected_section="Methods and Evidence",
            expected_evidence="Mistral-7B judge output",
            overlap="high",
            caller_queries=("Mistral-7B-Instruct weak-supervision probe latency",),
        ),
        RetrievalCase(
            case_id="weak-distill-low-1",
            question="How can offline verification labels be baked into compact classifiers over cached decoder activations so inference needs no extra judge?",
            expected_source=_WEAK_DISTILL,
            expected_section="Core Contribution",
            expected_evidence="representation-level distillation",
            overlap="low",
            caller_queries=(
                "weakly supervised distillation probes",
                "hidden-state activations classifiers",
            ),
        ),
        RetrievalCase(
            case_id="weak-distill-low-2",
            question="Which multi-query gated architecture fuses tokens across layers before running a transformer encoder?",
            expected_source=_WEAK_DISTILL,
            expected_section="Methods and Evidence",
            expected_evidence="M4: token-wise multi-query cross-layer attention",
            overlap="low",
            caller_queries=(
                "cross-layer attention gated residual fusion",
                "probe architectures transformer",
            ),
        ),
        RetrievalCase(
            case_id="weak-distill-low-3",
            question="Why does chopping decoding tensors at ninety-six steps leave long-generation behavior untested?",
            expected_source=_WEAK_DISTILL,
            expected_section="Limits and Open Questions",
            expected_evidence="truncated at 96 tokens",
            overlap="low",
            caller_queries=("hidden states truncated 96 tokens", "long generation greedy decoding"),
        ),
    )


_DISTRACTOR_DOCS: tuple[tuple[str, str, str], ...] = (
    (
        "dist_rag_chunking",
        "Semantic Chunking Strategies for Retrieval-Augmented Generation",
        "Compares fixed-window overlap chunking, recursive markdown splitting, and embedding boundary detection "
        "on enterprise documentation corpora using recall and latency budgets. Evaluates BM25, dense bi-encoders, "
        "and cross-encoder rerankers with zero hallucination labels.",
    ),
    (
        "dist_citation_graphs",
        "Citation Graph Independence Signals for Research Synthesis",
        "Measures shared upstream references and co-citation overlap across academic corpora to detect when "
        "multiple summaries derive from a single original study or press release rather than independent replications.",
    ),
    (
        "dist_bm25_tuning",
        "BM25 Term Saturation and Document Length Normalization",
        "Studies k1 and b hyperparameter sensitivity across short web snippets and long technical manuals. "
        "Notes that Snowball stemming improves average BEIR nDCG@10 modestly but hurts precision on entity-heavy subsets.",
    ),
    (
        "dist_entailment_cal",
        "Threshold Calibration for Lightweight Entailment Checkers",
        "Analyzes precision, recall, and false-pass rates for local DeBERTa and FLAN-T5 entailment checkers "
        "at thresholds 0.3 through 0.9 across supported, wrong-paper, and perturbed numeric claim families.",
    ),
    (
        "dist_mcp_schemas",
        "Typed Output Schemas for Research Agent Tooling",
        "Documents structured JSON envelopes, closed outcome enums, and isError signaling for MCP tools "
        "serving citation-backed corpus search and bounded read-only drilldowns.",
    ),
    (
        "dist_pdf_layout",
        "Bounded PDF Extraction Versus Native HTML Capture",
        "Profiles subprocess startup overhead for pypdf text extraction against linear stdlib HTML parsing "
        "for academic preprints with nested headings, tables, MathML annotations, and bibliography lists.",
    ),
    (
        "dist_numeric_tables",
        "Unit Preservation in Extracted Financial and Scientific Tables",
        "Catalogs footnote unit loss, multi-level column header flattening, and rounding drift when converting "
        "PDF tables into plain Markdown pipe tables for numeric verification.",
    ),
    (
        "dist_prompt_injection",
        "Trust Boundaries for Retrieved Second-Hop Corpus Content",
        "Designs prompt delimiters, citation handle allowlists, and strict promotion gates so poisoned "
        "third-party documents cannot steer derived syntheses or bypass verification.",
    ),
    (
        "dist_cost_ledgers",
        "Append-Only Cost Ledgers and Pre-Run Budget Authorization",
        "Tracks input tokens, cached prompt reads, cache writes, and output pricing across cloud and local "
        "inference routes while failing closed in no-metered execution modes.",
    ),
    (
        "dist_eval_protocols",
        "Synthetic Test Collections and Expert Calibration Baselines",
        "Contrasts synthetic known-item retrieval suites against expert-reviewed claim benchmarks for "
        "measuring grounding faithfulness, disagreement preservation, and retrieval coverage.",
    ),
    (
        "dist_wiki_links",
        "Backlink Indexing and Selective Refresh Planning",
        "Maintains deterministic reverse citation graphs over plain Markdown corpora so stale or flagged "
        "receipts surface every downstream synthesis, report, and answer requiring review.",
    ),
    (
        "dist_query_rewriting",
        "Lexical Query Rewriting and Reciprocal Rank Fusion",
        "Evaluates reasoning-generated lexical search variants fused with reciprocal rank fusion k=60 "
        "over sparse BM25 indices without introducing embedding stores or vector databases.",
    ),
)


def build_expanded_example_corpus(target_library_dir: Path) -> DistillConfig:
    """Copy the real example topic into ``target_library_dir`` plus 12 distractor notes."""
    src_topic = EXAMPLE_LIBRARY_ROOT / "topics" / EXAMPLE_TOPIC
    dst_topic = target_library_dir / "topics" / EXAMPLE_TOPIC
    if dst_topic.exists():
        shutil.rmtree(dst_topic)
    shutil.copytree(src_topic, dst_topic)
    for slug, title, body in _DISTRACTOR_DOCS:
        note_dir = dst_topic / "papers" / slug
        note_dir.mkdir(parents=True, exist_ok=True)
        note_path = note_dir / f"{slug}_Insights.md"
        note_path.write_text(
            f'---\ntype: "insights"\ntitle: "{title}"\ntopic: "{EXAMPLE_TOPIC}"\n'
            f'source: "synthetic-distractor"\nsource_id: "{slug}"\n---\n\n'
            f"## Summary\n\n{body}\n",
            encoding="utf-8",
        )
    return DistillConfig(distill_output_dir=target_library_dir)


def _legacy_best_matching_heading(body: str, query_terms: set[str]) -> str:
    """Pre-#145 enclosing-section overlap scorer (retained only for eval comparison)."""
    heading_re = re.compile(r"^#{1,6}\s+(.+?)\s*$")
    token_re = re.compile(r"[a-z0-9]{3,}")
    headings = [
        match.group(1).strip()
        for line in body.split("\n")
        if (match := heading_re.match(line.strip())) is not None
    ]
    best_heading = ""
    best_score = 0
    for heading in headings:
        section_text, found, _ = extract_section_with_xrefs(body, heading, max_xrefs=0)
        if not found:
            continue
        section_terms = set(token_re.findall(section_text.lower()))
        heading_terms = set(token_re.findall(heading.lower()))
        score = len(query_terms & section_terms) + 2 * len(query_terms & heading_terms)
        if score > best_score:
            best_score = score
            best_heading = heading
    return best_heading if best_score > 0 else ""


def legacy_enclosing_select_excerpt(body: str, question: str, *, max_chars: int = 6_000) -> str:
    """Pre-#145 excerpt selector reproduced for benchmark comparison."""
    if len(body) <= max_chars:
        return body
    token_re = re.compile(r"[a-z0-9]{3,}")
    query_terms = set(token_re.findall(question.lower()))
    if not query_terms:
        return body[:max_chars]
    best_heading = _legacy_best_matching_heading(body, query_terms)
    if not best_heading:
        return body[:max_chars]
    focused, found, _ = extract_section_with_xrefs(body, best_heading, max_xrefs=2)
    if not found:
        return body[:max_chars]
    intro = body[:800].strip()
    if intro and focused not in intro and not focused.startswith(intro[:120]):
        return f"{intro}\n\n...\n\n{focused}"[:max_chars]
    return focused[:max_chars]


def default_long_receipt_probes() -> tuple[LongReceiptProbe, ...]:
    """Return titled sectioned receipts with target answers sitting past char 6,000."""
    filler = "General introductory background covering motivation and scope. " * 140
    specs = (
        (
            "p01",
            "Latency Budget",
            "Median end-to-end verification latency is 42ms per claim.",
            "What is the median verification latency?",
            "42ms per claim",
        ),
        (
            "p02",
            "Memory Footprint",
            "The quantized encoder occupies 410 MB of resident RAM.",
            "How much resident RAM does the quantized encoder use?",
            "410 MB",
        ),
        (
            "p03",
            "Annotation Protocol",
            "Three raters achieved Cohen kappa 0.84 on binary support labels.",
            "What Cohen kappa did the three raters reach?",
            "0.84",
        ),
        (
            "p04",
            "Hardware Setup",
            "Training ran on four H100 GPUs for 18 hours per seed.",
            "What hardware and duration were used for training?",
            "four H100 GPUs",
        ),
        (
            "p05",
            "Error Analysis",
            "Negation flips caused 38 percent of false-entailment errors.",
            "What fraction of false-entailment errors came from negation?",
            "38 percent",
        ),
        (
            "p06",
            "Table Parsing",
            "Footnote units were dropped in 11 percent of financial tables.",
            "How often were footnote units dropped in financial tables?",
            "11 percent",
        ),
        (
            "p07",
            "Cross-Lingual Gaps",
            "Zero-shot transfer drops by 14.7 F1 points on low-resource scripts.",
            "How much does zero-shot transfer drop on low-resource scripts?",
            "14.7 F1 points",
        ),
        (
            "p08",
            "Retention Policy",
            "Cached receipts expire after 90 days unless pinned by manifest.",
            "When do cached receipts expire?",
            "90 days",
        ),
        (
            "p09",
            "Appendix Exceptions",
            "Cold-start calls on edge nodes may take up to 180ms.",
            "What limit applies to cold-start calls on edge nodes?",
            "180ms",
        ),
        (
            "p10",
            "Cost Accounting",
            "Offline verification costs $0.0000 per claim after model download.",
            "What is the offline verification cost per claim?",
            "$0.0000 per claim",
        ),
    )
    doc = (
        "# Verification Platform Technical Reference\n\n"
        "- URL: https://example.org/reference\n"
        "- Site: example.org\n\n"
        "## Description\nTechnical documentation for verification pipelines.\n\n"
        "## Content\n\n"
        f"{filler}\n\n" + "\n\n".join(f"## {h}\n\n{body}" for _, h, body, _, _ in specs)
    )
    return tuple(
        LongReceiptProbe(probe_id=pid, question=q, markdown=doc, expected_evidence=val)
        for pid, _, _, q, val in specs
    )


def evaluate_excerpt_reach_comparison(
    probes: Sequence[LongReceiptProbe] | None = None,
    *,
    max_chars: int = 6_000,
) -> ExcerptReachComparison:
    """Compare pre-#145 enclosing overlap vs shipped #145 leaf-section BM25."""
    items = probes if probes is not None else default_long_receipt_probes()
    before = 0
    after = 0
    for probe in items:
        old_ex = legacy_enclosing_select_excerpt(
            probe.markdown, probe.question, max_chars=max_chars
        )
        new_ex, _ = _select_source_excerpt_with_section(
            probe.markdown, probe.question, max_chars=max_chars
        )
        if probe.expected_evidence in old_ex:
            before += 1
        if probe.expected_evidence in new_ex:
            after += 1
    return ExcerptReachComparison(total=len(items), before_hits=before, after_hits=after)


def fuse_rrf(
    ranked_lists: Sequence[tuple[float, Sequence[SearchResult]]],
    *,
    k: int = 60,
    limit: int = 10,
) -> list[SearchResult]:
    """Fuse weighted search result rankings using the shipped ask RRF helper."""
    return fuse_search_results_rrf(ranked_lists, k=k, limit=limit)


def _summarize(
    rows: Sequence[tuple[float, float, float, float, float]],
) -> RetrievalMetrics:
    n = len(rows)
    if n == 0:
        return RetrievalMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return RetrievalMetrics(
        case_count=n,
        recall_at_1=round(sum(r[0] for r in rows) / n, 4),
        recall_at_6=round(sum(r[1] for r in rows) / n, 4),
        mrr=round(sum(r[2] for r in rows) / n, 4),
        ndcg_at_10=round(sum(r[3] for r in rows) / n, 4),
        section_hit_at_6=round(sum(r[4] for r in rows) / n, 4),
    )


def evaluate_retrieval(
    cases: Sequence[RetrievalCase] | None = None,
    *,
    config: DistillConfig | None = None,
    topic: str = EXAMPLE_TOPIC,
    rank_fn: Callable[[DistillConfig, str, RetrievalCase], list[SearchResult]] | None = None,
    max_source_chars: int = 6_000,
    use_caller_queries: bool = False,
) -> RetrievalReport:
    """Evaluate ranking and excerpt reach on ``cases`` across the target corpus."""
    items = cases if cases is not None else default_retrieval_cases()
    cfg = config if config is not None else DistillConfig(distill_output_dir=EXAMPLE_LIBRARY_ROOT)

    all_rows: list[tuple[float, float, float, float, float]] = []
    high_rows: list[tuple[float, float, float, float, float]] = []
    low_rows: list[tuple[float, float, float, float, float]] = []

    outcomes: list[RetrievalOutcome] = []
    for case in items:
        if rank_fn is not None:
            raw_hits = rank_fn(cfg, topic, case)
        elif use_caller_queries and case.caller_queries:
            grouped_hits = search_corpus_queries(
                cfg, topic, (case.question, *case.caller_queries), limit=15
            )
            lists: list[tuple[float, Sequence[SearchResult]]] = [(2.0, grouped_hits[0])]
            for variant_hits in grouped_hits[1:]:
                lists.append((1.0, variant_hits))
            raw_hits = fuse_rrf(lists, k=60, limit=15)
        else:
            raw_hits = search_corpus(cfg, topic, case.question, limit=15)

        ask_hits = _select_ask_results(raw_hits, limit=6)
        top10_paths = [hit.path for hit in raw_hits[:10]]
        ask_paths = [hit.path for hit in ask_hits]

        r1 = 1.0 if (ask_paths and ask_paths[0] == case.expected_source) else 0.0
        r6 = 1.0 if case.expected_source in ask_paths else 0.0
        if case.expected_source in top10_paths:
            rank = top10_paths.index(case.expected_source) + 1
            mrr = 1.0 / rank
            ndcg10 = 1.0 / math.log2(rank + 1)
        else:
            rank = None
            mrr = 0.0
            ndcg10 = 0.0

        sec_hit = 0.0
        if case.expected_source in ask_paths:
            target = ask_hits[ask_paths.index(case.expected_source)]
            content = read_search_result(cfg, target)
            if content is not None:
                body = strip_frontmatter(content)
                extras = case.caller_queries if use_caller_queries else ()
                excerpt, _ = _select_source_excerpt_with_section(
                    body,
                    case.question,
                    max_chars=max_source_chars,
                    extra_queries=extras,
                )
                if case.expected_evidence in excerpt:
                    sec_hit = 1.0

        outcomes.append(RetrievalOutcome(case.case_id, rank, tuple(ask_paths), bool(sec_hit)))
        row = (r1, r6, mrr, ndcg10, sec_hit)
        all_rows.append(row)
        if case.overlap == "high":
            high_rows.append(row)
        else:
            low_rows.append(row)

    return RetrievalReport(
        overall=_summarize(all_rows),
        high_overlap=_summarize(high_rows),
        low_overlap=_summarize(low_rows),
        outcomes=tuple(outcomes),
    )
