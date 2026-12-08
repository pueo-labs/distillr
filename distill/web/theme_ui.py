# pyright: strict
"""Shared appearance controls and metadata for live and exported dashboards."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from distill.web.theme import Theme, ThemeCollection, load_themes


def theme_metadata(collection: ThemeCollection | None = None) -> str:
    return escape(json.dumps((collection or load_themes()).to_row()))


def _theme_card(theme: Theme) -> str:
    swatches = (
        '<span class="theme-swatches" aria-hidden="true">'
        '<span class="swatch-dot swatch-bg"></span>'
        '<span class="swatch-dot swatch-surface"></span>'
        '<span class="swatch-dot swatch-accent"></span>'
        '<span class="swatch-dot swatch-focus"></span>'
        "</span>"
    )
    return (
        f'<button type="button" class="theme-card" data-theme="{theme.slug}" '
        f'data-theme-choice="{theme.slug}" data-theme-variant="{theme.variant}">'
        f'<span class="theme-card-head"><span class="theme-card-name">{escape(theme.name)}</span>'
        f"{swatches}</span>"
        "<small>Research text &amp; verified receipts</small>"
        '<span class="theme-chips">'
        '<i class="chip-success">OK</i>'
        '<i class="chip-warning">Attention</i>'
        '<i class="chip-error">Error</i>'
        '<i class="chip-info">Info</i>'
        "</span></button>"
    )


def _theme_cards_grouped(collection: ThemeCollection) -> str:
    sections: list[str] = []
    for variant, heading in (("dark", "Dark palettes"), ("light", "Light palettes")):
        items = [theme for theme in collection.themes if theme.variant == variant]
        if not items:
            continue
        cards = "".join(_theme_card(theme) for theme in items)
        sections.append(
            f'<div class="theme-group" data-theme-group="{variant}">'
            f'<h3 class="theme-group-title">{heading}</h3>'
            f'<div class="theme-cards" aria-label="{heading}">{cards}</div>'
            "</div>"
        )
    return "".join(sections)


def appearance_controls(collection: ThemeCollection | None = None, *, token: str = "") -> str:
    collection = collection or load_themes()
    selects: list[str] = []
    for variant in ("dark", "light"):
        options = "".join(
            f'<option value="{theme.slug}">{escape(theme.name)}</option>'
            for theme in collection.themes
            if theme.variant == variant
        )
        selects.append(
            f'<label class="field-label"><span>{variant.title()} palette</span>'
            f'<select data-theme-slot="{variant}">{options}</select></label>'
        )
    import_control = (
        '<div class="appearance-actions">'
        '<button type="button" class="btn btn-secondary" data-theme-refresh>Refresh themes</button>'
        '<label class="btn btn-secondary file-trigger">'
        "<span>Import TOML theme</span>"
        f'<input type="file" accept=".toml" class="sr-only" data-theme-file data-theme-token="{escape(token)}">'
        "</label>"
        "</div>"
        if token
        else ""
    )
    return (
        '<div class="appearance">'
        '<button type="button" class="appearance-trigger" data-appearance-open '
        'aria-haspopup="dialog" aria-controls="appearance-dialog">'
        '<span class="appearance-dot" aria-hidden="true"></span>'
        '<span class="appearance-trigger-text">'
        '<span class="appearance-trigger-label">Appearance</span>'
        '<span class="appearance-trigger-value" data-active-theme-label>House Dark</span>'
        "</span>"
        '<span class="appearance-trigger-chevron" aria-hidden="true">&#9662;</span>'
        "</button>"
        '<dialog class="modal-dialog appearance-dialog" id="appearance-dialog" '
        'aria-labelledby="appearance-dialog-title">'
        '<div class="modal-header">'
        '<div><h2 id="appearance-dialog-title">Appearance</h2>'
        '<p class="modal-subtitle">Validated WCAG contrast palettes shared with exported dashboards.</p></div>'
        '<button type="button" class="icon-btn" data-dialog-close aria-label="Close appearance settings">&times;</button>'
        "</div>"
        '<div class="modal-body">'
        '<div class="mode-bar" role="group" aria-label="Appearance mode">'
        '<button type="button" class="mode-pill" data-mode-choice="dark">Dark</button>'
        '<button type="button" class="mode-pill" data-mode-choice="light">Light</button>'
        '<button type="button" class="mode-pill" data-mode-choice="system">System</button>'
        "</div>"
        '<div class="appearance-slots">'
        '<label class="field-label sr-only"><span>Appearance mode</span>'
        '<select data-appearance><option value="dark">Dark</option>'
        '<option value="light">Light</option><option value="system">System</option></select></label>'
        + "".join(selects)
        + "</div>"
        + '<div class="theme-groups" data-theme-groups>'
        + _theme_cards_grouped(collection)
        + "</div>"
        + import_control
        + '<p class="theme-notice" data-theme-notice role="status" aria-live="polite"></p>'
        "</div>"
        "</dialog>"
        "</div>"
    )


def standalone_scripts() -> str:
    static = Path(__file__).parent / "static"
    return (static / "theme-init.js").read_text(encoding="utf-8")
