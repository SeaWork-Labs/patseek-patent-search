#!/usr/bin/env python3
"""Offline source-quality checks; preserve dates and never infer legal status."""
from __future__ import annotations

from datetime import date
import re


def _date(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("date must be an ISO YYYY-MM-DD string")
    # date.fromisoformat also accepts compact dates; our record contract does not.
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("date must be an ISO YYYY-MM-DD string")
    return date.fromisoformat(value)


def source_flags(document: dict) -> list[str]:
    """Detect explicit defects only; a nonempty field is not completeness proof."""
    flags = []
    claims = document.get("claims")
    if isinstance(claims, str):
        head = claims.lstrip()
        if head.startswith(("的", "征在于", "特征在于", "其特征在于", "characterized in that")):
            flags.append("claim_head_missing")
    for field in ("claims", "description"):
        text = document.get(field)
        # Only empty figure/formula slots are deterministic. A mention of a
        # formula alone is insufficient: it may be present as text or a link.
        if isinstance(text, str) and re.search(r"(?:结构式|化学结构|通式)(?:如下(?:所示)?|为如下(?:所示)?|为)[：:]?[ \t]*(?:[；;。]|$|\r?\n[ \t]*\r?\n(?=[ \t]*(?:[0-9]+[.．、]|其中)))", text):
            flags.append("formula_missing")
    return list(dict.fromkeys(flags))


def assess(document: dict, critical_date: str | None = None) -> dict:
    if not isinstance(document, dict):
        raise ValueError("document must be an object")
    issues = source_flags(document)
    parsed = {}
    for field in ("appdate", "pubdate"):
        try:
            parsed[field] = _date(document.get(field))
        except ValueError:
            parsed[field] = None
            issues.append("invalid_" + field)
    if parsed["appdate"] and parsed["pubdate"] and parsed["appdate"] > parsed["pubdate"]:
        issues.append("application_after_publication")
    if document.get("conflicting_dates"):
        issues.append("conflicting_dates")
    # This remains a preliminary date screen, not priority/legal qualification.
    if isinstance(critical_date, str) and len(critical_date) == 8 and critical_date.isdigit():
        critical_date = critical_date[:4] + "-" + critical_date[4:6] + "-" + critical_date[6:]
    key = _date(critical_date) if critical_date is not None else None
    if parsed["pubdate"] is None:
        screen = "unknown"
    elif key is None:
        screen = "not_checked"
    elif parsed["pubdate"] < key:
        screen = "before_critical_date"
    else:
        screen = "not_before_critical_date"
    if any(issue in issues for issue in ("invalid_appdate", "invalid_pubdate", "application_after_publication", "conflicting_dates")):
        screen = "conflict"
    for field in ("claims", "description"):
        value = document.get(field)
        if not isinstance(value, str) or not value.strip():
            issues.append("missing_" + field)
    for flag in ("formula_missing", "text_truncated", "claim_head_missing", "identity_mismatch", "source_unavailable"):
        if document.get(flag):
            issues.append(flag)
    if document.get("version_verified") is False:
        issues.append("version_unverified")
    return {
        "issues": list(dict.fromkeys(issues)),
        "date_screen": screen,
        "claim_mapping_blocked": bool(issues),
        "original_completeness": "unverified",
        "legal_qualification": "unverified",
        "dates": {field: document.get(field) for field in ("appdate", "pubdate")},
    }
