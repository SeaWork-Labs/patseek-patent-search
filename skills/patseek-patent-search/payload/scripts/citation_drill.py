#!/usr/bin/env python3
"""Two-level citation drill-down over PatSeek ``enrichment.relationships``.

Why this exists
---------------
Drilling a good Y document through its family and two layers of citations is one
of the highest-yield ways to find comparison documents, IPC classes and English
keyword pivots. Measured 2026-09-06 on CN106596619A: 1 seed -> 48 documents for
11 detail calls (~4.4 docs per credit), with 42% of the second layer being
non-Chinese versus 10% in the first layer.

But the raw ``relationships`` payload carries four traps that produce *wrong
legal conclusions* if consumed naively. This script enforces all four.

Guard rail 1 -- ``publication_date`` is NOT the publication date
    Verified on 9 samples: it is the filing date, or the priority date when one
    exists. Zero of nine matched the real publication date. Using it to decide
    "published before the critical date" turns a conflicting application (prior
    filing, later publication -> novelty only) into apparent prior art (novelty
    AND inventive step). Every date emitted here is therefore tagged
    ``date_basis="api_earliest_unverified"`` and must be re-checked with a
    per-PID detail call before any eligibility conclusion.

Guard rail 2 -- truncation is self-checkable for ``cited_by`` only
    ``coverage == "partial"`` <=> ``returned_count < reported_family_cited_count``
    (13/13 samples). The ``citations`` block has no reported count, so its
    coverage stays "unknown" and must never be described as exhaustive.

Guard rail 3 -- actual responses determine coverage
    Historical JP/TW gaps must not block successful current responses. All
    missing records are retained as unresolved leads.

Guard rail 4 -- fallback versions are navigation leads
    Family fallback records the requested and resolved publications separately;
    it never establishes that application and grant texts are equivalent.

Usage
-----
    python3 citation_drill.py --pid CN106596619A --depth 2 --out drill.json
    python3 citation_drill.py --pid US10162396B2 --market world --max-per-level 12
    python3 citation_drill.py --pid CN209310489U --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import re
import sys
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime, date as calendar_date
from pathlib import Path

BASE_URL = os.environ.get("PATSEEK_BASE_URL", "https://patseek.cn/v1")
DEFAULT_KEY_PATHS = (
    Path.home() / ".workbuddy" / ".patseek_key",
    Path.home() / ".patseek_key",
)

# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------
def load_api_key() -> str:
    key = os.environ.get("PATSEEK_API_KEY", "").strip()
    if key:
        return key
    for path in DEFAULT_KEY_PATHS:
        if path.exists():
            candidate = path.read_text(encoding="utf-8").strip()
            if candidate:
                return candidate
    raise SystemExit(
        "No PatSeek API key found. Set PATSEEK_API_KEY or create "
        "~/.workbuddy/.patseek_key."
    )


def market_for(pid: str) -> str:
    """China publications live in the cn market, everything else in world."""
    return "cn" if pid.upper().startswith("CN") else "world"


class Client:
    """Minimal PatSeek detail client with spacing, caching and cost tracking."""

    def __init__(self, api_key: str, min_interval: float = 3.1, enrich: bool = True,
                 max_credits: int | None = None):
        self.api_key = api_key
        self.min_interval = min_interval
        self.enrich = enrich
        # Every enrichment=true detail call costs exactly 1 credit, so a credit
        # ceiling is also a call ceiling for this script.
        self.max_credits = max_credits
        self._last_call = 0.0
        self.calls = 0
        self.credits = 0
        self.cache: dict[str, dict] = {}
        # Match the main client's CA trust without disabling certificate checks.
        ca_file = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
        if not ca_file:
            try:
                import certifi
                ca_file = certifi.where()
            except ImportError:
                pass
        self.ssl_context = ssl.create_default_context(cafile=ca_file)
        self.stop_reason = None
        self.unknown_cost_calls = 0

    def budget_exhausted(self) -> bool:
        return bool(self.stop_reason) or (self.max_credits is not None and self.credits >= self.max_credits)

    def _throttle(self) -> None:
        delta = time.monotonic() - self._last_call
        if delta < self.min_interval:
            time.sleep(self.min_interval - delta)
        self._last_call = time.monotonic()

    def detail(self, pid: str, market: str | None = None) -> dict:
        market = market or market_for(pid)
        key = f"{market}:{pid}"
        if key in self.cache:
            return self.cache[key]
        if self.budget_exhausted():
            # Return a distinct sentinel so callers can stop cleanly instead of
            # treating "no data" as "document has no citations".
            return {
                "pid": pid, "market": market, "ok": False,
                "status": 200, "reason": self.stop_reason or "budget_cap",
            }

        url = f"{BASE_URL}/patent/{pid}?" + urllib.parse.urlencode(
            {"market": market, "include_enrichment": "true" if self.enrich else "false", "include_description": "true"}
        )
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
                "User-Agent": "patseek-citation-drill/1.1",
                "Idempotency-Key": str(uuid.uuid4()),
            },
        )
        self._throttle()
        self.calls += 1
        result: dict = {"pid": pid, "market": market, "ok": False}
        try:
            with urllib.request.urlopen(request, timeout=60, context=self.ssl_context) as response:
                payload = json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            result.update(status=exc.code, reason="http_error", detail=str(exc)[:200])
            if exc.code in {401, 402, 403}:
                self.stop_reason = "access_denied"
            elif exc.code >= 500:
                self.stop_reason = "cost_unresolved"
                self.unknown_cost_calls += 1
            self.cache[key] = result
            return result
        except Exception as exc:  # noqa: BLE001 - network layer is best-effort
            result.update(status=-1, reason="network_error", detail=str(exc)[:200])
            self.stop_reason = "cost_unresolved"
            self.unknown_cost_calls += 1
            self.cache[key] = result
            return result

        fee = payload.get("credits_charged") if isinstance(payload, dict) else None
        if type(fee) is not int or fee < 0:
            self.stop_reason = "cost_unresolved"
            self.unknown_cost_calls += 1
            result.update(status=200, reason="cost_unresolved")
            self.cache[key] = result
            return result
        self.credits += fee
        patent_list = payload.get("patent_list") or []
        if not isinstance(patent_list, list):
            result.update(status=200, reason="invalid_payload")
            self.cache[key] = result
            return result
        if not patent_list:
            # HTTP 200 with an empty list is a SILENT miss, not "no such document".
            result.update(status=200, ok=False, reason="http200_empty")
            self.cache[key] = result
            return result

        matches = [d for d in patent_list if isinstance(d, dict) and str(d.get("pid", "")).upper() == pid.upper()]
        if not matches and len(patent_list) == 1 and isinstance(patent_list[0], dict):
            resolved = str(patent_list[0].get("pid", "")).upper()
            # A kind-less publication query may resolve to one explicit version.
            if re.sub(r"[ABU][0-9]*$", "", resolved) == pid.upper():
                matches = patent_list
        if len(matches) != 1:
            result.update(status=200, reason="identity_mismatch")
            self.cache[key] = result
            return result
        patent = matches[0]
        enrichment = patent.get("enrichment") or {}
        relationships = enrichment.get("relationships")
        result.update(
            status=200,
            ok=True,
            pid=patent["pid"],
            requested_pid=pid,
            resolved_pid=patent["pid"],
            same_version=pid.upper() == str(patent["pid"]).upper(),
            title=patent.get("title"),
            appdate=_date(patent.get("appdate")),
            pubdate=_date(patent.get("pubdate")),
            priority_date=_date(enrichment.get("priority_date")),
            ipc=patent.get("ipcs") or patent.get("ipc") or patent.get("ipc_main") or None,
            applicant=patent.get("applicant") or patent.get("assignee") or None,
            relationships_state=_relationships_state(relationships),
            relationships=relationships or {},
        )
        self.cache[key] = result
        self.cache[f"{market}:{patent['pid']}"] = result
        return result


def _date(value: object) -> str | None:
    if not value:
        return None
    raw = str(value)
    if re.fullmatch(r"[0-9]{8}", raw):
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return raw[:10]


def _relationships_state(relationships: object) -> str:
    """Distinguish the three different kinds of 'empty'."""
    if relationships is None:
        return "missing"
    if not relationships:
        return "empty_object"
    return "present"


# --------------------------------------------------------------------------
# relationships helpers
# --------------------------------------------------------------------------
def block_items(relationships: dict, name: str) -> list[dict]:
    block = relationships.get(name) or {}
    return list(block.get("items") or [])


def block_meta(relationships: dict, name: str) -> dict:
    """Return count/coverage metadata plus a resolved truncation verdict."""
    block = relationships.get(name) or {}
    returned = block.get("returned_count")
    reported = block.get("reported_family_cited_count")
    coverage = block.get("coverage")
    if returned is None:
        returned = len(block.get("items") or [])
    if reported is not None and returned < reported:
        truncated, basis = True, "returned_lt_reported"
    elif coverage == "partial":
        truncated, basis = True, "coverage_partial"
    elif reported is not None:
        truncated, basis = False, "returned_eq_reported"
    else:
        # No reported count -> cannot prove completeness (the citations case).
        truncated, basis = None, "unknown_no_reported_count"
    return {
        "returned_count": returned,
        "reported_family_cited_count": reported,
        "coverage": coverage,
        "truncated": truncated,
        "truncation_basis": basis,
    }


def country_of(pid: str) -> str:
    return "".join(ch for ch in pid[:2] if ch.isalpha()).upper() or "??"


def unfollowable_reason(pid: str, record: dict) -> str | None:
    """Classify why a document cannot be drilled further."""
    if record.get("reason") in {"identity_mismatch", "access_denied", "cost_unresolved", "invalid_payload"}:
        return record["reason"]
    if record.get("status") != 200:
        return f"http_{record.get('status')}"
    if record.get("reason") == "http200_empty":
        return "http200_empty_silent_miss"
    if record.get("reason") == "budget_cap":
        return "budget_cap"
    if record.get("relationships_state") == "missing":
        return "relationships_missing"
    if record.get("relationships_state") == "empty_object":
        return "relationships_empty_object"
    return None


UNFOLLOWABLE_ACTIONS = {
    "jp_legacy_kind_code": "改用 Google Patents / Espacenet 按号核引证",
    "country_not_indexed": "改用 Google Patents 等外部源按号核引证",
    "http200_empty_silent_miss": "换 market 或去掉种类码重试；仍空则转外部源",
    "relationships_missing": "增强源未返回引证，转外部源补齐",
    "relationships_empty_object": "增强源已返回但无引证数据，转外部源补齐",
    "budget_cap": "本脚本积分上限已达，未跟进；追加预算后可重跑；跨进程重跑须重新核算费用",
}


def resolve_family_id(client: Client, document_id: str) -> tuple[str | None, str | None]:
    """Turn ``patent/CN108733178B/en`` into a queryable PID.

    Fallback order: as-is -> strip kind code -> force ``A`` for CN.
    Actual API responses determine coverage; fallback versions are navigation leads only.
    """
    raw = document_id.split("/")[1] if "/" in document_id else document_id
    candidates = [raw]
    base = raw[:-1] if raw and raw[-1] in "ABU" else raw
    if base != raw:
        candidates.append(base)
    if raw.upper().startswith("CN"):
        candidates.append(base + "A")
    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        record = client.detail(candidate, market_for(candidate))
        if record.get("ok"):
            resolved = record.get("resolved_pid", candidate)
            record["family_resolution"] = {"requested_pid": raw, "resolved_pid": resolved, "same_version": raw == resolved}
            return resolved, market_for(resolved)
        if record.get("reason") != "http200_empty":
            break
    return None, None


# --------------------------------------------------------------------------
# drill-down
# --------------------------------------------------------------------------
class Drill:
    def __init__(self, client: Client, key_date: str | None = None):
        self.client = client
        self.key_date = key_date
        self.nodes: dict[str, dict] = {}
        self.unfollowable: list[dict] = []
        self.truncation: list[dict] = []
        self.family_report: dict = {}
        self.budget_stopped_at: str | None = None

    def _register(self, pid: str, level: int, via: list[str], date: str | None,
                  title: str | None, record: dict | None = None) -> None:
        node = self.nodes.get(pid)
        if node is None:
            node = {
                "pid": pid,
                "market": market_for(pid),
                "country": country_of(pid),
                "title": title,
                "api_earliest_date": date,
                # Guard rail 1: never treat api_earliest_date as a publication date.
                "date_basis": "api_earliest_unverified",
                "date_verified": False,
                "appdate": None,
                "pubdate": None,
                "priority_date": None,
                "ipc": None,
                "applicant": None,
                "level": level,
                "via": [],
                "citations_count": None,
                "cited_by_count": None,
                "followable": None,
            }
            self.nodes[pid] = node
        node["level"] = min(node["level"], level)
        for source in via:
            if source not in node["via"]:
                node["via"].append(source)
        if date and not node["api_earliest_date"]:
            node["api_earliest_date"] = date
        if title and not node["title"]:
            node["title"] = title
        if record and record.get("ok"):
            node["appdate"] = record.get("appdate")
            node["pubdate"] = record.get("pubdate")
            node["priority_date"] = record.get("priority_date")
            node["ipc"] = record.get("ipc")
            node["applicant"] = record.get("applicant")
            try:
                publication = calendar_date.fromisoformat(record.get("pubdate") or "")
                filing = calendar_date.fromisoformat(record["appdate"]) if record.get("appdate") else None
                node["date_verified"] = filing is None or filing <= publication
            except ValueError:
                node["date_verified"] = False
            rel = record.get("relationships") or {}
            node["citations_count"] = len(block_items(rel, "citations"))
            node["cited_by_count"] = len(block_items(rel, "cited_by"))
            node["followable"] = True
            for name in ("citations", "cited_by"):
                meta = block_meta(rel, name)
                if meta["truncated"]:
                    self.truncation.append({"pid": pid, "block": name, **meta})

    def _harvest(self, pid: str, record: dict, level: int, seen_level: set[str]) -> list[str]:
        rel = record.get("relationships") or {}
        found: list[str] = []
        for item in block_items(rel, "citations"):
            child = item.get("source_identifier")
            if not child:
                continue
            found.append(child)
            if child not in seen_level:
                seen_level.add(child)
                self._register(
                    child,
                    level,
                    [pid],
                    _date(item.get("publication_date")),
                    item.get("title"),
                )
        return found

    def _note_budget_stop(self, pending: str) -> None:
        self.unfollowable.append(
            {
                "pid": pending,
                "level": 1,
                "reason": self.client.stop_reason or "budget_cap",
                "action": "停止新增请求，保留当前结果；核验访问状态或未知费用后续作" if self.client.stop_reason else UNFOLLOWABLE_ACTIONS["budget_cap"],
            }
        )
        self.budget_stopped_at = pending

    def run(self, seed: str, market: str | None, depth: int, with_family: bool,
            max_per_level: int) -> dict:
        root = self.client.detail(seed, market)
        root_pid = root.get("pid", seed)
        if not root.get("ok"):
            reason = unfollowable_reason(root_pid, root) or "unknown"
            self.unfollowable.append(
                {"pid": root_pid, "level": 0, "reason": reason,
                 "action": UNFOLLOWABLE_ACTIONS.get(reason, "人工核查")}
            )
            return self._result(root_pid, depth)

        self._register(root_pid, 0, [], None, root.get("title"), root)
        rel = root.get("relationships") or {}

        # ---- family merge -------------------------------------------------
        family_ids: list[str] = []
        if with_family:
            members = block_items(rel, "family_members")
            root_citations = {c["source_identifier"] for c in block_items(rel, "citations") if c.get("source_identifier")}
            union = set(root_citations)
            resolved, no_data, unresolvable = [], [], []
            resolutions = []
            for member in members:
                if self.client.budget_exhausted():
                    self._note_budget_stop(member.get("document_id") or "family")
                    break
                document_id = member.get("document_id") or ""
                if not document_id:
                    continue
                member_pid, member_market = resolve_family_id(self.client, document_id)
                if not member_pid:
                    unresolvable.append(document_id)
                    continue
                resolved.append(member_pid)
                member_record = self.client.detail(member_pid, member_market)
                resolutions.append(member_record.get("family_resolution", {"requested_pid": document_id, "resolved_pid": member_pid}))
                member_rel = member_record.get("relationships") or {}
                if member_record.get("relationships_state") != "present":
                    no_data.append(member_pid)
                    continue
                union |= {
                    c["source_identifier"]
                    for c in block_items(member_rel, "citations")
                    if c.get("source_identifier")
                }
            self.family_report = {
                "document_ids": [m.get("document_id") for m in members],
                "resolved": resolved,
                "version_resolutions": resolutions,
                "unresolvable": unresolvable,
                "members_without_relationship_data": no_data,
                "root_citations": len(root_citations),
                "union": len(union),
                "increment": len(union) - len(root_citations),
                "increment_pct": (
                    round(100 * (len(union) - len(root_citations)) / len(root_citations), 1)
                    if root_citations else None
                ),
                "note": (
                    "同族合并增量不稳定：实测 0%~+60%。"
                    "'members_without_relationship_data' 表示接口无数据，不等于该同族没有引证。"
                ),
            }
            family_ids = sorted(union)

        # ---- level 1 ------------------------------------------------------
        seen_level1: set[str] = {root_pid}
        if with_family and family_ids:
            for child in family_ids:
                if child not in seen_level1:
                    seen_level1.add(child)
            # family ids were harvested without parent metadata; re-register
            for child in family_ids:
                self._register(child, 1, [root_pid], None, None)
        else:
            for item in block_items(rel, "citations"):
                child = item.get("source_identifier")
                if not child or child in seen_level1:
                    continue
                seen_level1.add(child)
                self._register(child, 1, [root_pid], _date(item.get("publication_date")),
                               item.get("title"))
        level1 = [p for p in seen_level1 if p != root_pid]

        # ---- level 2 ------------------------------------------------------
        level2: list[str] = []
        if depth >= 2:
            targets = level1[:max_per_level]
            seen_level2: set[str] = set()
            for target in targets:
                if self.client.budget_exhausted():
                    self._note_budget_stop(target)
                    break
                record = self.client.detail(target, market_for(target))
                reason = unfollowable_reason(target, record)
                if reason:
                    self.unfollowable.append(
                        {"pid": target, "level": 1, "reason": reason,
                         "action": UNFOLLOWABLE_ACTIONS.get(reason, "人工核查")}
                    )
                    continue
                self._register(target, 1, [], None, None, record)
                for child in self._harvest(target, record, 2, seen_level2):
                    if child != root_pid and child not in seen_level1:
                        level2.append(child)
            level2 = sorted(set(level2))
        return self._result(root_pid, depth)

    def _result(self, seed: str, depth: int) -> dict:
        nodes = list(self.nodes.values())
        unverified = [n for n in nodes if not n["date_verified"] and n["api_earliest_date"]]
        countries = Counter(n["country"] for n in nodes)
        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "seed": seed,
            "depth": depth,
            "calls": self.client.calls,
            "credits_charged": self.client.credits,
            "stop_reason": self.client.stop_reason,
            "unknown_cost_calls": self.client.unknown_cost_calls,
            "cost_note": "以响应 credits_charged 为准；未知费用单列且停止新增请求，不自动重试",
            "totals": {
                "nodes": len(nodes),
                "level0": sum(1 for n in nodes if n["level"] == 0),
                "level1": sum(1 for n in nodes if n["level"] == 1),
                "level2": sum(1 for n in nodes if n["level"] == 2),
            },
            "country_distribution": dict(countries.most_common()),
            "foreign_ratio_pct": round(
                100 * sum(v for k, v in countries.items() if k != "CN") / len(nodes), 1
            ) if nodes else 0.0,
            "family_merge": self.family_report,
            "budget": {
                "max_credits": self.client.max_credits,
                "credits_used": self.client.credits,
                "stopped_early": bool(self.client.stop_reason) or self.budget_stopped_at is not None,
                "stopped_at": self.budget_stopped_at or (seed if self.client.stop_reason else None),
                "reconcile": (
                    f"scripts/cost_guard.py record --credits {self.client.credits} "
                    "--note 'citation_drill 直连消耗'"
                ),
            },
            "nodes": nodes,
            "unfollowable": self.unfollowable,
            "truncation_flags": self.truncation,
            "date_warning": {
                "unverified_count": len(unverified),
                "basis": "api_earliest_unverified",
                "rule": (
                    "relationships 里的 publication_date 实为申请日或优先权日（9/9 样本 0 命中公开日）。"
                    "只能用于排序粗筛；判日期适格性前必须逐篇取详情，"
                    "用 pubdate 判现有技术、用 appdate 判抵触申请。"
                ),
                "unverified_pids": [n["pid"] for n in unverified][:200],
            },
            "next_actions": self._next_actions(),
        }

    def _next_actions(self) -> list[str]:
        actions: list[str] = []
        if self.unfollowable:
            by_reason = Counter(u["reason"] for u in self.unfollowable)
            detail = "、".join(f"{k}×{v}" for k, v in by_reason.most_common())
            actions.append(f"{len(self.unfollowable)} 篇接口不可跟进（{detail}），保留未核清单；访问失败须更新Key/积分，未知费用先核账，不自动转外部检索。")
        if self.truncation:
            actions.append(
                f"{len(self.truncation)} 处引证/被引列表被截断，报告中须标注『未覆盖部分未核查』，不得表述为已穷尽。"
            )
        unverified = [n for n in self.nodes.values() if not n["date_verified"]]
        if unverified:
            actions.append(
                f"{len(unverified)} 篇日期未经核验，进入强相关候选前须逐篇取详情取 pubdate/appdate。"
            )
        family = self.family_report
        if family and family.get("members_without_relationship_data"):
            actions.append(
                "同族成员中有接口无数据的情况，该同族的引证覆盖不完整，须在报告中标注。"
            )
        if self.client.stop_reason:
            actions.append(f"已停止新增请求：{self.client.stop_reason}；已有结果可交付阶段材料。")
        elif self.budget_stopped_at:
            actions.append(
                f"积分上限 {self.client.max_credits} 分已用尽，停在 {self.budget_stopped_at}；"
                "剩余节点未跟进，追加预算后重跑须重新核算费用（缓存仅在当前进程有效）。"
            )
        actions.append(
            "本接口不返回 X/Y/A 引证类别；需要证据等级时走 EPO register 或 CN 授权公告 PDF (56) 栏。"
        )
        actions.append(
            f"本脚本直连 API、不经过 patseek_client，消耗不被自动记账；请执行 "
            f"cost_guard.py record --credits {self.client.credits} 归入任务预算。"
        )
        return actions


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--pid", required=True, help="起始公开号，如 CN106596619A")
    parser.add_argument("--market", choices=["cn", "world"], default=None,
                        help="缺省按公开号前缀推断")
    parser.add_argument("--depth", type=int, choices=[1, 2], default=2, help="下钻层数")
    parser.add_argument("--no-family", action="store_true", help="不做同族引证合并")
    parser.add_argument("--max-per-level", type=int, default=25,
                        help="每层最多跟进多少篇（控制积分）")
    parser.add_argument("--max-credits", type=int, default=None,
                        help="积分上限；每次详情 enrichment=true 扣 1 分，达到上限即停（可续跑）")
    parser.add_argument("--min-interval", type=float, default=3.1,
                        help="请求间隔秒数，默认 3.1 适配详情 20 次/分限流")
    parser.add_argument("--out", default=None, help="输出 JSON 路径")
    parser.add_argument("--dry-run", action="store_true", help="只打印执行计划")
    parser.add_argument("--quiet", action="store_true", help="不打印人类可读摘要")
    args = parser.parse_args(argv)

    if args.dry_run:
        plan = {
            "seed": args.pid,
            "market": args.market or market_for(args.pid),
            "depth": args.depth,
            "with_family": not args.no_family,
            "max_per_level": args.max_per_level,
            "estimated_calls": 1 + (0 if args.no_family else 2) + args.max_per_level,
            "estimated_credits": 1 + (0 if args.no_family else 2) + args.max_per_level,
            "max_credits": args.max_credits,
            "estimated_seconds": round(
                (1 + (0 if args.no_family else 2) + args.max_per_level) * args.min_interval, 1
            ),
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    client = Client(load_api_key(), min_interval=args.min_interval,
                    max_credits=args.max_credits)
    drill = Drill(client)
    result = drill.run(
        args.pid, args.market, args.depth, not args.no_family, args.max_per_level
    )

    if args.out:
        Path(args.out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if not args.quiet:
            print(f"[written] {args.out}")

    if not args.quiet:
        _print_summary(result)
    return 0


def _print_summary(result: dict) -> None:
    totals = result["totals"]
    print("=" * 72)
    print(f"引证下钻：{result['seed']}  (depth={result['depth']})")
    print(f"  节点 {totals['nodes']} 篇 = L0 {totals['level0']} + L1 {totals['level1']} + L2 {totals['level2']}")
    print(f"  调用 {result['calls']} 次 / 积分 {result['credits_charged']}")
    if totals["nodes"] and result["credits_charged"]:
        print(f"  产出效率 {totals['nodes'] / result['credits_charged']:.1f} 篇/积分")
    dist = result["country_distribution"]
    print(f"  国别 {dist}  外文占比 {result['foreign_ratio_pct']}%")

    family = result.get("family_merge") or {}
    if family:
        print(
            f"  同族合并：起始 {family.get('root_citations')} 篇 → union {family.get('union')} 篇 "
            f"(增量 {family.get('increment')} 篇 / {family.get('increment_pct')}%)"
        )
        if family.get("unresolvable"):
            print(f"    同族 ID 不可解析：{family['unresolvable']}")
        if family.get("members_without_relationship_data"):
            print(f"    同族成员接口无数据（≠无引证）：{family['members_without_relationship_data']}")

    budget = result.get("budget") or {}
    if budget.get("max_credits"):
        print(f"  积分上限 {budget['max_credits']} / 已用 {budget['credits_used']}"
              + ("  ⛔ 提前停止" if budget["stopped_early"] else "  ✅ 未触顶"))
    if result["unfollowable"]:
        print(f"  ⚠ 不可跟进 {len(result['unfollowable'])} 篇：")
        for item in result["unfollowable"][:12]:
            print(f"      {item['pid']:18s} L{item['level']} {item['reason']:28s} → {item['action']}")
    if result["truncation_flags"]:
        print(f"  ⚠ 列表截断 {len(result['truncation_flags'])} 处：")
        for flag in result["truncation_flags"][:8]:
            print(f"      {flag['pid']:18s} {flag['block']:10s} 返回 {flag['returned_count']} / 报告 {flag['reported_family_cited_count']} ({flag['truncation_basis']})")

    warning = result["date_warning"]
    print(f"  ⚠ 日期未核验 {warning['unverified_count']} 篇（{warning['basis']}）")

    print("  下一步：")
    for action in result["next_actions"]:
        print(f"      - {action}")
    print("=" * 72)


if __name__ == "__main__":
    sys.exit(main())
