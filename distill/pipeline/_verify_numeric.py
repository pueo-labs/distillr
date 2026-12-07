"""Pure numeric claim extraction and source-bank matching for write-time verify."""

# pyright: strict

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import deal

from distill.library.paths import strip_frontmatter

# Claim-side token shapes, most specific first. Small bare integers (<= 4
# digits, no decimal/percent/currency/multiplier) are deliberately not claims:
# list numbers, rankings, and "3 methods" would drown the signal.
_CLAIM_TOKEN_RE = re.compile(
    r"""
    (?:
        (?<![\w.])(?:-|\u2212)?\$\d[\d,]*(?:\.\d+)?            # money: $200, -$200, $1,250.50
      | (?<![\w.])\$(?:-|\u2212)\d[\d,]*(?:\.\d+)?             # money: $-200
      | (?<![\w.])(?:-|\u2212)?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?  # separated integer: 15,514 / -1,000.5%
      | (?<![\w.])(?:-|\u2212)?\d+\.\d+(?:[xX\u00d7]|%)?       # decimal / percent / multiplier: 72.6, -0.42, -3.5%, 2.0x
      | (?<![\w.])(?:-|\u2212)?\d+%                            # integer percent: 80%, -15%
      | (?<![\w.])[1-9]\d*[xX\u00d7]                           # integer multiplier: 3x, 10X
      | (?<![\w.])(?:-|\u2212)?\d{5,}                          # unseparated 5+ digit integer: 15514
      | (?<![\w.])(?:19|20)\d{2}                               # year: 1998, 2026
    )
    (?![\w%])(?!\.\d)                                          # boundary: a sentence period is fine,
    """,  # a continued number/word is not
    re.VERBOSE,
)

# Unit-bearing small numbers are load-bearing in hardware and deployment
# research, even when the bare integer would be too noisy to check globally.
_UNIT_CLAIM_TOKEN_RE = re.compile(
    r"""
    (?<![\w.])
    (?P<num>(?:-|\u2212)?\$?\d+(?:\.\d+)?|\$(?:-|\u2212)\d+(?:\.\d+)?)
    \s*
    (?:
        [KMGTPE]?i?B(?:/s)?        # GB, GiB, TB/s
      | [KMGTPE]?B(?:/s)?          # MB, GB, TB, GB/s
      | GbE|Gb/s|Gbit/s
      | W|kW|MW
      | PFLOPS?|TFLOPS?|TOPS|FLOPS?
      | degrees?\s*[CF]
      | \N{DEGREE SIGN}[CF]
      | thousand|billion|million|trillion
      | [kKMBT](?![A-Za-z0-9/%])
      | parameters?
    )
    (?![\w%])
    """,
    re.IGNORECASE | re.VERBOSE,
)

_SCALE_FACTORS: dict[str, int] = {
    "thousand": 1_000,
    "k": 1_000,
    "million": 1_000_000,
    "m": 1_000_000,
    "billion": 1_000_000_000,
    "b": 1_000_000_000,
    "trillion": 1_000_000_000_000,
    "t": 1_000_000_000_000,
}

# Scale words (case-insensitive) or attached scale suffixes (case-sensitive for
# M/B/T so "10m" minutes/meters is not read as 10 million; k/K allowed for thousand).
_TRAILING_SCALE_RE = re.compile(
    r"""
    ^(?:
        \s*(?P<word>(?i:thousand|million|billion|trillion))\b
      | (?P<suffix>[kKMBT])(?![A-Za-z0-9/%])
    )
    """,
    re.VERBOSE,
)

# Reference words preceding a space-separated pair of numbers ("Figure 3 100 GB",
# "Table 2 500", "[3] 100") must prevent space-thousand merging ("3100").
_REFERENCE_PREFIX_RE = re.compile(
    r"(?:\b(?:figures?|figs?\.?|tables?|tabs?\.?|sections?|secs?\.?|"
    r"equations?|eqs?\.?|chapters?|parts?|appendix|appendices|"
    r"alg(?:orithm)?s?\.?|listings?|steps?|items?|lines?|pages?|pp?\.?)"
    r"|\u00a7|\[\d+\])\s*$",
    re.IGNORECASE,
)

# Source-side tokens are broader: any signed digit run (plus comma/space-separated
# thousands, optional trailing % or multiplier suffix) so a claim can match
# however the source typeset it. PDF extraction often renders 15,514 as "15 514".
_SOURCE_TOKEN_RE = re.compile(
    r"""
    (?:
        (?P<sign>(?<![\w.])-|(?:\u2212))\$?
      | \$(?P<post_sign>-|\u2212)
    )?
    (?P<digits>\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?P<tail>%|(?:[xX\u00d7]|\s*(?:times|-fold|\s+fold))(?![A-Za-z0-9%]))?
    """,
    re.VERBOSE | re.IGNORECASE,
)

# Insight tokens that look numeric but are identifiers, not claims.
_ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}$")

# Strip these spans from insight lines before scanning: URLs and markdown link
# targets carry digits (arxiv.org/abs/2604.11544) that are not prose claims.
_URL_RE = re.compile(r"https?://\S+|\]\([^)]*\)")

_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _prose_lines(body: str) -> list[str]:
    """Yield markdown lines that are not inside a *closed* fenced code block.

    An unclosed fence is treated as prose: otherwise a missing closer would hide
    every later numeric claim from the verify gate.
    """

    prose: list[str] = []
    pending: list[str] = []
    in_fence = False
    for raw_line in body.splitlines():
        if _FENCE_RE.match(raw_line):
            if in_fence:
                pending.clear()
                in_fence = False
            else:
                in_fence = True
            continue
        if in_fence:
            pending.append(raw_line)
        else:
            prose.append(raw_line)
    if in_fence:
        prose.extend(pending)
    return prose


@dataclass(frozen=True)
class NumericClaim:
    """One load-bearing numeric token found in an insight body."""

    token: str  # as written: "72.6", "15,514", "47.33%", "$200", "2026", "3x"
    kind: str  # "money" | "integer" | "decimal" | "percent" | "year" | "multiplier"
    context: str  # the (trimmed) line it appeared on
    scale_factor: int = 1  # 1, 1_000, 1_000_000, 1_000_000_000, 1_000_000_000_000


@dataclass(frozen=True)
class VerifyReport:
    """Outcome of grounding one insight against its source receipt."""

    checked: int
    unsupported: tuple[NumericClaim, ...]
    mode: str

    @property
    def supported(self) -> int:
        return self.checked - len(self.unsupported)

    @property
    def ok(self) -> bool:
        return not self.unsupported


def _classify(token: str) -> str:
    normalized = token.replace("\u2212", "-")
    unsigned = normalized.lstrip("-")
    if "$" in unsigned:
        return "money"
    if unsigned.endswith("%"):
        return "percent"
    if unsigned.lower().endswith(("x", "\u00d7")):
        return "multiplier"
    if "." in unsigned:
        return "decimal"
    if "," in unsigned:
        return "integer"
    return "year" if re.fullmatch(r"(?:19|20)\d{2}", normalized) else "integer"


def _canonical(token: str) -> str:
    """Normalize a token to a signed bare digit string: ``-$15,514.50%`` -> ``-15514.50``."""
    normalized = token.replace("\u2212", "-")
    negative = normalized.startswith("-") or normalized.startswith("$-")
    bare = normalized.replace("-", "").strip("$%xX\u00d7").replace(",", "").replace(" ", "")
    return f"-{bare}" if negative and bare else bare


def _trailing_scale(text: str, pos: int) -> int:
    match = _TRAILING_SCALE_RE.match(text[pos:])
    if match is None:
        return 1
    label = (match.group("word") or match.group("suffix") or "").lower()
    return _SCALE_FACTORS.get(label, 1)


def _format_scaled_int(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return f"{value:.12g}"


def claim_dedup_key(claim: NumericClaim) -> tuple[str, str, int]:
    """Deduplication key keeping signed, multiplier, and scaled claims distinct."""
    canon = _canonical(claim.token)
    if claim.kind == "multiplier":
        return ("multiplier", canon, 1)
    if claim.scale_factor > 1:
        try:
            scaled = float(canon) * claim.scale_factor
        except ValueError:  # pragma: no cover - canon is digits by construction
            return ("scaled", canon, claim.scale_factor)
        return ("numeric", _format_scaled_int(scaled), 1)
    return ("numeric", canon, 1)


_VALID_CLAIM_KINDS = frozenset({"money", "percent", "decimal", "integer", "year", "multiplier"})


def _claims_well_formed(claims: list[NumericClaim]) -> bool:
    """Every extracted claim has a non-empty token and a known kind.

    Runtime contract over extraction from untrusted markdown
    (docs/design/verification-depth.md): a regex or classifier change that ever
    emitted an empty token or an unknown kind is caught at the boundary.
    """
    return all(bool(c.token) and c.kind in _VALID_CLAIM_KINDS for c in claims)


@deal.post(_claims_well_formed)  # pyright: ignore[reportUnknownMemberType] -- deal stubs type the validator as Unknown
def extract_numeric_claims(insight_text: str) -> list[NumericClaim]:
    """Pull the checkable numeric claims out of an insight's markdown body.

    Frontmatter, fenced code blocks, URLs/markdown link targets, and
    arXiv-shaped identifiers are excluded; everything else that matches the
    claim shapes above is a claim the source must support.
    """
    body = strip_frontmatter(insight_text)
    claims: list[NumericClaim] = []
    for raw_line in _prose_lines(body):
        line = _URL_RE.sub(" ", raw_line)
        covered_spans: list[tuple[int, int]] = []
        for match in _CLAIM_TOKEN_RE.finditer(line):
            token = match.group(0)
            covered_spans.append(match.span())
            if _ARXIV_ID_RE.fullmatch(_canonical(token).lstrip("-")):
                continue
            kind = _classify(token)
            scale = 1 if kind in {"percent", "multiplier"} else _trailing_scale(line, match.end())
            if kind == "year" and scale > 1:
                kind = "integer"
            claims.append(
                NumericClaim(
                    token=token,
                    kind=kind,
                    context=raw_line.strip(),
                    scale_factor=scale,
                )
            )
        for match in _UNIT_CLAIM_TOKEN_RE.finditer(line):
            if any(start <= match.start("num") < end for start, end in covered_spans):
                continue
            token = match.group("num")
            if _ARXIV_ID_RE.fullmatch(_canonical(token).lstrip("-")):
                continue
            scale = _trailing_scale(line, match.end("num"))
            claims.append(
                NumericClaim(
                    token=token,
                    kind=_classify(token),
                    context=raw_line.strip(),
                    scale_factor=scale,
                )
            )
    return claims


@dataclass(frozen=True, slots=True)
class _SourceBank:
    """Indexed numeric evidence extracted from a source receipt."""

    strings: frozenset[str]
    values: tuple[float, ...]
    multipliers: tuple[float, ...]
    decimal_shares: tuple[float, ...]
    percent_as_shares: tuple[float, ...]


def _add_source_number(
    canon: str,
    strings: set[str],
    values: list[float],
    decimal_shares: list[float],
    *,
    allow_decimal_share: bool = True,
) -> float | None:
    try:
        val = float(canon)
    except ValueError:  # pragma: no cover - canon is digits by construction
        return None
    if canon not in strings:
        strings.add(canon)
        values.append(val)
        if allow_decimal_share and "." in canon and -1.0 <= val <= 1.0:
            decimal_shares.append(val)
    return val


def _expand_source_digits(
    source_text: str,
    match: re.Match[str],
) -> tuple[list[str], str]:
    """Expand one source regex match into canonical strings plus its primary reading."""
    sign = "-" if (match.group("sign") or match.group("post_sign")) else ""
    digits = match.group("digits")
    is_space_grouped = " " in digits and "," not in digits
    if not is_space_grouped:
        primary = sign + digits.replace(",", "")
        return [primary], primary
    prefix_window = source_text[max(0, match.start() - 32) : match.start()]
    ref_prefix = bool(_REFERENCE_PREFIX_RE.search(prefix_window))
    parts = digits.split(" ")
    candidates: list[str] = []
    if not ref_prefix:
        candidates.append(sign + "".join(parts))
    for idx, part in enumerate(parts):
        candidates.append((sign if idx == 0 else "") + part)
    return candidates, (candidates[-1] if ref_prefix else candidates[0])


def extract_source_bank(source_text: str) -> _SourceBank:
    """Extract normalized signed numbers, scales, multipliers, and shares from source text."""
    strings: set[str] = set()
    values: list[float] = []
    multipliers: list[float] = []
    decimal_shares: list[float] = []
    percent_as_shares: list[float] = []

    for match in _SOURCE_TOKEN_RE.finditer(source_text):
        tail = (match.group("tail") or "").strip()
        candidates, primary_canon = _expand_source_digits(source_text, match)
        scale = 1 if tail else _trailing_scale(source_text, match.end())
        for raw_canon in candidates:
            val = _add_source_number(raw_canon, strings, values, decimal_shares)
            if val is not None and scale > 1:
                _add_source_number(
                    _format_scaled_int(val * scale),
                    strings,
                    values,
                    decimal_shares,
                    allow_decimal_share=False,
                )
        if not tail:
            continue
        try:
            primary_val = float(primary_canon)
        except ValueError:  # pragma: no cover - digits by construction
            continue
        if tail == "%":
            share = primary_val / 100.0
            percent_as_shares.append(share)
            decimal_shares.append(share)
        else:
            multipliers.append(primary_val)

    return _SourceBank(
        strings=frozenset(strings),
        values=tuple(values),
        multipliers=tuple(multipliers),
        decimal_shares=tuple(decimal_shares),
        percent_as_shares=tuple(percent_as_shares),
    )


def _same_sign(a: float, b: float) -> bool:
    if a == 0.0 and b == 0.0:
        return True
    return (a < 0.0) == (b < 0.0)


def _match_with_tolerance(target: float, tolerance: float, pool: Sequence[float]) -> bool:
    return any(_same_sign(target, value) and abs(value - target) <= tolerance for value in pool)


def _is_scaled_supported(
    raw_target: float,
    decimals: int,
    scale_factor: int,
    bank: _SourceBank,
) -> bool:
    scaled_target = raw_target * scale_factor
    if _format_scaled_int(scaled_target) in bank.strings:
        return True
    if not decimals:
        return False
    tol = 0.5 * (10**-decimals) * scale_factor + 1e-6
    return _match_with_tolerance(scaled_target, tol, bank.values)


def is_supported_in_bank(claim: NumericClaim, bank: _SourceBank) -> bool:
    canon = _canonical(claim.token)
    try:
        raw_target = float(canon)
    except ValueError:  # pragma: no cover - canon is digits by construction
        return False
    decimals = len(canon.split(".", 1)[1]) if "." in canon else 0

    if claim.kind == "multiplier":
        tol = 0.5 * (10**-decimals) + 1e-12 if decimals else 1e-9
        return _match_with_tolerance(raw_target, tol, bank.multipliers)
    if claim.scale_factor > 1:
        return _is_scaled_supported(raw_target, decimals, claim.scale_factor, bank)
    if canon in bank.strings:
        return True
    if claim.kind == "percent" and -100.0 <= raw_target <= 100.0:
        share_tol = (0.5 * (10**-decimals) / 100.0) + 1e-12
        if _match_with_tolerance(raw_target / 100.0, share_tol, bank.decimal_shares):
            return True
    if "." not in canon:
        return False
    tolerance = 0.5 * (10**-decimals) + 1e-12
    if _match_with_tolerance(raw_target, tolerance, bank.values):
        return True
    return -1.0 <= raw_target <= 1.0 and _match_with_tolerance(
        raw_target, tolerance, bank.percent_as_shares
    )


def verify_insight(insight_text: str, source_text: str, *, mode: str = "warn") -> VerifyReport:
    """Ground every distinct numeric claim in *insight_text* against *source_text*.

    Pure: no IO. Deduplicates claims by canonical value before checking so
    ``checked``, ``supported``, and ``unsupported`` all count distinct claims
    (first context line wins).
    """
    claims = extract_numeric_claims(insight_text)
    bank = extract_source_bank(source_text)
    unsupported: list[NumericClaim] = []
    seen: set[tuple[str, str, int]] = set()
    distinct_count = 0
    for claim in claims:
        key = claim_dedup_key(claim)
        if key in seen:
            continue
        seen.add(key)
        distinct_count += 1
        if not is_supported_in_bank(claim, bank):
            unsupported.append(claim)
    return VerifyReport(checked=distinct_count, unsupported=tuple(unsupported), mode=mode)
