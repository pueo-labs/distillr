# pyright: strict
"""Answer routes - saved corpus-grounded answer detail reader."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from distill.config import DistillConfig
from distill.library.paths import extract_frontmatter
from distill.library.verify_sidecar import parse_verify_sidecar
from distill.web._helpers import (
    _verify_summary_row,  # pyright: ignore[reportPrivateUsage] -- shared Web Desk summary formatter
    confine_subdir,
    estimate_reading_stats,
    parse_frontmatter_json_dict,
    parse_frontmatter_json_list,
    read_web_json,
    read_web_text,
    relative_artifact_path,
    resolve_artifact_backlinks,
    resolve_search_result_target,
)

router = APIRouter()


def collect_topic_answers(config: DistillConfig, topic: str) -> list[dict[str, object]]:
    """Collect saved ``*_Answer.md`` artifacts inside one topic."""
    answers_dir = config.topic_dir(topic) / "answers"
    if not answers_dir.is_dir():
        return []
    rows: list[dict[str, object]] = []
    for path in sorted(answers_dir.glob("*_Answer.md"), key=lambda p: p.name.casefold()):
        if not path.is_file():
            continue
        text = read_web_text(path, config.library_dir)
        if not text:
            continue
        fm = extract_frontmatter(text)
        slug = path.stem[:-7]
        verify_raw = read_web_json(answers_dir / f"{slug}_Verify.json", config.library_dir)
        parsed_verify = parse_verify_sidecar(verify_raw) if verify_raw else None
        verify = _verify_summary_row(parsed_verify) if parsed_verify is not None else None
        queries = parse_frontmatter_json_list(fm.get("retrieval_queries", ""))
        cited = parse_frontmatter_json_list(fm.get("cited_sources", ""))
        rows.append(
            {
                "slug": slug,
                "question": fm.get("question") or fm.get("title") or slug.replace("_", " "),
                "model": fm.get("model", ""),
                "generated_at": fm.get("generated_at", ""),
                "query_count": len(queries),
                "source_count": len(cited),
                "verify": verify,
            }
        )
    return rows


def _answer_source_rows(
    cited_sources: list[str],
    origins: dict[str, str],
    paths: dict[str, str],
    sections: dict[str, str],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for stem in cited_sources:
        rel_path = paths.get(stem, "")
        url = resolve_search_result_target(rel_path)["url"] if rel_path else ""
        rows.append(
            {
                "stem": stem,
                "origin": origins.get(stem, "unknown"),
                "section": sections.get(stem, ""),
                "path": rel_path,
                "url": url,
            }
        )
    return rows


@router.get("/topics/{topic}/answers/{slug}")
async def answer_detail(request: Request, topic: str, slug: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    answers_dir = topic_dir / "answers"
    if not answers_dir.is_dir():
        raise HTTPException(status_code=404)
    answer_path = confine_subdir(answers_dir, f"{slug}_Answer.md")
    if not answer_path.is_file():
        raise HTTPException(status_code=404)

    answer_text = read_web_text(answer_path, config.library_dir)
    if not answer_text:
        raise HTTPException(status_code=404)
    fm = extract_frontmatter(answer_text)
    question = fm.get("question") or fm.get("title") or slug.replace("_", " ")
    retrieval_queries = parse_frontmatter_json_list(fm.get("retrieval_queries", ""))
    cited_sources = parse_frontmatter_json_list(fm.get("cited_sources", ""))
    citation_origins = parse_frontmatter_json_dict(fm.get("citation_origins", ""))
    citation_paths = parse_frontmatter_json_dict(fm.get("citation_paths", ""))
    citation_sections = parse_frontmatter_json_dict(fm.get("citation_sections", ""))
    source_rows = _answer_source_rows(
        cited_sources, citation_origins, citation_paths, citation_sections
    )

    verify_raw = read_web_json(answers_dir / f"{slug}_Verify.json", config.library_dir)
    parsed_verify = parse_verify_sidecar(verify_raw) if verify_raw else None
    verify = _verify_summary_row(parsed_verify) if parsed_verify is not None else None
    reading = estimate_reading_stats(answer_text)
    artifact_rel_path = relative_artifact_path(answer_path, config.library_dir)
    backlinks = resolve_artifact_backlinks(
        config.library_dir,
        artifact_rel_path,
        aliases=(slug, f"{slug}_Answer", Path(answer_path).stem),
    )

    return templates.TemplateResponse(
        request,
        "answer_detail.html",
        {
            "request": request,
            "topic": topic,
            "slug": slug,
            "question": question,
            "model": fm.get("model", ""),
            "prompt_id": fm.get("prompt_id", ""),
            "generated_at": fm.get("generated_at", ""),
            "retrieval_queries": retrieval_queries,
            "source_rows": source_rows,
            "answer_text": answer_text,
            "verify": verify,
            "reading": reading,
            "artifact_rel_path": artifact_rel_path,
            "backlinks": backlinks,
        },
    )
