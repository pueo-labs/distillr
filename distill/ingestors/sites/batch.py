"""Strictly validated parsing of site batch manifests.

A batch manifest is operator-supplied but still external input, so every
collection, mapping, and text field is bounded and type-checked before a
``SiteSeed`` is constructed from it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TypeGuard

from distill.ingestors.sites._site_urls import (
    crawl_max_depth as _crawl_max_depth,
)
from distill.ingestors.sites._site_urls import (
    crawl_max_pages as _crawl_max_pages,
)
from distill.ingestors.sites._site_urls import (
    crawl_prefix_from_mapping as _crawl_prefix_from_mapping,
)
from distill.ingestors.sites.records import SiteBatch, SiteSeed
from distill.parsing import as_whole_number, strict_json_loads

__all__ = ["load_site_batch", "parse_site_batch_json"]

_MAX_SITE_BATCH_MANIFEST_SEEDS = 500
_MAX_SITE_BATCH_MANIFEST_TEXT_CHARS = 4_096


def load_site_batch(path: Path, topic_override: str = "") -> SiteBatch:
    if path.suffix.lower() == ".json":
        return parse_site_batch_json(path.read_text(encoding="utf-8"), topic_override)
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    urls = [line for line in lines if line and not line.startswith("#")]
    topic = topic_override or "web"
    return SiteBatch(topic=topic, seeds=[SiteSeed(url=url, topic=topic) for url in urls])


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object_dict(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _as_str_dict(value: object) -> dict[str, object]:
    if not _is_object_dict(value):
        return {}
    return {key: item for key, item in value.items() if isinstance(key, str)}


def _str_field(mapping: Mapping[str, object], key: str, default: str = "") -> str:
    value = mapping.get(key, default)
    return value if isinstance(value, str) else default


def parse_site_batch_json(content: str, topic_override: str = "") -> SiteBatch:
    """Parse one bounded-shape JSON site manifest from already-read text."""

    try:
        data: object = strict_json_loads(content)
    except (RecursionError, ValueError) as exc:
        raise ValueError("Site seed manifest must contain valid JSON.") from exc
    _validate_site_batch_manifest(data)
    return _batch_from_json(data, topic_override)


def _validate_site_batch_manifest(data: object) -> None:
    if _is_object_list(data):
        _validate_manifest_items(data, context="urls")
        return
    if not _is_object_dict(data):
        raise ValueError("Site seed manifest must be a JSON object or array.")

    _validate_site_batch_object(data)


def _validate_site_batch_object(data: dict[object, object]) -> None:
    _validate_manifest_text(data.get("topic", "web"), field_name="topic")
    crawl = data.get("crawl", {})
    if not _is_object_dict(crawl):
        raise ValueError("Site seed manifest field 'crawl' must be an object.")
    _validate_manifest_mapping(crawl, context="crawl")

    raw_urls = data.get("urls", [])
    raw_collections = data.get("collections", [])
    if not _is_object_list(raw_urls):
        raise ValueError("Site seed manifest field 'urls' must be an array.")
    if not _is_object_list(raw_collections):
        raise ValueError("Site seed manifest field 'collections' must be an array.")
    if raw_urls and raw_collections:
        raise ValueError("Site seed manifest must use either 'urls' or 'collections', not both.")
    if len(raw_collections) > _MAX_SITE_BATCH_MANIFEST_SEEDS:
        raise ValueError("Site seed manifest has too many collections.")
    _validate_manifest_items(raw_urls, context="urls")
    _validate_manifest_collections(raw_collections, initial_seed_count=len(raw_urls))


def _validate_manifest_collections(
    raw_collections: list[object],
    *,
    initial_seed_count: int,
) -> None:
    total_seeds = initial_seed_count
    for index, raw_collection in enumerate(raw_collections):
        if not _is_object_dict(raw_collection):
            raise ValueError(f"Site seed collection {index + 1} must be an object.")
        _validate_manifest_mapping(raw_collection, context=f"collection {index + 1}")
        seeds = raw_collection.get("seeds", [])
        if not _is_object_list(seeds):
            raise ValueError(f"Site seed collection {index + 1} field 'seeds' must be an array.")
        total_seeds += len(seeds)
        if total_seeds > _MAX_SITE_BATCH_MANIFEST_SEEDS:
            raise ValueError("Site seed manifest has too many seeds.")
        for seed_index, seed in enumerate(seeds):
            if not isinstance(seed, str) or not seed:
                raise ValueError(
                    f"Site seed collection {index + 1} entry {seed_index + 1} must be a URL string."
                )
            _validate_manifest_text(seed, field_name="url")


def _validate_manifest_items(items: list[object], *, context: str) -> None:
    if len(items) > _MAX_SITE_BATCH_MANIFEST_SEEDS:
        raise ValueError("Site seed manifest has too many seeds.")
    for index, item in enumerate(items):
        if isinstance(item, str):
            if not item:
                raise ValueError(f"Site seed {context} entry {index + 1} must not be empty.")
            _validate_manifest_text(item, field_name="url")
            continue
        if not _is_object_dict(item):
            raise ValueError(f"Site seed {context} entry {index + 1} must be a URL or object.")
        _validate_manifest_mapping(item, context=f"{context} entry {index + 1}")
        url = item.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError(f"Site seed {context} entry {index + 1} requires a URL string.")
        _validate_manifest_text(url, field_name="url")


def _validate_manifest_mapping(data: dict[object, object], *, context: str) -> None:
    text_fields = {
        "topic",
        "site_name",
        "label",
        "name",
        "section_label",
        "source_hint",
        "freshness_hint",
        "crawl_prefix",
        "path_prefix",
        "mode",
        "crawl_mode",
    }
    boolean_fields = {"discover_crawl", "same_section_only"}
    integer_fields = {"max_depth", "max_pages", "max_pages_per_seed"}
    for field_name in text_fields:
        if field_name in data:
            _validate_manifest_text(data[field_name], field_name=field_name)
    for field_name in boolean_fields:
        if field_name in data and not isinstance(data[field_name], bool):
            raise ValueError(f"Site seed {context} field '{field_name}' must be a boolean.")
    if "crawl" in data and not isinstance(data["crawl"], bool):
        raise ValueError(f"Site seed {context} field 'crawl' must be a boolean.")
    for field_name in integer_fields:
        if field_name in data:
            parsed = as_whole_number(data[field_name])
            if parsed is None:
                raise ValueError(f"Site seed {context} field '{field_name}' must be an integer.")
            data[field_name] = parsed


def _validate_manifest_text(value: object, *, field_name: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"Site seed manifest field '{field_name}' must be a string.")
    if len(value) > _MAX_SITE_BATCH_MANIFEST_TEXT_CHARS:
        raise ValueError(f"Site seed manifest field '{field_name}' is too long.")


def _seed_from_mapping(
    mapping: Mapping[str, object],
    *,
    url: str,
    topic: str,
    global_crawl_prefix: str,
    global_max_depth: object,
    global_max_pages: object,
    default_same_section: bool,
) -> SiteSeed:
    return SiteSeed(
        url=url,
        topic=_str_field(mapping, "topic", topic),
        site_name=_str_field(mapping, "site_name"),
        label=_str_field(mapping, "label", _str_field(mapping, "name")),
        section_label=_str_field(mapping, "section_label"),
        source_hint=_str_field(mapping, "source_hint"),
        freshness_hint=_str_field(mapping, "freshness_hint"),
        crawl_prefix=_crawl_prefix_from_mapping(mapping, fallback=global_crawl_prefix),
        discover_crawl=bool(mapping.get("discover_crawl", False)),
        max_depth=_crawl_max_depth(mapping, default=global_max_depth),
        max_pages=_crawl_max_pages(mapping, default=global_max_pages),
        same_section_only=bool(mapping.get("same_section_only", default_same_section)),
    )


def _seeds_from_collections(
    collections: list[object],
    *,
    topic: str,
    crawl_config: Mapping[str, object],
    global_crawl_prefix: str,
    global_max_depth: object,
    global_max_pages: object,
) -> list[SiteSeed]:
    seeds: list[SiteSeed] = []
    default_same_section = bool(crawl_config.get("same_section_only", False))
    for raw_collection in collections:
        collection = _as_str_dict(raw_collection)
        raw_seeds = collection.get("seeds", [])
        if not _is_object_list(raw_seeds):
            continue
        for url in raw_seeds:
            if isinstance(url, str):
                seeds.append(
                    _seed_from_mapping(
                        collection,
                        url=url,
                        topic=topic,
                        global_crawl_prefix=global_crawl_prefix,
                        global_max_depth=global_max_depth,
                        global_max_pages=global_max_pages,
                        default_same_section=default_same_section,
                    )
                )
    return seeds


def _batch_from_json(data: object, topic_override: str) -> SiteBatch:
    root = _as_str_dict(data)
    topic = topic_override or _str_field(root, "topic", "web")
    crawl_config = _as_str_dict(root.get("crawl"))
    global_crawl_prefix = str(crawl_config.get("crawl_prefix", crawl_config.get("path_prefix", "")))
    global_max_depth: object = crawl_config.get("max_depth", 1)
    global_max_pages: object = crawl_config.get("max_pages_per_seed", 8)

    if _is_object_list(data):
        iterable = data
    else:
        raw_collections = root.get("collections", [])
        if _is_object_list(raw_collections) and raw_collections:
            return SiteBatch(
                topic=topic,
                seeds=_seeds_from_collections(
                    raw_collections,
                    topic=topic,
                    crawl_config=crawl_config,
                    global_crawl_prefix=global_crawl_prefix,
                    global_max_depth=global_max_depth,
                    global_max_pages=global_max_pages,
                ),
            )
        raw_urls = root.get("urls", [])
        iterable = raw_urls if _is_object_list(raw_urls) else []

    seeds: list[SiteSeed] = []
    for item in iterable:
        if isinstance(item, str):
            seeds.append(SiteSeed(url=item, topic=topic))
        elif _is_object_dict(item):
            entry = _as_str_dict(item)
            url = entry.get("url")
            if isinstance(url, str) and url:
                seeds.append(
                    _seed_from_mapping(
                        entry,
                        url=url,
                        topic=topic,
                        global_crawl_prefix=global_crawl_prefix,
                        global_max_depth=global_max_depth,
                        global_max_pages=global_max_pages,
                        default_same_section=False,
                    )
                )
    return SiteBatch(topic=topic, seeds=seeds)
