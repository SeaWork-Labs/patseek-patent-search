#!/usr/bin/env python3
"""Offline field observations for World candidates; never legal feature mapping."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import importlib.util
_spec = importlib.util.spec_from_file_location("patseek_evidence_quality", Path(__file__).with_name("evidence_quality.py"))
_quality = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_quality)

FIELDS = ("title", "abstract", "claims", "description")


def _pattern(term: str):
    # Flexible English whitespace/hyphens without changing source offsets.
    parts = re.split(r"[\s\-‐‑–—]+", term.strip())
    body = r"[\s\-‐‑–—]+".join(re.escape(part) for part in parts)
    left = r"(?<![A-Za-z0-9])" if term[:1].isascii() and term[:1].isalnum() else ""
    right = r"(?![A-Za-z0-9])" if term[-1:].isascii() and term[-1:].isalnum() else ""
    return re.compile(left + body + right, re.IGNORECASE)


def observe_document(document: dict, features: list[dict]) -> dict:
    """Return literal excerpts with zero-based, end-exclusive source offsets.

    One hit per feature/field is sufficient to locate text, not to prove a
    relationship, a claim combination, an effective date or a legal status.
    """
    if not isinstance(document, dict) or not isinstance(features, list):
        raise ValueError("document必须为对象，features必须为列表")
    for feature in features:
        if not isinstance(feature, dict) or not feature.get("id") or not isinstance(feature.get("terms"), list) or not feature["terms"]:
            raise ValueError("每个特征须提供id和非空terms列表")
        if any(not isinstance(term, str) or not term.strip() for term in feature["terms"]):
            raise ValueError("terms须为非空字符串")
    pid = str(document.get("pid") or "").strip().upper()
    result = {
        "pid": pid, "title": document.get("title") or "", "country": pid[:2],
        "pubdate": document.get("pubdate") or "", "applicant": document.get("applicant") or "",
        "claim_mapping": "unverified", "legal_status": "unverified", "family": "unverified",
        "fields": {}, "observations": [],
        "source_quality": _quality.assess(document),
    }
    for field in FIELDS:
        text = document.get(field)
        if text is not None and not isinstance(text, str):
            raise ValueError(f"{pid}.{field}须为字符串或null")
        result["fields"][field] = {"provided": bool(text and text.strip()), "characters": len(text or "")}
        if not text:
            continue
        for feature in features:
            matches = [(match, term) for term in feature["terms"] if (match := _pattern(term).search(text))]
            if not matches:
                continue
            match, term = min(matches, key=lambda pair: pair[0].start())
            start, end = max(0, match.start() - 100), min(len(text), match.end() + 180)
            result["observations"].append({
                "feature_id": feature["id"], "field": field, "term": term,
                "start": start, "end": end, "quote": text[start:end],
                "hit_start": match.start(), "hit_end": match.end(),
                "translation_status": "original_response_text; language_unverified",
                "assessment": "lexical_observation_only",
            })
    return result


def audit(response: dict, features: list[dict], expected_countries: list[str] | None = None) -> dict:
    if not isinstance(response, dict) or not isinstance(response.get("patent_list"), list):
        raise ValueError("需要包含patent_list列表的成功响应；请求失败不能解释为0条")
    total = response.get("total")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise ValueError("响应total须为非负整数")
    expected = {country.upper() for country in expected_countries or []}
    documents, duplicates, seen = [], [], set()
    for document in response["patent_list"]:
        observed = observe_document(document, features)
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]+", observed["pid"]):
            raise ValueError("候选缺少合法公开号")
        if observed["pid"] in seen:
            duplicates.append(observed["pid"])
            continue
        seen.add(observed["pid"])
        documents.append(observed)
    mismatches = [item["pid"] for item in documents if expected and item["country"] not in expected]
    return {
        "total": total, "total_display": "≥10000（计数可能封顶）" if total >= 10000 else str(total),
        "sample_size": len(documents), "duplicate_pids": duplicates,
        "country_prefix_check": "failed" if mismatches else ("passed" if expected and documents else "unverified"),
        "country_mismatches": mismatches, "documents": documents,
        "limits": ["词命中仅为字段观察，不等于技术关系或权利要求覆盖。", "按公开号去重；不同公开阶段保留，同族数和法律状态未经核验。", "未返回的字段不能作为术语不存在的证据；字符位置只对应本次API原文。"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("response", type=Path)
    parser.add_argument("--features", required=True, type=Path, help="[{id, terms:[英文/当地语言变体]}]")
    parser.add_argument("--countries", nargs="*", default=[])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = audit(json.loads(args.response.read_text()), json.loads(args.features.read_text()), args.countries)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
