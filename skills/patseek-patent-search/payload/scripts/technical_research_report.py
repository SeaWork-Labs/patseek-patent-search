#!/usr/bin/env python3
"""Offline technical-intelligence report; shared search/legal modules are unchanged."""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import re
from datetime import date, timedelta
from pathlib import Path

_spec = importlib.util.spec_from_file_location("research_shared_report", Path(__file__).with_name("report_guard.py"))
_guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_guard)
_admission = _guard._admission
TASK_TYPES = {"research", "technology_research"}
CARD_FIELDS = {"mechanism": "实现机制", "inputs": "输入与前提", "outputs": "输出与作用对象",
               "effects": "效果及证据条件", "constraints": "约束与已知局限"}
PROJECT_FIELDS = {"question": "拟验证问题", "approach": "拟研究方法", "baseline": "对照方案",
                  "variables": "研究变量", "metrics": "评价指标", "validation": "验证方法",
                  "stop_condition": "失败或收敛条件"}
STRONG_ASSERTIONS = ("尚无专利", "专利空白", "首次实现", "首创", "最先进", "影响力最高",
                     "行业领先", "主流技术", "取代了", "全球无人申请", "可自由实施", "保证新颖性")


def claims_hash(evidence):
    return _admission.fingerprint(evidence.get("technical_claims") or [])


def unsupported_assertion(text):
    if _guard._has_guarantee(text):
        return True
    for word in STRONG_ASSERTIONS:
        for match in re.finditer(re.escape(word), text):
            prefix = text[max(0, match.start() - 16):match.start()]
            if not re.search(r"(?:不能|不得|不可|禁止|不应|不代表|不等于|未证明|不足以证明|未形成)(?:认定|声称|断言|构成|保证)?[：:‘\"“]*$", prefix):
                return True
    return False


def text(value):
    """Plain reviewer labels cannot introduce Markdown headings or links."""
    return str(value).replace("\n", " ").replace("\r", " ").replace("<", "&lt;").replace(">", "&gt;").replace("[", "\\[").replace("]", "\\]")


def parse_date(value):
    raw = str(value or "")
    if re.fullmatch(r"[0-9]{8}", raw):
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return date.fromisoformat(raw)


def assess(evidence, base=None):
    """One failed card becomes a pending item, never a reason to fetch more patents."""
    base = Path(base or Path.cwd())
    prepared = copy.deepcopy(evidence)
    block = prepared.pop("technical_intelligence", None)
    state = {"enabled": False, "issues": [], "routes": [], "opportunities": [], "projects": [],
             "recent": [], "milestones": [], "prepared": prepared, "depth": "full", "window": None}
    if block is None:
        return state
    if evidence.get("task_type") not in TASK_TYPES:
        raise ValueError("技术情报配置仅适用于 research/technology_research；其他流程使用原 report_guard")
    def pending(where, reason):
        state["issues"].append({"item": str(where), "reason": reason})
    # Strong sector-wide assertions cannot ride a literal quote into a research
    # report. Preserve indices while shared admission moves those texts to drafts.
    for index, claim in enumerate(prepared.get("technical_claims") or []):
        if isinstance(claim, dict) and isinstance(claim.get("text"), str) and unsupported_assertion(claim["text"]):
            claim["citations"] = []
            pending(f"technical_claims[{index}]", "行业首创/领先/空白等判断超出局部专利原文证据")
    # Shared banned-phrase validation must not turn a downgraded draft into a
    # whole-report failure; keep that draft out of its assertion fields.
    withheld = []
    for index, claim in enumerate(prepared.get("technical_claims") or []):
        if isinstance(claim, dict) and _guard._has_guarantee(claim.get("text", "")):
            withheld.append(index)
            claim["text"] = "该分析包含超出当前证据的保证性表述，已保留为待核项。"
    state["withheld_claims"] = withheld
    if not isinstance(block, dict) or type(block.get("schema_version")) is not int or block.get("schema_version") != 1:
        pending("technical_intelligence", "缺少或不支持 schema_version=1，继续交付原报告")
        return state
    if block.get("scope_sha256") != _admission.scope_hash(evidence) or block.get("claims_sha256") != claims_hash(evidence):
        pending("technical_intelligence", "范围、截止日、分支或分析索引已改变；情报卡片待重新绑定")
        return state
    if not isinstance(block.get("depth", "full"), str) or block.get("depth", "full") not in {"micro", "full"}:
        pending("depth", "仅支持 micro/full，情报卡片待核")
        return state
    state.update(enabled=True, depth=block.get("depth", "full"))
    admitted = _admission.assess(prepared, base)
    accepted = {row["claim_index"]: row for row in admitted["claims"]}
    rows = {(row["pid"], row["branch_id"]): row for row in admitted["rows"]}
    state["admitted"] = admitted
    branches = {b["id"]: b.get("text") or b["id"] for b in prepared.get("report_branches", [{"id": "main", "text": "当前任务"}])}
    features = {f["id"]: f.get("text") or f["id"] for f in prepared.get("features", [])}
    searches = {s["id"]: s for s in prepared.get("searches", [])}

    def sequence(value, where):
        if not isinstance(value, list):
            pending(where, "须为列表，已跳过该部分")
            return []
        return value

    def references(indices, branch_ids, where):
        if not isinstance(indices, list) or not indices:
            pending(where, "缺少原始 technical_claims 索引")
            return None
        result = []
        for index in indices:
            row = accepted.get(index) if type(index) is int else None
            if not row or any(ref["branch_id"] not in branch_ids for ref in row["citations"]):
                pending(where, "引用未准入、索引错误或属于另一分支")
                return None
            if index not in [r["claim_index"] for r in result]:
                result.append(row)
        return result

    docs = {}
    def document(row):
        key = (row["source_path"], row["pid"])
        if key not in docs:
            docs[key] = _admission.source_document(Path(row["source_path"]), row["pid"])
        return docs[key]

    def representatives(branch_id, limit, selected_features, cited_pids):
        # Greedy coverage of read features, not patent value/importance scoring.
        candidates = [row for row in rows.values() if row["branch_id"] == branch_id and row["pid"] in cited_pids]
        covered, chosen = set(), []
        while candidates and len(chosen) < limit:
            candidates.sort(key=lambda row: (-len((set(row["features"]) & selected_features) - covered),
                                             {"main": 0, "alternative": 1, "component": 2}[row["role"]], row["pid"]))
            row = candidates.pop(0)
            if not set(row["features"]) & selected_features:
                continue
            covered.update(set(row["features"]) & selected_features)
            doc = document(row)
            chosen.append({**row, "title": doc.get("title") or "题名未提供", "pubdate": doc.get("pubdate"),
                           "selection": "已核读特征覆盖样本；不是重要性或影响力排名"})
        return chosen

    routes = sequence(block.get("routes", []), "routes")
    seen = set()
    duplicates = {r.get("branch_id") for r in routes if isinstance(r, dict) and isinstance(r.get("branch_id"), str) and sum(isinstance(v, dict) and v.get("branch_id") == r.get("branch_id") for v in routes) > 1}
    for position, route in enumerate(routes):
        where = f"routes[{position}]"
        if not isinstance(route, dict):
            pending(where, "路线须为对象")
            continue
        branch = route.get("branch_id")
        if not isinstance(branch, str) or branch not in branches or branch in duplicates:
            pending(where, "分支未注册或重复；不能任意移动文献角色")
            continue
        question = route.get("question")
        if not isinstance(question, str) or not question.strip() or unsupported_assertion(question):
            pending(where, "须提供范围内的研究问题，不能以空白/领先断言代替")
            continue
        fields = route.get("claim_indices")
        if not isinstance(fields, dict) or not fields or set(fields) - set(CARD_FIELDS):
            pending(where, "claim_indices 须按机制/输入/输出/效果/约束列原始索引")
            continue
        facts = {}
        for name, indices in fields.items():
            refs = references(indices, {branch}, where + "." + name)
            if refs:
                facts[name] = refs
        if not facts:
            pending(where, "没有当前分支已准入的分析，保留为未覆盖方向")
            continue
        limit = route.get("representative_limit", 2)
        if type(limit) is not int or not 1 <= limit <= 10:
            pending(where, "representative_limit 须为1–10，使用默认2")
            limit = 2
        supported = {f for claims in facts.values() for claim in claims for ref in claim["citations"] for f in ref["feature_ids"]}
        state["routes"].append({"branch_id": branch, "name": branches[branch], "question": question,
                                "facts": facts, "representatives": representatives(branch, limit, supported, {ref["pid"] for claims in facts.values() for claim in claims for ref in claim["citations"]})})
        seen.add(branch)
    state["uncovered_branches"] = [name for branch, name in branches.items() if branch not in seen]
    try:
        end = parse_date(prepared["as_of"])
        start = parse_date(block.get("recent_since")) if block.get("recent_since") else end - timedelta(days=365)
        if start > end:
            raise ValueError("recent_since 晚于截止日")
        state["window"] = {"start": start.isoformat(), "end": end.isoformat()}
        unique = {}
        for row in rows.values():
            doc = document(row)
            published = parse_date(doc.get("pubdate"))
            if start <= published <= end:
                candidate = unique.setdefault(row["pid"], {"pid": row["pid"], "title": doc.get("title") or "题名未提供",
                    "pubdate": published.isoformat(), "branch_ids": [], "limitations": []})
                candidate["branch_ids"].append(row["branch_id"])
                candidate["limitations"].append(row["limitation"])
        state["recent"] = sorted(unique.values(), key=lambda row: (row["pubdate"], row["pid"]), reverse=True)
    except (ValueError, TypeError, OSError, KeyError):
        pending("recent", "近期窗口或来源日期不可核验，其他分析继续")

    time_basis = block.get("time_basis", "pubdate")
    if not isinstance(time_basis, str) or time_basis not in {"pubdate", "appdate"}:
        pending("time_basis", "时间观察仅支持单一公开日/申请日口径，不混用")
    else:
        milestone_keys = set()
        for position, item in enumerate(sequence(block.get("milestones", []), "milestones")):
            where = f"milestones[{position}]"
            if not isinstance(item, dict) or not isinstance(item.get("branch_id"), str) or item["branch_id"] not in branches:
                pending(where, "时间观察须绑定已注册分支")
                continue
            basis = references([item.get("claim_index")], {item["branch_id"]}, where)
            pid = item.get("pid")
            if not basis or not isinstance(pid, str) or pid not in {r["pid"] for r in basis[0]["citations"]}:
                pending(where, "时间观察公开号不属于该结论的当前引用")
                continue
            try:
                value = parse_date(document(rows[(pid, item["branch_id"])])[time_basis])
            except (OSError, ValueError, KeyError, TypeError):
                pending(where, "来源未提供可核验的时间字段")
                continue
            key = (pid, item["branch_id"], item["claim_index"])
            if key not in milestone_keys:
                state["milestones"].append({"pid": pid, "date": value.isoformat(), "basis": time_basis,
                                            "branch": branches[item["branch_id"]], "claims": basis})
                milestone_keys.add(key)
        state["milestones"].sort(key=lambda r: (r["date"], r["pid"]))

    opportunities = sequence(block.get("opportunities", []), "opportunities")
    opportunity_ids = set()
    for position, item in enumerate(opportunities):
        where = f"opportunities[{position}]"
        if not isinstance(item, dict):
            pending(where, "研究假设须为对象")
            continue
        ids = item.get("branch_ids")
        feature_ids = item.get("feature_ids")
        question = item.get("question")
        identity = item.get("id")
        if (not isinstance(identity, str) or not identity or identity in opportunity_ids or
            not isinstance(ids, list) or not ids or any(not isinstance(v, str) or v not in branches for v in ids) or
            not isinstance(feature_ids, list) or not feature_ids or any(not isinstance(v, str) or v not in features for v in feature_ids) or
            not isinstance(question, str) or not question.strip().endswith(("?", "？")) or unsupported_assertion(question)):
            pending(where, "缺少唯一ID、有效分支/特征或待验证问题；不接受空白断言")
            continue
        basis = references(item.get("basis_claim_indices"), set(ids), where)
        if not basis:
            continue
        counter_indices = item.get("counter_claim_indices", [])
        if not isinstance(counter_indices, list):
            pending(where, "反向线索索引须为列表")
            continue
        counter = references(counter_indices, set(ids), where + ".counter") if counter_indices else []
        if counter is None:
            continue
        search_ids = item.get("counter_search_ids", [])
        if not isinstance(search_ids, list) or any(not isinstance(v, str) or v not in searches for v in search_ids):
            pending(where, "反向检索ID未绑定当前搜索记录")
            continue
        status = "存在相关反向线索，须核读是否解决拟研究问题" if counter else "待验证研究假设；不是专利空白或可专利性结论"
        state["opportunities"].append({"id": identity, "question": question, "features": [features[v] for v in feature_ids],
                                      "basis": basis, "counter": counter, "search_ids": search_ids, "status": status,
                                      "search_notes": [{"id": value, "status": searches[value].get("status", "succeeded"), "source": searches[value].get("source", "未说明"), "total": searches[value].get("total")} for value in search_ids]})
        opportunity_ids.add(identity)
    project_ids = set()
    for position, item in enumerate(sequence(block.get("projects", []), "projects")):
        where = f"projects[{position}]"
        if not isinstance(item, dict):
            pending(where, "研究课题须为对象")
            continue
        identity = item.get("id")
        title = item.get("title")
        if (not isinstance(identity, str) or not identity or identity in project_ids or not isinstance(item.get("opportunity_id"), str) or item["opportunity_id"] not in opportunity_ids or
            not isinstance(title, str) or not title.strip() or unsupported_assertion(title) or
            any(not isinstance(item.get(key), str) or not item[key].strip() or unsupported_assertion(item[key]) for key in PROJECT_FIELDS)):
            pending(where, "课题须绑定有效假设并包含问题、方法、对照、变量、指标、验证和收敛条件")
            continue
        state["projects"].append({key: item[key] for key in ("id", "title", "opportunity_id", *PROJECT_FIELDS)})
        project_ids.add(identity)
    return state


def claim_lines(claims):
    lines = []
    for claim in claims:
        refs = "；".join(f"[{ref['pid']}](https://xinxin.chat/patent?pid={ref['pid']})（{text(ref['limitation'])}）" for ref in claim["citations"])
        lines.append(text(claim["text"]) + " " + refs)
    return "\n\n".join(lines)


def intelligence_sections(state):
    if not state["enabled"]:
        return ""
    lines = ["## 技术情报分析", "", "以下依据已核读的代表文献组织；不代表全库覆盖、成熟度排名或技术继承关系。", ""]
    comparison = []
    for route in state["routes"]:
        cells = [route["name"]]
        for key in ("mechanism", "effects", "constraints"):
            cells.append(" / ".join(text(c["text"]) + "（" + ", ".join(ref["pid"] for ref in c["citations"]) + "）" for c in route["facts"].get(key, [])) or "该项尚未核读")
        comparison.append(cells)
    if comparison:
        lines.extend([_guard._table(["技术方向", "实现机制", "已核读效果及条件", "约束与局限"], comparison), "",
                      "这是当前证据的定性对照，未提供可比实验或全池统计，不据此排名。", ""])
    for route in state["routes"]:
        lines.extend([f"### {text(route['name'])}", "", "研究问题：" + text(route["question"]), ""])
        for name, label in CARD_FIELDS.items():
            lines.extend([f"**{label}**", "", claim_lines(route["facts"][name]) if name in route["facts"] else "当前证据未核读该项；不据缺失推定方案没有该能力。", ""])
        rows = [[f"[{r['pid']}](https://xinxin.chat/patent?pid={r['pid']})", r["title"], r["pubdate"], r["role"], r["selection"], r["limitation"]] for r in route["representatives"]]
        lines.extend(["**代表阅读文献**", "", _guard._table(["文献", "名称", "公开日", "引用角色", "入选依据", "能力边界"], rows), ""])
    if state["uncovered_branches"]:
        lines.extend(["尚未形成路线卡片的方向：" + "、".join(text(v) for v in state["uncovered_branches"]) + "；保留为补检问题。", ""])
    if state["depth"] == "full":
        lines.extend(["## 带日期的技术观察", "", "节点日期来自当前文献字段；时间先后不证明技术首创、继承、替代或全领域阶段。", ""])
        for item in state["milestones"]:
            lines.extend([f"**{item['date']} · {text(item['branch'])} · {'公开日' if item['basis'] == 'pubdate' else '申请日'}**", "", claim_lines(item["claims"]), ""])
        if not state["milestones"]:
            lines.extend(["尚未绑定历史时间观察；补充历史分区检索和代表文献后再讨论技术演进。", ""])
        lines.extend(["## 本次已核读集合中的近期文献", ""])
        if state["window"]:
            lines.extend([f"窗口：{state['window']['start']} 至 {state['window']['end']}，按公开日降序；PID去重。未完成全库按时间检索与同族归一化，不能称为全库最新或新增发明数量。", ""])
        rows = [[f"[{r['pid']}](https://xinxin.chat/patent?pid={r['pid']})", r["title"], r["pubdate"], ", ".join(r["branch_ids"]), "；".join(r["limitations"])] for r in state["recent"]]
        lines.extend([_guard._table(["文献", "名称", "公开日", "核读分支", "引用边界"], rows) if rows else "当前核读集合在该窗口未形成可展示样本；不表示没有近期申请。", ""])
    lines.extend(["## 研究假设与反向线索", ""])
    for item in state["opportunities"]:
        lines.extend([f"### {text(item['id'])}", "", text(item["status"]), "", "拟研究问题：" + text(item["question"]), "",
                      "当前特征：" + "、".join(text(v) for v in item["features"]), "", "已核读依据：", "", claim_lines(item["basis"]), ""])
        if item["counter"]:
            lines.extend(["相关反向线索（不自动等同完整组合披露）：", "", claim_lines(item["counter"]), ""])
        for search in item["search_notes"]:
            label = "请求失败，不能作为0条" if search["status"] == "failed" else "计数未核" if search["status"] == "unverified" else "仅排序样本，不能证明缺口" if "semantic" in str(search["source"]) else "零结果，不能证明空白" if search["total"] == 0 else "检索记录仍须结合核读与边界验证"
            lines.extend([text(search["id"]) + "：" + label + "。", ""])
        lines.extend(["反向检索记录：" + ("、".join(text(v) for v in item["search_ids"]) if item["search_ids"] else "尚未绑定；优先补检，不能由未见推断空白。"), ""])
    if not state["opportunities"]:
        lines.extend(["尚未形成绑定证据的研究假设，继续交付已核读路线。", ""])
    lines.extend(["## 建议研究课题", "", "以下为研发建议，尚未经实验或可专利性核验；不是所引专利已实施或已验证的方案。", ""])
    for item in state["projects"]:
        lines.extend([f"### {text(item['title'])}", "", "依据假设：" + text(item["opportunity_id"]), "",
                      _guard._table(["项目", "拟开展内容"], [[label, item[key]] for key, label in PROJECT_FIELDS.items()]), ""])
    if not state["projects"]:
        lines.extend(["课题信息尚不完整；补充对照、评价指标和失败条件后再形成研究卡片。", ""])
    return "\n".join(lines)


def render(evidence, base=None):
    state = assess(evidence, base)
    # Missing new block is byte-for-byte compatible with the original renderer.
    report = _guard.render(state["prepared"], base)
    sections = intelligence_sections(state)
    if sections:
        marker = "## 特征或实施要素\n"
        report = report.replace(marker, sections + "\n" + marker, 1)
    if state["issues"]:
        pending = _guard._table(["部分", "待核原因"], [[r["item"], r["reason"]] for r in state["issues"]])
        report += "\n\n## 技术情报待核项\n\n" + pending + "\n"
    return report


def main():
    parser = argparse.ArgumentParser(description="技术调研独立报告入口：本地核验、无需API/模型调用")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        report = render(evidence, args.evidence.parent)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
