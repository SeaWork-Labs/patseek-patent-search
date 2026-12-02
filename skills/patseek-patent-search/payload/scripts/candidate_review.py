#!/usr/bin/env python3
"""Validate candidate lifecycle and literal API evidence without network calls."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

_spec = importlib.util.spec_from_file_location("patseek_review_quality", Path(__file__).with_name("evidence_quality.py"))
_quality = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_quality)
STATES = {"queued", "priority_fulltext", "fetched", "reviewed", "excluded", "deferred", "source_unavailable"}
TERMINAL = {"reviewed", "excluded", "deferred", "source_unavailable"}


def validate(raw: dict, critical_date: str, base: Path) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("review must be an object")
    pid = str(raw.get("pid") or "").strip().upper()
    status = raw.get("status")
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]*[0-9][A-Z0-9]*", pid) or status not in STATES:
        raise ValueError("review requires pid and a supported status")
    reason = str(raw.get("reason") or "").strip()
    if status in {"excluded", "deferred", "source_unavailable"} and not reason:
        raise ValueError("excluded/deferred/source_unavailable requires reason")
    output = {"pid": pid, "status": status, "reason": reason, "quotes": [], "qualified": False}
    if status not in {"fetched", "reviewed"}:
        return output
    source = raw.get("source_path")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("fetched/reviewed requires source_path")
    path = Path(source)
    path = (path if path.is_absolute() else base / path).resolve()
    blob = path.read_bytes()
    body = json.loads(blob)
    if not isinstance(body, dict):
        raise ValueError("source must be a document or API response object")
    documents = body.get("patent_list", body.get("results", [body]))
    if not isinstance(documents, list):
        raise ValueError("source document list must be a list")
    found = [d for d in documents if isinstance(d, dict) and str(d.get("pid") or "").strip().upper() == pid]
    if len(found) != 1:
        raise ValueError("source must contain exactly one matching PID")
    document = dict(found[0])
    # Operator-observed defects augment raw data, never overwrite source dates.
    flags = raw.get("quality_flags") or {}
    allowed = {"formula_missing", "text_truncated", "claim_head_missing", "identity_mismatch", "source_unavailable", "conflicting_dates", "version_verified"}
    if not isinstance(flags, dict) or set(flags) - allowed or any(not isinstance(v, bool) for v in flags.values()):
        raise ValueError("quality_flags must contain supported boolean flags")
    for flag, value in flags.items():
        document[flag] = (value and document.get(flag, True)) if flag == "version_verified" else (value or document.get(flag, False))
    quality = _quality.assess(document, critical_date)
    output.update(source_path=str(path), source_sha256=hashlib.sha256(blob).hexdigest(), source_quality=quality)
    if status == "fetched":
        return output  # Downloaded is not read.
    if not reason:
        raise ValueError("reviewed requires a feature assessment in reason")
    quotes = raw.get("quotes")
    if not isinstance(quotes, list) or not quotes:
        raise ValueError("reviewed requires literal source quotes")
    for quote in quotes:
        if not isinstance(quote, dict):
            raise ValueError("quote must be an object")
        field = quote.get("field")
        start, end = quote.get("start"), quote.get("end")
        text = document.get(field) if isinstance(field, str) and field in {"claims", "description"} else None
        if not isinstance(text, str) or type(start) is not int or type(end) is not int or not (0 <= start < end <= len(text)) or text[start:end] != quote.get("quote"):
            raise ValueError("quote must exactly match claims/description offsets")
        if not isinstance(quote.get("feature_id"), str) or not quote["feature_id"].strip():
            raise ValueError("quote requires feature_id")
        output["quotes"].append(dict(quote))
    output["combination_assessment"] = raw.get("combination_assessment")
    output["qualified"] = not quality["claim_mapping_blocked"] and quality["date_screen"] == "before_critical_date"
    return output


def queue(candidates: dict) -> list[dict]:
    rows = []
    for pid, candidate in candidates.items():
        review = candidate.get("review") or {}
        if review.get("status") in TERMINAL:
            continue
        high = bool(set(candidate.get("signals") or []) & {"high_coverage", "decisive_evidence"}) or review.get("status") == "priority_fulltext"
        rows.append({"pid": pid, "status": review.get("status", "unknown"), "priority": "high" if high else "normal", "sources": candidate.get("sources", []), "legacy_unreviewed": not bool(review)})
    return sorted(rows, key=lambda row: (row["priority"] != "high", row["pid"]))


def verified_x(raw, critical_date, base, required_features):
    """Re-read the source, then validate an explicit reviewer combination judgment.

    Literal quotes establish traceability, not automatic semantic/legal truth.
    """
    review = validate(raw, critical_date, base)
    required = set(required_features)
    observed = {q["feature_id"] for q in review["quotes"]}
    assessment = raw.get("combination_assessment") or {}
    if (not review["qualified"] or not required or not required <= observed
            or not observed <= required or not isinstance(assessment, dict)
            or assessment.get("same_embodiment") is not True
            or not isinstance(assessment.get("reason"), str) or not assessment["reason"].strip()):
        raise ValueError("X evidence requires all current features and a same-embodiment relationship assessment")
    return review
