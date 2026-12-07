# pyright: strict
"""Typed XML-element boundary for python-docx low-level OOXML manipulation."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, cast

from docx.oxml import OxmlElement  # pyright: ignore[reportUnknownVariableType] -- python-docx lacks complete stubs for OxmlElement
from docx.section import Section
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.run import Run

__all__ = [
    "XmlElement",
    "cell_properties_xml",
    "header_row_properties_xml",
    "oxml_element",
    "paragraph_properties_xml",
    "paragraph_xml",
    "run_xml",
    "section_properties_xml",
    "table_properties_xml",
]


class XmlElement(Protocol):
    """Minimal OOXML element interface used across Distill's DOCX exporters."""

    text: str | None

    def set(self, key: str, value: str) -> None: ...

    def append(self, element: XmlElement) -> None: ...

    def extend(self, elements: Iterable[XmlElement]) -> None: ...


class _ParagraphWithXml(Protocol):
    _p: _ParagraphElement


class _ParagraphElement(XmlElement, Protocol):
    def get_or_add_pPr(self) -> XmlElement: ...


class _RunWithXml(Protocol):
    _r: XmlElement


class _SectionWithXml(Protocol):
    _sectPr: XmlElement


class _TableElement(Protocol):
    tblPr: XmlElement | None


class _TableWithXml(Protocol):
    _tbl: _TableElement


class _CellElement(Protocol):
    def get_or_add_tcPr(self) -> XmlElement: ...


class _CellWithXml(Protocol):
    _tc: _CellElement


class _RowElement(Protocol):
    def get_or_add_trPr(self) -> XmlElement: ...


class _RowWithXml(Protocol):
    _tr: _RowElement


def oxml_element(tag: str) -> XmlElement:
    """Create a typed OOXML element via python-docx."""
    return cast(XmlElement, OxmlElement(tag))


def paragraph_xml(paragraph: Paragraph) -> XmlElement:
    """Return the underlying ``<w:p>`` OOXML element for a paragraph."""
    return cast(_ParagraphWithXml, paragraph)._p  # pyright: ignore[reportPrivateUsage]


def paragraph_properties_xml(paragraph: Paragraph) -> XmlElement:
    """Return or create ``<w:pPr>`` on a paragraph."""
    return cast(_ParagraphWithXml, paragraph)._p.get_or_add_pPr()  # pyright: ignore[reportPrivateUsage]


def run_xml(run: Run) -> XmlElement:
    """Return the underlying ``<w:r>`` OOXML element for a run."""
    return cast(_RunWithXml, run)._r  # pyright: ignore[reportPrivateUsage]


def section_properties_xml(section: Section) -> XmlElement:
    """Return the underlying ``<w:sectPr>`` OOXML element for a section."""
    return cast(_SectionWithXml, section)._sectPr  # pyright: ignore[reportPrivateUsage]


def table_properties_xml(table: Table) -> XmlElement | None:
    """Return ``<w:tblPr>`` for a table when present."""
    return cast(_TableWithXml, table)._tbl.tblPr  # pyright: ignore[reportPrivateUsage]


def cell_properties_xml(cell: object) -> XmlElement:
    """Return or create ``<w:tcPr>`` for a table cell."""
    return cast(_CellWithXml, cell)._tc.get_or_add_tcPr()  # pyright: ignore[reportPrivateUsage]


def header_row_properties_xml(table: Table) -> XmlElement:
    """Return or create ``<w:trPr>`` for a table's first row."""
    return cast(_RowWithXml, table.rows[0])._tr.get_or_add_trPr()  # pyright: ignore[reportPrivateUsage]
