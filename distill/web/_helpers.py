# pyright: strict
"""Shared confined filesystem, verification, and URL helpers for web routes."""

from __future__ import annotations

import contextlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import cast
from urllib.parse import quote

from fastapi import HTTPException

from distill.config import DistillConfig
from distill.library.confined import read_confined_text
from distill.library.paths import find_artifact, strip_frontmatter
from distill.library.verify_sidecar import ParsedVerifySidecar, parse_verify_sidecar
from distill.parsing import LENIENT_LOCAL_JSON_ERRORS, strict_json_loads

MAX_WEB_METADATA_BYTES = 512 * 1024
MAX_WEB_ARTIFACT_BYTES = 4 * 1024 * 1024
_WORDS_PER_MINUTE = 220


def confine_subdir(base: Path, slug: str) -> Path:
    """Resolve one child slug strictly inside ``base`` or raise HTTP 404."""
    if not slug or "\x00" in slug or "/" in slug or "\\" in slug or slug in {".", ".."}:
        raise HTTPException(status_code=404)
    resolved_base = base.resolve()
    target = (resolved_base / slug).resolve()
    if target == resolved_base or resolved_base not in target.parents:
        raise HTTPException(status_code=404)
    return target


def read_web_text(path: Path, library_dir: Path) -> str:
    """Read a bounded Markdown or text artifact confined under ``library_dir``."""
    return (
        read_confined_text(
            path,
            library_dir,
            max_bytes=MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )


def read_web_json(path: Path, library_dir: Path) -> dict[str, object]:
    """Read a bounded JSON object confined under ``library_dir``, failing soft."""
    text = read_confined_text(
        path,
        library_dir,
        max_bytes=MAX_WEB_METADATA_BYTES,
    )
    if text is None:
        return {}
    with contextlib.suppress(*LENIENT_LOCAL_JSON_ERRORS):
        raw = strict_json_loads(text)
        if isinstance(raw, dict):
            return cast(dict[str, object], raw)
    return {}


def _verify_summary_row(sidecar: ParsedVerifySidecar) -> dict[str, object]:
    flag_count = len(sidecar.flags)
    if flag_count > 0 or sidecar.entailment_status == "flagged":
        status = "flagged"
    elif sidecar.has_usable_coverage:
        status = "verified"
    else:
        status = "unchecked"
    return {
        "status": status,
        "checked": sidecar.checked,
        "flag_count": flag_count,
        "entailment": sidecar.entailment_status,
        "flags": [
            {"token": flag.token, "kind": flag.kind, "context": flag.context}
            for flag in sidecar.flags[:10]
        ],
    }


def load_verify_summary(directory: Path, library_dir: Path) -> dict[str, object] | None:
    """Load and summarize a confined verification sidecar when present and valid."""
    sidecar_path = find_artifact(directory, "verify", extension="json")
    raw = read_web_json(sidecar_path, library_dir)
    if not raw:
        return None
    parsed = parse_verify_sidecar(raw)
    if parsed is None:
        return None
    return _verify_summary_row(parsed)


def estimate_reading_stats(content: str) -> dict[str, int]:
    """Return word count and estimated reading minutes for Markdown content."""
    body = strip_frontmatter(content).strip()
    if not body:
        return {"words": 0, "minutes": 0}
    words = len(body.split())
    minutes = max(1, math.ceil(words / _WORDS_PER_MINUTE))
    return {"words": words, "minutes": minutes}


def format_authors(raw: object, *, limit: int = 4) -> str:
    """Format a JSON author list or string cleanly for UI display."""
    if isinstance(raw, list):
        items = cast(list[object], raw)
        names = [str(item).strip() for item in items if str(item).strip()]
        if len(names) > limit:
            return ", ".join(names[:limit]) + f" +{len(names) - limit} more"
        return ", ".join(names)
    if isinstance(raw, str):
        return raw.strip()
    return ""


def safe_http_url(value: object) -> str:
    """Return ``value`` only when it is an http(s) URL string."""
    if isinstance(value, str) and value.startswith(("http://", "https://")):
        return value
    return ""


def _q(segment: str) -> str:
    return quote(segment, safe="")


def _topic_anchor(filename: str) -> tuple[str, str]:
    lowered = filename.casefold()
    if "brief" in lowered:
        return "#view=brief", "Topic Brief"
    if "report" in lowered:
        return "#view=report", "Topic Report"
    return "#view=synthesis", "Topic Synthesis"


def resolve_search_result_target(rel_path: str) -> dict[str, str]:
    """Map a corpus-relative path to a direct web desk URL and display labels."""
    parts = Path(rel_path).parts
    if len(parts) < 3 or parts[0] != "topics":
        return {"url": "/topics", "topic": "", "label": rel_path, "section": "Corpus"}

    topic = parts[1]
    t_url = _q(topic)

    if len(parts) >= 6 and parts[2] == "channels" and parts[4] == "videos":
        channel, slug = parts[3], parts[5]
        return {
            "url": f"/topics/{t_url}/channels/{_q(channel)}/videos/{_q(slug)}",
            "topic": topic,
            "label": slug.replace("-", " ").replace("_", " "),
            "section": f"{channel} / Video",
        }

    if len(parts) >= 5 and parts[2] == "channels":
        channel = parts[3]
        return {
            "url": f"/topics/{t_url}/channels/{_q(channel)}#view=synthesis",
            "topic": topic,
            "label": f"{channel} synthesis",
            "section": f"{channel} / Channel",
        }

    if len(parts) >= 5 and parts[2] == "papers":
        slug = parts[3]
        return {
            "url": f"/topics/{t_url}/papers/{_q(slug)}",
            "topic": topic,
            "label": slug.replace("-", " ").replace("_", " "),
            "section": "Paper",
        }

    if len(parts) >= 6 and parts[2] == "sites" and parts[4] == "pages":
        site, page = parts[3], parts[5]
        return {
            "url": f"/topics/{t_url}/sites/{_q(site)}/pages/{_q(page)}",
            "topic": topic,
            "label": page.replace("-", " ").replace("_", " "),
            "section": f"{site} / Page",
        }

    if len(parts) >= 4 and parts[2] == "sites":
        site = parts[3]
        return {
            "url": f"/topics/{t_url}/sites/{_q(site)}",
            "topic": topic,
            "label": site,
            "section": "Site",
        }

    if len(parts) >= 4 and parts[2] == "answers":
        filename = Path(parts[-1]).stem
        slug = (
            filename[:-7]
            if filename.endswith("_Answer")
            else (parts[3] if len(parts) >= 5 else filename)
        )
        if slug.endswith("_Insights"):
            slug = slug[:-9]
        return {
            "url": f"/topics/{t_url}/answers/{_q(slug)}",
            "topic": topic,
            "label": slug.replace("-", " ").replace("_", " "),
            "section": "Answer",
        }

    anchor, section = _topic_anchor(parts[-1])
    return {
        "url": f"/topics/{t_url}{anchor}",
        "topic": topic,
        "label": f"{topic} ({section.lower()})",
        "section": section,
    }


def _relative_display_path(path: Path, library_dir: Path) -> str:
    try:
        return path.relative_to(library_dir).as_posix()
    except ValueError:
        return path.name


def relative_artifact_path(path: Path, library_dir: Path) -> str:
    """Return a clean library-relative POSIX path when ``path`` exists, else empty."""
    if not path.is_file():
        return ""
    return _relative_display_path(path, library_dir)


def _doc_candidate(
    config: DistillConfig,
    path: Path,
    *,
    topic: str,
    kind: str,
    title: str,
    url: str,
) -> tuple[float, dict[str, str]] | None:
    if not path.is_file():
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return (
        mtime,
        {
            "title": title,
            "topic": topic,
            "kind": kind,
            "url": url,
            "updated": datetime.fromtimestamp(mtime).strftime("%b %d"),
            "rel_path": _relative_display_path(path, config.library_dir),
        },
    )


def _topic_doc_candidates(config: DistillConfig, topic: str) -> list[tuple[float, dict[str, str]]]:
    entries: list[tuple[float, dict[str, str]]] = []
    t_url = _q(topic)
    topic_dir = config.topic_dir(topic)
    for art_type, label, anchor in (
        ("topic_synthesis", "Synthesis", "#view=synthesis"),
        ("report", "Report", "#view=report"),
        ("brief", "Brief", "#view=brief"),
    ):
        found = find_artifact(topic_dir, art_type, identity=topic)
        item = _doc_candidate(
            config,
            found,
            topic=topic,
            kind=label,
            title=f"{topic} {label.lower()}",
            url=f"/topics/{t_url}{anchor}",
        )
        if item is not None:
            entries.append(item)

    papers_dir = config.papers_dir(topic)
    if papers_dir.is_dir():
        for paper_dir in papers_dir.iterdir():
            if not paper_dir.is_dir():
                continue
            target_file = find_artifact(paper_dir, "insights")
            if not target_file.is_file():
                target_file = find_artifact(paper_dir, "paper")
            meta = read_web_json(paper_dir / "metadata.json", config.library_dir)
            title = str(meta.get("title") or paper_dir.name.replace("-", " "))
            item = _doc_candidate(
                config,
                target_file,
                topic=topic,
                kind="Paper",
                title=title,
                url=f"/topics/{t_url}/papers/{_q(paper_dir.name)}",
            )
            if item is not None:
                entries.append(item)
    return entries


def collect_recent_documents(
    config: DistillConfig, topics: list[str], *, limit: int = 6
) -> list[dict[str, str]]:
    """Return the most recently updated readable documents across topics."""
    candidates: list[tuple[float, dict[str, str]]] = []
    for topic in topics[:12]:
        candidates.extend(_topic_doc_candidates(config, topic))
    candidates.sort(key=lambda pair: (-pair[0], pair[1]["title"].casefold()))
    return [row for _, row in candidates[:limit]]


def _neighbor_entry(directory: Path, url_prefix: str, library_dir: Path) -> dict[str, str]:
    meta = read_web_json(directory / "metadata.json", library_dir)
    title = str(meta.get("title") or directory.name.replace("-", " ").replace("_", " "))
    return {
        "slug": directory.name,
        "title": title,
        "url": f"{url_prefix}/{_q(directory.name)}",
    }


def sibling_source_nav(
    parent_dir: Path,
    current_slug: str,
    url_prefix: str,
    library_dir: Path,
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """Return previous and next sibling source entries for sequential triage."""
    if not parent_dir.is_dir():
        return None, None
    siblings = sorted(
        (child for child in parent_dir.iterdir() if child.is_dir()),
        key=lambda item: item.name.casefold(),
    )
    names = [item.name for item in siblings]
    if current_slug not in names:
        return None, None
    idx = names.index(current_slug)
    prev_item = _neighbor_entry(siblings[idx - 1], url_prefix, library_dir) if idx > 0 else None
    next_item = (
        _neighbor_entry(siblings[idx + 1], url_prefix, library_dir)
        if idx + 1 < len(siblings)
        else None
    )
    return prev_item, next_item


def split_highlighted_preview(preview: str, query: str) -> list[tuple[str, bool]]:
    """Split ``preview`` into ``(text, is_match)`` spans for autoescaped rendering."""
    if not preview:
        return []
    raw_tokens = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not raw_tokens:
        return [(preview, False)]
    seen: list[str] = []
    for tok in raw_tokens[:12]:
        lowered = tok.casefold()
        if lowered not in seen:
            seen.append(lowered)
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(tok) for tok in sorted(seen, key=len, reverse=True)) + r")\b",
        re.IGNORECASE,
    )
    parts: list[tuple[str, bool]] = []
    last = 0
    for match in pattern.finditer(preview):
        if match.start() > last:
            parts.append((preview[last : match.start()], False))
        parts.append((match.group(0), True))
        last = match.end()
    if last < len(preview):
        parts.append((preview[last:], False))
    return parts or [(preview, False)]


_GENERIC_BACKLINK_STEMS = frozenset({"insights", "content", "paper", "transcript"})


def resolve_artifact_backlinks(
    library_dir: Path,
    target: str,
    *,
    aliases: tuple[str, ...] = (),
    limit: int = 25,
) -> list[dict[str, object]]:
    """Return resolved inbound wiki-link citations for an artifact stem or path."""
    from distill.library.links import collect_backlink_index

    candidates: list[str] = []
    for raw in (target, *aliases):
        cleaned = raw.strip().replace("\\", "/")
        if not cleaned:
            continue
        stem = Path(cleaned[:-3] if cleaned.lower().endswith(".md") else cleaned).name
        if stem and stem.casefold() not in _GENERIC_BACKLINK_STEMS and stem not in candidates:
            candidates.append(stem)
    if not candidates:
        return []

    index = collect_backlink_index(library_dir)
    rows: list[dict[str, object]] = []
    seen: set[tuple[str, int]] = set()
    for stem in candidates:
        for ref in index.get(stem, ()):
            key = (ref.source_path, ref.line_number)
            if key in seen:
                continue
            seen.add(key)
            resolved = resolve_search_result_target(ref.source_path)
            rows.append(
                {
                    "source_path": ref.source_path,
                    "url": resolved["url"],
                    "label": resolved["label"],
                    "line_number": ref.line_number,
                    "link_text": ref.link_text,
                    "excerpt": ref.excerpt,
                }
            )
            if len(rows) >= limit:
                return rows
    return rows


_CAPTURE_LABELS: dict[str, tuple[str, str]] = {
    "full_html": ("arXiv HTML", "badge-green"),
    "arxiv_html": ("arXiv HTML", "badge-green"),
    "full_pdf": ("PDF", "badge-gray"),
    "abstract_only": ("abstract only", "badge-amber"),
}


def _read_paper_capture_sidecar(paper_dir: Path, library_dir: Path) -> tuple[str, str, str]:
    if not paper_dir.is_dir():
        return "", "", ""
    for sidecar_path in sorted(paper_dir.glob("paper-input-evidence.*.json")):
        raw = read_web_json(sidecar_path, library_dir)
        if not raw:
            continue
        sc = raw.get("source_capture")
        conv = raw.get("html_converter")
        fb = raw.get("html_fallback_reason")
        return (
            sc.strip() if isinstance(sc, str) else "",
            conv.strip() if isinstance(conv, str) else "",
            fb.strip() if isinstance(fb, str) else "",
        )
    return "", "", ""


def load_paper_capture_info(
    paper_dir: Path,
    library_dir: Path,
    paper_text: str = "",
) -> dict[str, str]:
    """Read bounded paper capture provenance from sidecar JSON or receipt bullets."""
    source_capture, html_converter, html_fallback_reason = _read_paper_capture_sidecar(
        paper_dir, library_dir
    )
    if paper_text:
        for line in paper_text.splitlines()[:45]:
            if not source_capture and line.startswith("- Capture Source:"):
                raw_sc = line.partition(":")[2].strip()
                if raw_sc:
                    source_capture = "full_html" if raw_sc == "arxiv_html" else raw_sc
            elif not html_converter and line.startswith("- HTML Converter:"):
                raw_conv = line.partition(":")[2].strip()
                if raw_conv:
                    html_converter = raw_conv

    label, badge_class = _CAPTURE_LABELS.get(
        source_capture,
        (source_capture.replace("_", " "), "badge-gray") if source_capture else ("", ""),
    )
    return {
        "source_capture": source_capture,
        "label": label,
        "badge_class": badge_class,
        "html_converter": html_converter,
        "html_fallback_reason": html_fallback_reason,
    }


def parse_frontmatter_json_list(raw: str) -> list[str]:
    """Safely parse a JSON-quoted YAML list from artifact frontmatter."""
    if not raw.strip().startswith("["):
        return []
    with contextlib.suppress(ValueError, TypeError):
        parsed: object = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in cast("list[object]", parsed) if isinstance(item, str)]
    return []


def parse_frontmatter_json_dict(raw: str) -> dict[str, str]:
    """Safely parse a JSON-quoted YAML object from artifact frontmatter."""
    if not raw.strip().startswith("{"):
        return {}
    with contextlib.suppress(ValueError, TypeError):
        parsed: object = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                str(k): str(v)
                for k, v in cast("dict[object, object]", parsed).items()
                if isinstance(k, str) and isinstance(v, (str, int, float, bool))
            }
    return {}
