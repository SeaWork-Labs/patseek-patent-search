#!/usr/bin/env python3
"""Validate and render bounded, auditable PatSeek Markdown reports."""

from __future__ import annotations

import copy
import argparse
import importlib.util
import json
import re
from pathlib import Path

_admission_spec = importlib.util.spec_from_file_location("patseek_report_admission", Path(__file__).with_name("report_admission.py"))
_admission = importlib.util.module_from_spec(_admission_spec)
_admission_spec.loader.exec_module(_admission)


BANNED = ("不存在侵权风险", "可自由实施", "全球无人申请", "保证新颖性", "已经具备新颖性")
REQUIRED = ("title", "role", "decision", "task_type", "as_of", "scope", "features", "searches", "gate", "limitations")
DUAL_SUMMARY_FIELDS = ("inventor_briefing", "agent_briefing", "inventor_advice", "agent_advice")


def validate(evidence: dict) -> list[str]:
    if not isinstance(evidence, dict):
        return ["证据须为JSON对象"]
    errors = [f"缺少字段: {field}" for field in REQUIRED if not evidence.get(field)]
    if errors:
        return errors
    if not isinstance(evidence["features"], list) or not evidence["features"]:
        errors.append("features必须为非空列表")
    if not isinstance(evidence["searches"], list) or not evidence["searches"]:
        errors.append("searches必须为非空列表")
    if not isinstance(evidence["scope"], dict) or not isinstance(evidence["gate"], dict):
        errors.append("scope和gate须为对象")
    if not isinstance(evidence["limitations"], list):
        errors.append("limitations须为列表")
    if errors:
        return errors
    for index, search in enumerate(evidence.get("searches") or [], 1):
        if not isinstance(search, dict):
            errors.append(f"searches[{index}]须为对象")
            continue
        for field in ("id", "market", "query", "total", "sample_size"):
            if field not in search:
                errors.append(f"searches[{index}]缺少{field}")
        if search.get("status") == "unverified":
            if not search.get("observability") or any(search.get(field) is not None and (type(search[field]) is not int or search[field] < 0) for field in ("total", "sample_size")):
                errors.append(f"searches[{index}]未核计数须null/非负整数并说明observability")
            if evidence.get("completion_reason") in {"evidence_ready", "saturated"}:
                errors.append("封存报告不能包含未核实的检索计数")
            continue
        if search.get("status") == "failed":
            if search.get("total") is not None or not search.get("error") or search.get("sample_size") != 0:
                errors.append(f"searches[{index}]失败时须total=null、sample_size=0并说明error")
            continue
        for field in ("total", "sample_size"):
            value = search.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                errors.append(f"searches[{index}].{field}须为非负整数")
        if search.get("total") == 0 and not search.get("zero_result_explained"):
            errors.append(f"searches[{index}]为0条但未说明字段/语言/表达式预检")
    gate = evidence.get("gate") or {}
    if not gate.get("status"):
        errors.append("gate缺少status")
    if evidence.get("task_type") == "fto" and gate.get("status") != "candidate_screening_only":
        errors.append("FTO报告只能通过candidate_screening_only闸门渲染")
    if _has_guarantee(evidence):
        errors.append("结论包含禁止的保证性表述")
    summaries = evidence.get("summary_claims") if isinstance(evidence.get("summary_claims"), dict) else {}
    plans = evidence.get("summary_plan") if isinstance(evidence.get("summary_plan"), dict) else {}
    for field in DUAL_SUMMARY_FIELDS:
        if not evidence.get(field) and not summaries.get(field) and not plans.get(field):
            errors.append(f"缺少双导读/双建议字段: {field}")
    audits = evidence.get("world_audits", [])
    if not isinstance(audits, list):
        errors.append("world_audits须为列表")
    else:
        for audit in audits:
            if not isinstance(audit, dict) or not isinstance(audit.get("documents"), list):
                errors.append("World核验须包含documents列表")
                continue
            for document in audit["documents"]:
                if not isinstance(document, dict) or not isinstance(document.get("observations", []), list):
                    errors.append("World文献/observations结构不合法")
                    continue
                for observation in document.get("observations", []):
                    if not isinstance(observation, dict):
                        errors.append("World原文观察须为对象")
                        continue
                    start, end = observation.get("start"), observation.get("end")
                    if (observation.get("field") not in ("title", "abstract", "claims", "description")
                            or not isinstance(observation.get("quote"), str)
                            or isinstance(start, bool) or isinstance(end, bool)
                            or not isinstance(start, int) or not isinstance(end, int)
                            or start < 0 or end <= start or end - start != len(observation.get("quote", ""))
                            or observation.get("assessment") != "lexical_observation_only"):
                        errors.append("World观察须为逐字段原文摘录及有效字符位置，不能伪装为权项覆盖")
    reviews = evidence.get("candidate_reviews", [])
    queue = evidence.get("candidate_review_queue", [])
    if not isinstance(reviews, list) or not isinstance(queue, list):
        errors.append("candidate_reviews/candidate_review_queue须为列表")
    else:
        if any(not isinstance(row, dict) or not row.get("pid") for row in queue):
            errors.append("候选待读队列须为含pid的对象列表")
        high_pending = any(isinstance(row, dict) and row.get("priority") == "high" for row in queue)
        if high_pending and (evidence.get("completion_reason") in {"evidence_ready", "saturated"} or gate.get("status") in {"evidence_ready", "saturated"}):
            errors.append("高优先级候选未核读/处置，不能发布证据就绪或饱和报告")
        x_pids = set(gate.get("x_candidates") or [])
        for review in reviews:
            if not isinstance(review, dict) or not review.get("pid") or not review.get("status"):
                errors.append("候选核读记录须含pid/status")
                continue
            if review["pid"] in x_pids and review.get("qualified") is not True:
                errors.append("未通过源质量核读的文献不能列为X候选")
    return errors


def _has_guarantee(value) -> bool:
    if isinstance(value, dict):
        # Source quotations and search expressions are evidence, not assertions.
        return any(_has_guarantee(item) for key, item in value.items() if key not in {"quote", "query", "term"})
    if isinstance(value, list):
        return any(_has_guarantee(item) for item in value)
    if not isinstance(value, str):
        return False
    for word in BANNED:
        for match in re.finditer(re.escape(word), value):
            prefix = value[max(0, match.start() - 12):match.start()]
            if not re.search(r"(?:不|不能|不得|不可|禁止|不应|不能据此|不得据此|不可据此)(?:断言|认定|声称|得出|保证)?[：:‘\"“]*$", prefix):
                return True
    return False


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(str(cell).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>") for cell in row) + " |" for row in rows)
    return "\n".join(lines)


def _section(heading: str, body) -> list[str]:
    body = str(body or "").strip()
    return [f"## {heading}", "", body, ""] if body else [f"## {heading}", "", "（待补充）", ""]


def bounded_conclusion(task_type: str, gate: dict) -> str:
    status = gate.get("status")
    if task_type == "fto":
        return "本次结果仅为候选权利筛查；不得据此作低风险、无侵权或自由实施结论。"
    if status == "not_comparable":
        return "现有证据不足以进行定量比较或排名；仅可交付分支技术线索与补检方向。"
    if status == "contradicted":
        return "已识别反例；不得将目标组合称为专利空白，应缩窄问题后重新验证。"
    if status == "no_x_candidate_in_scope":
        return "本次范围未形成X候选；这不保证新颖性，需继续QY-Comp、非专利和日期核验。"
    if status in {"contact_lead_only", "technical_leads_only"}:
        return "结果仅形成待联系技术线索，不构成团队排名、合作适格性或许可可行性判断。"
    if status == "unverified":
        return "当前证据不足以支持目标结论；保留为下一轮检索和外部核验输入。"
    return "结论受所列范围和限制约束；不得外推为法律、市场或商业保证。"


def current_statistical_gate(evidence):
    """Recompute from current scope and named search records, never a pasted label."""
    payload = copy.deepcopy(evidence.get("gate_input"))
    if not isinstance(payload, dict) or payload.get("scope") != evidence.get("scope"):
        return None
    kind = payload.get("kind")
    collection = "routes" if kind == "route_comparison" else "channels" if kind == "opportunity" else None
    if collection is None or not isinstance(payload.get(collection), list):
        return None
    searches = {r.get("id"): r for r in evidence.get("searches", []) if isinstance(r, dict)}
    for row in payload[collection]:
        if not isinstance(row, dict):
            return None
        source = searches.get(row.get("search_id"))
        if not source:
            return None
        # These fields belong to the current search, not a saved gate. Sampling
        # acceptance remains an explicit reviewer assessment, not an LLM score.
        for key in ("source", "sources", "command", "total_kind", "total", "sample_size", "truncated", "market", "country_prefix_rate", "preflight_validated"):
            row[key] = source.get(key)
        if (source.get("source") or source.get("command")) not in {"bool", "boolean"}:
            row["truncated"] = True
    spec = importlib.util.spec_from_file_location("report_current_gates", Path(__file__).with_name("decision_gates.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        return module.evaluate(payload)
    except (ValueError, TypeError, OverflowError):
        return None


def safe_gate(evidence, base):
    gate = copy.deepcopy(evidence["gate"])
    current = current_statistical_gate(evidence)
    if current is not None:
        gate = current
        gate["evidence_basis"] = "recomputed_current_scope_and_searches"
    elif gate.get("status") in {"comparable", "low_density_hypothesis", "partner_ready"} or gate.get("allow_quantitative_ranking") or gate.get("allow_partner_ranking"):
        gate.update(status="unverified", allow_quantitative_ranking=False,
                    allow_partner_ranking=False, allowed_label="当前证据不足以支持定量或适格性判断",
                    evidence_basis="legacy_gate_without_current_evidence")
    pids = gate.get("x_candidates") or []
    if not pids:
        return gate
    spec = importlib.util.spec_from_file_location("report_x_review", Path(__file__).with_name("candidate_review.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    reviews = {r["pid"]: r for r in evidence.get("candidate_reviews", []) if isinstance(r, dict) and r.get("pid")}
    required = [f["id"] for f in evidence["features"] if isinstance(f, dict) and isinstance(f.get("id"), str)]
    verified, provisional = [], []
    for pid in pids:
        try:
            module.verified_x(reviews.get(pid, {}), evidence["scope"].get("critical_date"), Path(base or Path.cwd()), required)
            verified.append(pid)
        except (OSError, ValueError, TypeError):
            provisional.append(pid)
    gate.update(x_candidates=verified, provisional_x_candidates=provisional,
                x_evidence_basis="source_rechecked_and_reviewer_combination_assessment")
    if provisional and not verified:
        gate["status"] = "unverified"
    return gate


PLAN_TEMPLATES = {
    "action": {
        "verify_original": "补齐并核对原文及文献版本",
        "map_claims": "逐项映射目标权利要求",
        "verify_status": "核验目标国官方法律状态及同族/继续申请",
        "search_residual": "围绕未覆盖特征继续检索",
        "contact_owner": "核验权利归属并联系实际权利主体",
        "test_parameter": "核对同一实施例的参数和测试条件",
        "check_standard": "取得标准版本和规范条款，建立逐项对应",
    },
    "question": {
        "parameter": "参数及测试条件是否来自同一实施例？",
        "embodiment": "相关特征是否在同一实施例中组合公开？",
        "relationship": "各部件或步骤之间的必要关系是什么？",
        "date": "关键日期和对应文献版本是否已核验？",
        "ownership": "现时权利归属是否已核验？",
        "maturity": "技术成熟度是否有可核验的实证？",
        "current_team": "当前实际团队是否已核验？",
        "cooperation": "合作意愿和约束是否已向相关主体核验？",
    },
}


def admitted_by_index(evidence, admitted):
    originals = evidence.get("technical_claims") if isinstance(evidence.get("technical_claims"), list) else []
    result = {}
    for row in admitted["claims"]:
        index = row.get("claim_index")
        if type(index) is int:
            result[index] = row
            continue
        # Legacy helper input: a unique text match is safe; duplicate text
        # cannot identify which original citation passed, so stay pending.
        matches = [i for i, item in enumerate(originals) if isinstance(item, dict) and item.get("text") == row.get("text")]
        if len(matches) == 1:
            result[matches[0]] = row
    return result


def plan_section(evidence, admitted, field):
    """Render controlled actions/questions, without turning free prose into facts."""
    plans = evidence.get("summary_plan")
    items = plans.get(field, []) if isinstance(plans, dict) else []
    features = {item.get("id"): item.get("text", "") for item in evidence.get("features", []) if isinstance(item, dict)}
    accepted = admitted_by_index(evidence, admitted)
    originals = evidence.get("technical_claims") if isinstance(evidence.get("technical_claims"), list) else []
    lines, pending = [], 0
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            pending += 1
            continue
        kind, category = item.get("kind"), item.get("type")
        ids, refs = item.get("feature_ids"), item.get("claim_indices", [])
        template = PLAN_TEMPLATES.get(kind, {}).get(category) if isinstance(kind, str) and isinstance(category, str) else None
        if (not template or not isinstance(ids, list) or not ids
                or any(not isinstance(value, str) or value not in features for value in ids)
                or not isinstance(refs, list)
                or set(item) - {"kind", "type", "feature_ids", "claim_indices"}):
            pending += 1
            continue
        facts = []
        valid = True
        for index in refs:
            if type(index) is not int or not 0 <= index < len(originals) or not isinstance(originals[index], dict):
                valid = False
                break
            row = accepted.get(index)
            supported = {feature for citation in row["citations"] for feature in citation.get("feature_ids", [])} if row else set()
            if not row or not set(ids) <= supported:
                valid = False
                break
            facts.append(row)
        if not valid:
            pending += 1
            continue
        lines.append(("行动" if kind == "action" else "待确认问题") + "：" + template + "（" + "、".join(f"{features[value] or value} [{value}]" for value in ids) + "）。")
        for row in facts:
            citations = "、".join(f"[{r['pid']}](https://xinxin.chat/patent?pid={r['pid']})（{r['limitation']}）" for r in row["citations"])
            lines.append("已核读依据：" + row["text"] + " " + citations)
    if pending:
        lines.append(f"另有{pending}项建议结构或引用待补齐，未作为事实或行动依据。")
    return lines


def summary_section(evidence, admitted, field, heading):
    # New summaries refer to original technical_claims indices (zero based).
    indices = (evidence.get("summary_claims") or {}).get(field, []) if isinstance(evidence.get("summary_claims"), dict) else []
    originals = evidence.get("technical_claims") if isinstance(evidence.get("technical_claims"), list) else []
    accepted = admitted_by_index(evidence, admitted)
    lines = []
    for index in indices if isinstance(indices, list) else []:
        if type(index) is int and isinstance(originals, list) and 0 <= index < len(originals):
            original = originals[index]
            row = accepted.get(index) if isinstance(original, dict) else None
            if row:
                refs = "、".join(f"[{r['pid']}](https://xinxin.chat/patent?pid={r['pid']})（{r['limitation']}）" for r in row["citations"])
                lines.append(row["text"] + " " + refs)
    lines.extend(plan_section(evidence, admitted, field))
    return _section(heading, "\n\n".join(lines) or "尚无绑定引用的导读/建议；请结合下文已核验依据和限制阅读。")


def render(evidence: dict, base: Path | None = None) -> str:
    errors = validate(evidence)
    if errors:
        raise ValueError("; ".join(errors))
    admitted = _admission.assess(evidence, base)
    evidence = copy.deepcopy(evidence)
    evidence["gate"] = safe_gate(evidence, base)
    scope = evidence["scope"]
    lines = [f"# {evidence['title']}", "", "## 结论摘要", "", bounded_conclusion(evidence["task_type"], evidence["gate"]), ""]
    if admitted["appendix"] or admitted["drafts"] or admitted["issues"]:
        lines.extend(["存在尚未准入正文的候选或分析；本报告按已核读范围交付阶段材料，历史专项闸门不能替代当前技术引用准入。", ""])
    if any(row.get("priority") == "high" for row in evidence.get("candidate_review_queue", [])):
        lines.extend(["存在高优先级待核读候选；本报告为阶段材料，不表示证据就绪或检索饱和。", ""])
    lines.extend(["## 任务与范围", "", _table(
        ["字段", "内容"],
        [["使用者", evidence["role"]], ["待支持决策", evidence["decision"]], ["任务类型", evidence["task_type"]], ["检索日期", evidence["as_of"]], ["市场/数据库", scope.get("market", "未说明")], ["语言/文献", scope.get("language_and_sources", "未说明")], ["关键日期", scope.get("critical_date", "不适用/未提供")]],
    ), ""])
    # 前置·双导读（先发明人后代理人）
    lines.extend(summary_section(evidence, admitted, "inventor_briefing", "给发明人的导读"))
    lines.extend(summary_section(evidence, admitted, "agent_briefing", "给代理人的导读"))
    lines.extend(["## 特征或实施要素", "", _table(["ID", "内容"], [[item.get("id", "-"), item.get("text", "-")] for item in evidence["features"]]), ""])
    search_rows = []
    for search in evidence["searches"]:
        total = search["total"]
        displayed = "请求失败（不是0条）" if search.get("status") == "failed" else "计数未核（不是0条）" if search.get("status") == "unverified" else ("≥10000（可能封顶）" if total >= 10000 else total)
        search_rows.append([search["id"], search["market"], search["query"], displayed, search["sample_size"], search.get("observability", "未提供"), search.get("error") or search.get("action", "待说明")])
    lines.extend(["## 检索记录", "", _table(["分支", "市场", "检索式", "命中", "样本", "可观察性", "处理"], search_rows), ""])
    for role, heading in (("main", "主路线技术证据"), ("component", "限定组件参考"), ("alternative", "替代技术路线")):
        rows = [row for row in admitted["rows"] if row["role"] == role]
        if rows:
            lines.extend([f"## {heading}", "", "技术引用角色不等于X/Y资格或有效权利判断；仅支持已核读关系。", "", _table(
                ["文献", "分支", "主体", "支持的特征", "核读判断", "引用边界"],
                [[f"[{row['pid']}](https://xinxin.chat/patent?pid={row['pid']})", row["branch"], row["applicant"],
                  ", ".join(row["features"]), row["reason"], row["limitation"] + " " + " ".join(row["metadata_notes"])] for row in rows]), ""])
    if admitted["claims"]:
        lines.extend(["## 引用绑定的技术分析", "", "以下引用已校验来源和特征编号；语义解释仍须人工复核。", ""])
        for claim in admitted["claims"]:
            lines.extend([claim["text"], ""])
            for ref in claim["citations"]:
                lines.extend([f"引用：{ref['pid']} / {ref['branch_id']} / {', '.join(ref['feature_ids'])}。边界：{ref['limitation']}", ""])
    if admitted["issues"]:
        lines.extend(["## 准入说明", "", *[f"- {issue}" for issue in admitted["issues"]], ""])
    if admitted["appendix"]:
        lines.extend(["## 候选与处置附录（不作正文证据）", "", _table(
            ["文献", "分支", "角色", "处置/待核原因"],
            [[f"[{row['pid']}](https://xinxin.chat/patent?pid={row['pid']})" if row["pid"] else "未提供",
              row["branch_id"], row["role"], row["reason"]] for row in admitted["appendix"]]), ""])
    if admitted["rows"]:
        lines.extend(["## 准入原文依据（附录）", "", "字符位置从0开始、右端不含，仅对应API字段，不是官方段落号。", ""])
        for row in admitted["rows"]:
            lines.extend([f"### {row['pid']} / {row['branch']}", "", f"来源：[API文本]({row['source_path']})", ""])
            if row["metadata_notes"]:
                lines.extend(["；".join(row["metadata_notes"]), "", "申请人原值（未核）：" + str(row["raw_applicant"]), ""])
            lines.extend([_table(["特征", "字段", "字符区间", "响应原文"],
                [[obs["feature_id"], obs["field"], f"[{obs['start']}, {obs['end']})", obs["quote"]]
                 for obs in row["observations"]]), ""])
    if any(search["market"] == "world" for search in evidence["searches"]):
        lines.extend(_section("World证据边界", "本报告的命中数为检索响应计数，不代表全球专利总量或独立同族数量。国别按公开号前缀观察；WO/EP不能直接代表具体国家的有效权利。返回语言逐件核对，不能假定权利要求均为原始官方语言。词命中不证明技术关系或权利要求组合；缺失字段表示本次未提供。"))
        if not evidence.get("world_audits"):
            if admitted["rows"]:
                lines.extend(["已准入文献的局部技术引文见原文依据附录；未提供独立World词命中审计。官方语言、法律状态、同族及未准入候选仍待核验。", ""])
            else:
                lines.extend(["尚未提供技术准入原文核读；候选技术关系、法律状态和同族均待复核。", ""])
    if evidence.get("world_audits"):
        lines.extend(["## World词命中观察附录（不替代技术准入）", "", "下列记录仅为原文字面观察；正文技术关系须另经准入核读。", ""])
    for audit in evidence.get("world_audits", []):
        lines.extend(["## World逐字段核验", "", f"公开号前缀检查：{audit.get('country_prefix_check', 'unverified')}（仅当前样本）", ""])
        for document in audit["documents"]:
            lines.extend([f"### {document.get('pid', '-')} — {document.get('title', '-')}", "",
                          f"公开日：{document.get('pubdate') or '未提供'}；国别前缀：{document.get('country', '-')}；权项映射/法律状态/同族：待核验。", ""])
            quality = document.get("source_quality") or {}
            if quality.get("issues"):
                lines.extend(["源质量待核：" + "、".join(quality["issues"]) + "；原始日期保留，不自动交换。", ""])
            missing = [name for name, state in document.get("fields", {}).items() if not state.get("provided")]
            if missing:
                lines.extend(["本次未提供字段：" + "、".join(missing), ""])
            rows = [[item.get("feature_id", "-"), item["field"], f"[{item['start']}, {item['end']})", item["quote"], item.get("translation_status", "未核验")] for item in document.get("observations", [])]
            lines.extend([_table(["特征线索", "字段", "字符位置", "响应原文", "语言/翻译"], rows), ""])
            lines.extend(["字符位置采用从0开始、右端不含的范围，仅对应本次API字段；以上为词命中观察。", ""])
    if evidence.get("candidate_reviews"):
        rows = []
        for review in evidence["candidate_reviews"]:
            quality = review.get("source_quality") or {}
            rows.append([review["pid"], review["status"], quality.get("date_screen", "未核"),
                         ", ".join(quality.get("issues") or []) or "未观察到显式缺陷；完整性仍待核",
                         review.get("reason", ""), review.get("source_path", "未取文")])
        lines.extend(["## 候选核读与源质量", "", _table(["公开号", "处置", "日期初筛", "源问题", "特征判断/限制", "来源"], rows), ""])
    if evidence.get("candidate_review_queue"):
        lines.extend(["## 尚待处理候选", "", _table(["公开号", "优先级", "状态"], [[row.get("pid", "-"), row.get("priority", "-"), row.get("status", "unknown")] for row in evidence["candidate_review_queue"]]), ""])
    for field in DUAL_SUMMARY_FIELDS:
        if evidence.get(field):
            lines.extend(_section("未绑定导读/建议草稿（附录）：" + field, evidence[field]))
    if evidence.get("technical_analysis"):
        lines.extend(_section("未绑定引用的分析草稿（附录）", evidence["technical_analysis"]))
    if admitted["drafts"]:
        lines.extend(["## 待核验分析草稿（附录）", ""])
        for draft in admitted["drafts"]:
            lines.extend([draft["text"], "", "未准入原因：" + "；".join(draft["issues"]), ""])
    lines.extend(["## 质量闸门", "", "```json", json.dumps(evidence["gate"], ensure_ascii=False, indent=2), "```", "", "## 限制与下一步", ""])
    lines.extend([f"- {item}" for item in evidence["limitations"]])
    lines.extend(["", "## 限定结论", "", bounded_conclusion(evidence["task_type"], evidence["gate"]), ""])
    # 结尾·双建议（先发明人后代理人）
    lines.extend(summary_section(evidence, admitted, "inventor_advice", "给发明人的建议"))
    lines.extend(summary_section(evidence, admitted, "agent_advice", "给代理人的建议"))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="PatSeek可审计报告守卫与Markdown渲染")
    parser.add_argument("evidence", type=Path, help="结构化证据JSON")
    parser.add_argument("--output", type=Path, required=True, help="输出Markdown路径")
    args = parser.parse_args()
    try:
        evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        rendered = render(evidence, args.evidence.parent)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        return 0
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
