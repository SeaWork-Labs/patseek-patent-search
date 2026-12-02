"""Offline, additive report admission. Semantic judgments remain the reviewer's job.

Invalid or missing reviews become appendix leads; they do not abort the report.
This module does not change invalidity candidate_review.qualified or legal gates.
"""
from __future__ import annotations

import argparse
import importlib.util
import hashlib
import json
import re
from datetime import date
from collections import Counter
from pathlib import Path

_quality_spec = importlib.util.spec_from_file_location("patseek_admission_quality", Path(__file__).with_name("evidence_quality.py"))
_quality = importlib.util.module_from_spec(_quality_spec)
_quality_spec.loader.exec_module(_quality)

ROLES = {"main", "component", "alternative", "background", "pending", "excluded"}
EVIDENCE_ROLES = {"main", "component", "alternative"}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def scope_hash(evidence):
    """Bind reuse to task, scope, snapshot, features and branch definitions."""
    return fingerprint({key: evidence.get(key) for key in
                        ("task_type", "scope", "as_of", "features", "report_branches")})


def source_document(path, pid):
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict):
        raise ValueError("source_not_object")
    docs = body.get("patent_list", body.get("results", [body]))
    if not isinstance(docs, list):
        raise ValueError("source_not_list")
    found = [d for d in docs if isinstance(d, dict)
             and str(d.get("pid", "")).strip().upper() == pid]
    if len(found) != 1:
        raise ValueError("source_identity_ambiguous")
    return found[0]


def publication_screen(doc, evidence):
    """Snapshot includes its date; ordinary prior art must precede the critical date."""
    def parse(value):
        raw = str(value or "")
        if re.fullmatch(r"[0-9]{8}", raw):
            raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
        return date.fromisoformat(raw)
    try:
        published = parse(doc.get("pubdate"))
        snapshot = parse(evidence.get("as_of"))
        if published > snapshot:
            return "公开日晚于报告截止日"
        if doc.get("appdate") and parse(doc["appdate"]) > published:
            return "申请日与公开日冲突"
        critical = (evidence.get("scope") or {}).get("critical_date")
        if evidence.get("task_type") in {"novelty", "invalidity"}:
            if not critical:
                return "法律检索缺少关键日，不能认定普通现有技术"
            if published >= parse(critical):
                return "未在关键日前公开；抵触申请须另行核验，不能充当普通现有技术"
    except (ValueError, TypeError):
        return "公开日/截止日/关键日缺失或格式错误，日期待核"
    return None


def assess(evidence, base=None):
    base = Path(base or Path.cwd())
    details = evidence.get("details") or []
    details = [d for d in details if isinstance(d, dict)] if isinstance(details, list) else []
    result = {"rows": [], "appendix": [], "issues": [], "claims": [], "drafts": [],
              "legacy": "report_admission" not in evidence}
    seen_appendix = set()

    def lead(pid, branch, role, reason):
        key = (pid, branch, role, reason)
        if key not in seen_appendix:
            result["appendix"].append({"pid": pid, "branch_id": branch, "role": role, "reason": reason})
            seen_appendix.add(key)

    admission = evidence.get("report_admission")
    if not isinstance(admission, dict) or type(admission.get("schema_version")) is not int or admission.get("schema_version") != 1 or not isinstance(admission.get("reviews"), list):
        result["issues"].append("缺少或不支持报告准入记录；详情仅列候选附录，不自动作为正文证据。")
        reviews = []
    else:
        reviews = admission["reviews"]
    features = {f["id"] for f in evidence.get("features", [])
                if isinstance(f, dict) and isinstance(f.get("id"), str)}
    branches = evidence.get("report_branches", [{"id": "main", "text": "当前任务"}])
    branches = {b["id"]: str(b.get("text") or b["id"]) for b in branches
                if isinstance(b, dict) and isinstance(b.get("id"), str)} if isinstance(branches, list) else {}
    keys = [(str(r.get("pid", "")).strip().upper(), r.get("branch_id", "main"))
            for r in reviews if isinstance(r, dict) and isinstance(r.get("branch_id", "main"), str)]
    duplicates = {key for key, count in Counter(keys).items() if count > 1}
    reviewed_pids = set()
    for review in reviews:
        if not isinstance(review, dict):
            result["issues"].append("准入记录不是对象，已跳过。")
            continue
        pid = str(review.get("pid", "")).strip().upper()
        branch = review.get("branch_id", "main")
        role = review.get("role", "pending")
        if not isinstance(branch, str) or not isinstance(role, str):
            lead(pid, "-", "pending", "branch_id/role类型错误")
            continue
        reviewed_pids.add(pid)
        if role in {"excluded", "background", "pending"}:
            lead(pid, branch, role, str(review.get("reason") or "未提供处置原因"))
            continue
        errors = []
        if not pid or (pid, branch) in duplicates:
            errors.append("文献身份缺失或同文献同分支重复核读")
        if role not in EVIDENCE_ROLES or review.get("status") != "reviewed":
            errors.append("尚未完成技术关系核读")
        if branch not in branches:
            errors.append("分支未在当前任务注册")
        if review.get("scope_sha256") != scope_hash(evidence):
            errors.append("任务范围/特征/日期已变更")
        if not isinstance(review.get("reason"), str) or not review["reason"].strip():
            errors.append("缺少技术关系判断")
        if not isinstance(review.get("limitation"), str) or not review["limitation"].strip():
            errors.append("缺少引用能力边界")
        doc = None
        try:
            source = review.get("source_path")
            if not isinstance(source, str) or not source.strip():
                raise ValueError("missing_source_path")
            path = Path(source)
            path = path if path.is_absolute() else base / path
            doc = source_document(path, pid)
            if review.get("source_sha256") != fingerprint(doc):
                errors.append("来源内容已变更")
        except (OSError, ValueError) as exc:
            errors.append("来源不可核验: " + str(exc))
        if doc:
            date_issue = publication_screen(doc, evidence)
            if date_issue:
                errors.append(date_issue)
        observations = review.get("observations")
        if not isinstance(observations, list) or not observations:
            errors.append("缺少原文特征观察")
            observations = []
        supported = set()
        for obs in observations:
            if not isinstance(obs, dict):
                errors.append("原文观察结构错误")
                continue
            feature, field = obs.get("feature_id"), obs.get("field")
            start, end, quote = obs.get("start"), obs.get("end"), obs.get("quote")
            if not isinstance(feature, str) or feature not in features:
                errors.append("特征不属于当前任务")
            text = doc.get(field) if doc and isinstance(field, str) else None
            if (not isinstance(field, str) or field not in {"claims", "description"} or not isinstance(text, str)
                    or type(start) is not int or type(end) is not int
                    or not isinstance(quote, str) or not quote
                    or not 0 <= start < end <= len(text) or text[start:end] != quote):
                errors.append("引文或字符位置不可核验")
            elif isinstance(feature, str) and feature in features:
                supported.add(feature)
        if errors:
            lead(pid, branch, "pending", "；".join(dict.fromkeys(errors)))
            continue
        applicant = doc.get("applicant")
        flags = review.get("metadata_flags")
        flags = flags if isinstance(flags, dict) else {}
        raw_applicant = applicant
        metadata_notes = []
        automatic_flags = _quality.source_flags(doc)
        if "claim_head_missing" in automatic_flags:
            metadata_notes.append("权利要求开头疑似缺失；局部引文可核读，全权项映射和X/FTO结论待补齐原文。")
        if "formula_missing" in automatic_flags:
            metadata_notes.append("存在空的结构式位置；相关化学结构不能从当前文本确定。")
        if (flags.get("applicant_unverified") is True or not isinstance(applicant, str)
                or len(applicant) > 160):
            applicant = "主体字段待核（原值见附录）"
            metadata_notes.append("申请人字段未核验或过长，不用于主体归属判断。")
        elif not applicant.strip():
            applicant = "未提供"
        if flags.get("text_truncated") is True:
            metadata_notes.append("观察到文本截断；仅使用完整可读的局部引文，不能外推全权项。")
        if flags.get("text_garbled") is True:
            metadata_notes.append("观察到文本乱码；仅使用可核读片段，官方原文及其他权项待核。")
        result["rows"].append({"pid": pid, "branch_id": branch, "branch": branches[branch],
                               "role": role, "features": sorted(supported),
                               "reason": review["reason"], "limitation": review["limitation"],
                               "observations": observations, "source_path": str(path),
                               "applicant": applicant, "raw_applicant": raw_applicant,
                               "metadata_notes": metadata_notes})
    for detail in details:
        pid = str(detail.get("pid", "")).strip().upper()
        if pid not in reviewed_pids:
            role = "excluded" if detail.get("review_status") == "excluded" else "pending"
            lead(pid, "-", role, "旧记录/详情未绑定当前任务的技术准入核读")
    lookup = {(row["pid"], row["branch_id"]): row for row in result["rows"]}
    claims = evidence.get("technical_claims") or []
    if not isinstance(claims, list):
        result["issues"].append("technical_claims结构错误，未用于正文。")
        claims = []
    for claim_index, claim in enumerate(claims):
        errors, citations = [], []
        if not isinstance(claim, dict) or not isinstance(claim.get("text"), str) or not claim["text"].strip():
            result["issues"].append("分析结论缺少文本，已跳过。")
            continue
        refs = claim.get("citations")
        if not isinstance(refs, list) or not refs:
            errors.append("结论缺少绑定引用")
            refs = []
        for ref in refs:
            if not isinstance(ref, dict):
                errors.append("引用结构错误")
                continue
            pid, branch = str(ref.get("pid", "")).strip().upper(), ref.get("branch_id", "main")
            row = lookup.get((pid, branch)) if isinstance(branch, str) else None
            selected = ref.get("feature_ids")
            if (not row or ref.get("role") != row["role"] or not isinstance(selected, list)
                    or not selected or any(not isinstance(f, str) or f not in row["features"] for f in selected)):
                errors.append("文献/分支/角色/特征超出核读支持范围")
            else:
                citations.append({"pid": pid, "branch_id": branch, "role": row["role"],
                                  "feature_ids": selected, "limitation": row["limitation"]})
        # Unicode \b misses a publication immediately followed by Chinese prose.
        mentioned = set(re.findall(r"(?<![A-Z0-9])(?:(?:CN|US|WO|EP|KR|TW)[0-9][A-Z0-9]*|JP(?:[HSR][0-9]|[0-9])[A-Z0-9]*)(?![A-Z0-9])", claim["text"], re.I))
        if not {pid.upper() for pid in mentioned} <= {ref["pid"] for ref in citations}:
            errors.append("分析文本中的公开号未绑定引用")
        target = "drafts" if errors else "claims"
        result[target].append({"text": claim["text"], "claim_index": claim_index, "citations": citations,
                               "issues": list(dict.fromkeys(errors))})
    return result


def main():
    parser = argparse.ArgumentParser(description="离线检查报告准入；失败文献降级，不调用模型/API")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--template-source", type=Path, help="生成核读模板，不自动判定相关性")
    parser.add_argument("--pid")
    parser.add_argument("--branch-id", default="main")
    parser.add_argument("--role", choices=sorted(ROLES), default="main")
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
    if args.template_source:
        if not args.pid:
            parser.error("--template-source须同时提供--pid")
        pid = args.pid.strip().upper()
        path = args.template_source.resolve()
        doc = source_document(path, pid)
        value = {"pid": pid, "branch_id": args.branch_id, "role": args.role,
                 "status": "pending", "scope_sha256": scope_hash(evidence),
                 "source_path": str(path), "source_sha256": fingerprint(doc),
                 "reason": "", "limitation": "", "observations": []}
    else:
        value = assess(evidence, args.evidence.parent)
    output = json.dumps(value, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
