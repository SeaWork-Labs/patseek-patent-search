#!/usr/bin/env python3
"""Deterministic decision-quality gates for PatSeek evidence records."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

# Support standalone CLI and importlib-based consumers without packaging changes.
import importlib.util
_spec = importlib.util.spec_from_file_location("patseek_evidence_quality", Path(__file__).with_name("evidence_quality.py"))
_quality = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_quality)


def sample_complete(pool: dict) -> bool:
    total = int(pool.get("total") or 0)
    sample_size = int(pool.get("sample_size") or 0)
    # A zero response can be an over-narrow query, an unsupported field, or an
    # index/language mismatch. It is not a completely reviewed candidate pool.
    return total > 0 and sample_size >= (total if total < 30 else 30)


def international_reasons(record: dict) -> list[str]:
    """Return extra evidence failures for an explicitly world-market branch."""
    if record.get("market") != "world":
        return []
    reasons = []
    if record.get("country_prefix_rate") != 1.0:
        reasons.append("country_prefix_unverified")
    if record.get("preflight_validated") is not True:
        reasons.append("world_preflight_unvalidated")
    return reasons


def population_reasons(record):
    sources = record.get("sources") or [record.get("source") or record.get("command") or ""]
    if isinstance(sources, str):
        sources = [sources]
    if any("semantic" in str(value).lower() for value in sources) or record.get("total_kind") in {"sample", "ranked_sample"}:
        return ["ranked_sample_not_population"]
    if record.get("truncated") or int(record.get("total") or 0) >= 5000:
        return ["truncated"]
    return []


def route_comparison(routes: list[dict]) -> dict:
    rejected = []
    for route in routes:
        reasons = []
        reasons.extend(population_reasons(route))
        if not sample_complete(route):
            reasons.append("sample_incomplete")
        if not route.get("precision_accepted", False):
            reasons.append("precision_not_accepted")
        reasons.extend(international_reasons(route))
        if reasons:
            rejected.append({"id": route.get("id"), "reasons": reasons})
    return {
        "status": "comparable" if routes and not rejected else "not_comparable",
        "rejected_routes": rejected,
        "allow_quantitative_ranking": bool(routes) and not rejected,
    }


def opportunity(channels: list[dict], counterexamples: list[dict], boundary_stable: bool) -> dict:
    if counterexamples:
        return {
            "status": "contradicted",
            "allowed_label": "已有反例，不得称空白",
            "counterexamples": counterexamples,
        }
    problems = []
    for channel in channels:
        if population_reasons(channel):
            problems.extend({"id": channel.get("id"), "reason": reason} for reason in population_reasons(channel))
        elif not sample_complete(channel):
            problems.append({"id": channel.get("id"), "reason": "sample_incomplete"})
        elif not channel.get("precision_accepted", False):
            problems.append({"id": channel.get("id"), "reason": "precision_not_accepted"})
        for reason in international_reasons(channel):
            problems.append({"id": channel.get("id"), "reason": reason})
    if not boundary_stable:
        problems.append({"id": "boundary", "reason": "not_stable"})
    return {
        "status": "unverified" if problems or not channels else "low_density_hypothesis",
        "allowed_label": "当前证据不足以判断密度" if problems or not channels else "所列范围内的低密度假设",
        "problems": problems,
    }


def novelty(required_features: list[str], documents: list[dict]) -> dict:
    required = set(required_features)
    x_candidates = []
    source_quality = []
    for document in documents:
        quality = _quality.assess(document, document.get("critical_date"))
        source_quality.append({"pid": document.get("pid"), **quality})
        # Legacy records may omit raw fields: keep their candidate-level output,
        # but explicit contradictory/defective source data must override a flag.
        supplied_source = any(key in document for key in ("appdate", "pubdate", "claims", "description", "formula_missing", "text_truncated", "claim_head_missing", "identity_mismatch", "source_unavailable", "conflicting_dates", "version_verified"))
        blocked = supplied_source and (quality["claim_mapping_blocked"] or quality["date_screen"] in {"unknown", "conflict", "not_before_critical_date"})
        if required and document.get("date_eligible") is True and not blocked and required <= set(document.get("disclosed") or []):
            x_candidates.append(document.get("pid"))
    observed = set().union(*(set(document.get("disclosed") or []) for document in documents)) if documents else set()
    missing = sorted(required - observed)
    return {
        "status": "x_candidate_found" if x_candidates else "no_x_candidate_in_scope",
        "x_candidates": x_candidates,
        "missing_features": missing,
        "allow_novelty_guarantee": False,
        "source_quality": source_quality,
        "drafting_action": "evidence_review" if x_candidates else "ask_inventor_and_run_qy_comp",
    }


def partner(team_records: list[dict]) -> dict:
    rows = []
    for team in team_records:
        families = {str(value) for value in team.get("relevant_family_ids") or [] if value}
        technical_lead = bool(families and team.get("applicant_verified"))
        rows.append({
            "id": team.get("id"),
            "status": "comparable_team_lead" if technical_lead and len(families) >= 2 else "contact_lead_only" if technical_lead else "unverified",
            "relevant_family_count": len(families),
            "partner_ready": bool(
                technical_lead
                and len(families) >= 2
                and team.get("current_team_verified")
                and team.get("ownership_verified")
                and team.get("maturity_verified")
                and team.get("cooperation_interest_verified")
            ),
        })
    comparable = bool(rows) and all(row["status"] == "comparable_team_lead" for row in rows)
    ready = bool(rows) and all(row["partner_ready"] for row in rows)
    return {"status": "partner_evidence_ready" if ready else "technical_leads_only" if any(row["status"] != "unverified" for row in rows) else "unverified",
            "teams": rows, "allow_technical_lead_comparison": comparable,
            "allow_partner_ranking": ready}


def fto(branches: list[dict]) -> dict:
    """Keep FTO output at candidate-screening level until external checks exist."""
    rows = []
    for branch in branches:
        reasons = []
        if not sample_complete(branch):
            reasons.append("sample_incomplete")
        reasons.extend(international_reasons(branch))
        if int(branch.get("claim_candidate_count") or 0) <= 0:
            reasons.append("no_claim_mapped_candidate")
        if branch.get("official_status_verified") is not True:
            reasons.append("official_status_unverified")
        rows.append({"id": branch.get("id"), "reasons": reasons})
    return {
        "status": "candidate_screening_only",
        "branches": rows,
        "allow_low_risk_conclusion": False,
        "required_next_step": "逐项权利要求映射、目标国官方状态和同族/继续申请核验",
    }


def evaluate(payload: dict) -> dict:
    kind = payload.get("kind")
    if kind == "route_comparison":
        return route_comparison(payload.get("routes") or [])
    if kind == "opportunity":
        return opportunity(payload.get("channels") or [], payload.get("counterexamples") or [], bool(payload.get("boundary_stable")))
    if kind == "novelty":
        return novelty(payload.get("required_features") or [], payload.get("documents") or [])
    if kind == "partner":
        return partner(payload.get("teams") or [])
    if kind == "fto":
        return fto(payload.get("branches") or [])
    raise ValueError("kind必须是route_comparison、opportunity、novelty、partner或fto")


def main() -> int:
    parser = argparse.ArgumentParser(description="PatSeek决策输出质量闸门")
    parser.add_argument("evidence", type=Path, help="结构化证据JSON")
    args = parser.parse_args()
    try:
        payload = json.loads(args.evidence.read_text(encoding="utf-8"))
        print(json.dumps(evaluate(payload), ensure_ascii=False, indent=2))
        return 0
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
