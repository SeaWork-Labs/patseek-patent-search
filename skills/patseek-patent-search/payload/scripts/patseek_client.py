#!/usr/bin/env python3
"""
PatSeek 专利检索客户端脚本

支持既有检索模式及独立快速语义：
1. bool_search — 关键词/号码 Bool 检索（支持 AND/OR 组合、字段前缀）
2. get_patent  — 按公开号/申请号获取专利详情
3. semantic_search_async — 异步语义检索（提交 + 轮询 + 返回结果）
4. semantic_search_fast — 快速语义（单次JSON请求，保留计费与meta）

字段前缀: AP=(申请人) IPC=(分类号) PID=(公开号) AN=(申请号) AD/PD=(日期) NOT=(排除)

用法:
  python3 patseek_client.py bool "低空空域 AND 无人机" [--page 1] [--page-size 20]
  python3 patseek_client.py bool "AP=(华为) IPC=(H01M) AD>=2020" [--page-size 10]
  python3 patseek_client.py patent CN118658342A
  python3 patseek_client.py semantic "新能源汽车电池管理系统" [--timeout 180]
  python3 patseek_client.py task <task_id> [--include-partial]
  python3 patseek_client.py cancel <task_id>
  python3 patseek_client.py tasks [--limit 10]
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.parse
import uuid
from pathlib import Path

# Also support importlib callers that load this file without changing sys.path.
import importlib.util
_ipc_spec = importlib.util.spec_from_file_location("patseek_ipc", Path(__file__).with_name("ipc_query.py"))
_ipc_module = importlib.util.module_from_spec(_ipc_spec)
_ipc_spec.loader.exec_module(_ipc_module)

# 尝试导入 requests，若无则给出提示
try:
    import requests
except ImportError:
    print("错误: 需要安装 requests 库。请运行: pip install requests", file=sys.stderr)
    sys.exit(1)

BASE_URL = "https://patseek.cn"

# API Key 优先级: 命令行参数 > 环境变量 PATSEEK_API_KEY
API_KEY = os.environ.get("PATSEEK_API_KEY", "")

# ── 缓存 / 去重 / 节流 配置 ──────────────────────────────────────
# 目标：消灭"短时间内重复调用 + 检索式高度雷同/完全相同"造成的重复扣费与 429。
CACHE_DIR = Path(os.environ.get("PATSEEK_CACHE_DIR", Path.home() / ".cache" / "patseek"))
CALLS_LOG = CACHE_DIR / "calls.log"
CALL_LOG_DISABLED = os.environ.get("PATSEEK_DISABLE_CALL_LOG", "").lower() in {"1", "true", "yes"}

# 各命令缓存有效期（秒）：bool 15min / 增强详情 12h / semantic 60min
CACHE_TTL = {"bool": 900, "patent": 43200, "semantic": 3600}
DUP_WINDOW = 900          # 近似检索式比对时间窗（秒）
DUP_THRESHOLD = 0.72      # Jaccard 相似度阈值，≥ 视为雷同（含"仅加/减一个同义词"这类微调）
MIN_INTERVAL = {"bool": 6.5, "patent": 1.0, "semantic_fast": 6.5}
# Bool/fast intervals are conservative client guards; current production limits vary.
BROAD_RESULT_THRESHOLD = 5000
RESULT_CAP_HINT = 10000

# Keep status checks inexpensive for the task service.  A semantic task normally
# completes in seconds; checking too frequently across multiple callers creates
# avoidable load.  Poll at a fixed interval (currently every 20 seconds).
POLL_INTERVALS = ((float("inf"), 20),)


normalize_ipc_query = _ipc_module.normalize_ipc_query


def task_poll_interval(elapsed: float) -> int:
    """Return the next semantic-task status polling interval in seconds."""
    for until, interval in POLL_INTERVALS:
        if elapsed < until:
            return interval
    raise AssertionError("poll interval schedule must have a final interval")


# ── 检索式归一化与分词 ──────────────────────────────────────────
_FIELD_PREFIXES = ("AP", "IPC", "PID", "AN", "NOT", "CC")


def canonical_query(q: str) -> str:
    """Conservative cache identity; preserve quoted literals and boolean scope."""
    q = normalize_ipc_query(q)
    literals = []

    def protect(match):
        literals.append(match.group(0))
        return f"\x00{len(literals) - 1}\x00"

    s = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', protect, q.strip())
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s*(>=|<=|>|<|=)\s*", r"\1", s)
    s = re.sub(r"(?i)\b(and|or|not)\b", lambda m: m.group(1).upper(), s)

    def sort_atoms(match):
        inner = match.group(1)
        if " OR " in inner and not re.search(r"\b(AND|NOT)\b", inner) and "\x00" not in inner:
            return "(" + " OR ".join(sorted(p.strip() for p in inner.split(" OR "))) + ")"
        return match.group(0)

    s = re.sub(r"\(([^()]*)\)", sort_atoms, s).lower()
    return re.sub(r"\x00(\d+)\x00", lambda m: literals[int(m.group(1))], s)


def bool_cache_identity(query: str, market: str) -> str:
    canonical = canonical_query(query)
    # Avoid reusing zero-result World IPC caches created before index migration.
    if market == "world" and re.search(r"(?i)\bIPC\s*[=:]", query):
        canonical = "world-ipc-v190|" + canonical
    return canonical


def fast_request_identity(query: str, max_results: int | None) -> str:
    # Natural language is opaque: do not sort OR, fold case or punctuation.
    return json.dumps([query.strip(), max_results], ensure_ascii=False, separators=(",", ":"))


def query_tokens(canonical: str) -> set:
    """提取保留字段语义的 token，避免 AP/IPC/NOT 等不同检索被误判为等价。"""
    s = re.sub(r"[()><=:\"']", " ", canonical)
    s = re.sub(r"(?i)\b(and|or|to)\b", " ", s)
    return {t for t in re.split(r"\s+", s) if t and len(t) > 1}


def query_scope_hash(canonical: str) -> str:
    """Fingerprint field values and boolean structure without storing plaintext.

    Exact queries stay reusable; approximate blocking never crosses a changed
    applicant, identifier, classification, country, date or negation boundary.
    Unbalanced field groups are treated as opaque rather than guessed.
    """
    constraints = []
    pattern = r"\b(ap|pid|an|ipc|cc|ad|pd|pbd)\s*(?:[<>]=?|=|:)\s*"
    for match in re.finditer(pattern, canonical, re.I):
        start = match.end()
        end = start
        if start < len(canonical) and canonical[start] in "([":
            closing = ")" if canonical[start] == "(" else "]"
            depth, quoted = 0, False
            for end in range(start, len(canonical)):
                char = canonical[end]
                if char == '"':
                    quoted = not quoted
                if quoted:
                    continue
                if char == canonical[start]:
                    depth += 1
                elif char == closing:
                    depth -= 1
                    if depth == 0:
                        end += 1
                        break
            else:
                end = len(canonical)
        else:
            end = start
            while end < len(canonical) and not canonical[end].isspace():
                end += 1
        constraints.append(canonical[match.start():end])
    # Changing AND/OR, parentheses or a text-field binding changes semantics.
    structure = re.findall(r'\b(?:and|or|not)\b|[()\[\]]|\b[a-z_]+\s*(?:[<>]=?|=|:)', canonical, re.I)
    if re.search(r'\bnot\b', canonical, re.I):
        constraints.append(canonical)  # Conservative for compound exclusions.
    value = json.dumps([constraints, structure], ensure_ascii=False)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]


def _key_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def _private_tokens(api_key: str, canonical: str) -> list[str]:
    """用 Key 派生摘要保存 token；支持近似去重但不在日志中落盘技术原文。"""
    salt = _key_fingerprint(api_key)
    return sorted(
        hashlib.sha256(f"{salt}|{token}".encode("utf-8")).hexdigest()[:16]
        for token in query_tokens(canonical)
    )


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# ── 缓存读写 ────────────────────────────────────────────────────
def _cache_key(api_key: str, command: str, market: str, page, page_size, canonical: str) -> str:
    raw = f"{api_key}|{command}|{market}|{page}|{page_size}|{canonical}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def load_cache(command: str, key: str, ttl: int):
    p = CACHE_DIR / command / f"{key}.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if time.time() - data.get("ts", 0) > ttl:
        return None
    return data.get("payload")


def save_cache(command: str, key: str, payload, query: str) -> None:
    p = CACHE_DIR / command / f"{key}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_text(
            json.dumps({"ts": time.time(), "query": query, "payload": payload}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as e:
        print(f"[缓存] 写入失败（忽略）: {e}", file=sys.stderr)


# ── 调用日志 / 去重 / 节流 ──────────────────────────────────────
def recent_calls(window: int) -> list:
    if not CALLS_LOG.exists():
        return []
    now = time.time()
    out = []
    try:
        for line in CALLS_LOG.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if now - rec.get("ts", 0) <= window:
                out.append(rec)
    except Exception:
        return []
    return out


import importlib.util as _runtime_import
_runtime_spec = _runtime_import.spec_from_file_location("patseek_runtime_state", Path(__file__).with_name("runtime_state.py"))
_runtime = _runtime_import.module_from_spec(_runtime_spec)
_runtime_spec.loader.exec_module(_runtime)

def log_call(
    api_key: str,
    command: str,
    market: str,
    canonical: str,
    cached: bool,
    credits,
    page: int = 1,
    disabled: bool = False,
    upstream_command: str | None = None,
    event_id: str | None = None,
) -> None:
    if disabled or CALL_LOG_DISABLED:
        return
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": time.time(),
        "key_fp": _key_fingerprint(api_key),
        "command": command,
        "market": market,
        "page": page,
        "query_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
        "tokens": _private_tokens(api_key, canonical),
        "scope_hash": query_scope_hash(canonical),
        "cached": cached,
        "credits": 0 if cached else credits,
        "fee_status": "known" if cached or credits is not None else "unknown",
        "reserved_credits": 0 if cached or credits is not None else (5 if command == "semantic" else 1),
        "task_id": os.environ.get("PATSEEK_TASK_ID", ""),
        "event_id": event_id,
    }
    if upstream_command is not None:
        rec["upstream_command"] = upstream_command
    try:
        _runtime.append_once(CALLS_LOG, rec)
    except OSError as exc:
        print(f"[记账失败] {type(exc).__name__}；请保留回包费用并手动记账。", file=sys.stderr)


def semantic_journal_path(api_key, canonical):
    digest = hashlib.sha256((api_key + "\0" + canonical).encode()).hexdigest()
    return _runtime.task_directory(CACHE_DIR) / "semantic_pending" / (digest + ".json")


def pending_semantic(api_key, canonical):
    path = semantic_journal_path(api_key, canonical)
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if value.get("status") not in {"succeeded"} else None


def durable_semantic_submit(api_key, query, canonical, force=False, disabled=False):
    path = semantic_journal_path(api_key, canonical)
    with _runtime.file_lock(str(path) + ".lock"):
        state = pending_semantic(api_key, canonical)
        if state and state.get("status") in {"failed", "cancelled"}:
            if not force:
                raise RuntimeError("远端任务已终止；再次付费提交需 --force，或改用其他检索角度")
            state = None
        if state:
            log_call(api_key, "semantic", "cn", canonical, False,
                     state.get("credits_charged"), disabled=disabled, event_id=state["event_id"])
            if not state.get("task_id"):
                raise RuntimeError("上次提交结果未知；请用 tasks 核对，不能自动重复提交。断点：" + str(path))
            print("[恢复] 继续查询已提交任务，不重新提交。", file=sys.stderr)
            return dict(state, status=state.get("upstream_status", "pending"))
        state = {"status": "submission_intent", "event_id": "semantic-submit:" + uuid.uuid4().hex,
                 "credits_charged": None, "submitted_at": time.time()}
        _runtime.atomic_json(path, state)
        try:
            response = semantic_search_async_submit(api_key, query)
        except Exception as exc:
            remote_response = getattr(exc, "response", None)
            if remote_response is not None and remote_response.status_code in {401, 402, 403, 422, 429}:
                path.unlink(missing_ok=True)  # Explicit rejection: no accepted task.
            else:
                log_call(api_key, "semantic", "cn", canonical, False, None,
                         disabled=disabled, event_id=state["event_id"])
            raise
        state.update({key: response[key] for key in ("task_id", "credits_charged", "credits_remaining") if key in response})
        state["upstream_status"] = response.get("status", "pending")
        state["status"] = "submitted"
        _runtime.atomic_json(path, state)
        log_call(api_key, "semantic", "cn", canonical, False, state.get("credits_charged"),
                 disabled=disabled, event_id=state["event_id"])
        if not state.get("task_id"):
            raise RuntimeError("提交响应缺少task_id；已保留未知费用及断点")
        return dict(state, status=state["upstream_status"])


def finish_semantic(api_key, canonical, status, credits_charged=None, disabled=False):
    path = semantic_journal_path(api_key, canonical)
    with _runtime.file_lock(str(path) + ".lock"):
        if path.exists():
            state = json.loads(path.read_text(encoding="utf-8"))
            state["status"] = status
            if state.get("credits_charged") is None and credits_charged is not None:
                state["credits_charged"] = credits_charged
                log_call(api_key, "semantic", "cn", canonical, False, credits_charged, disabled=disabled, event_id=state["event_id"])
            _runtime.atomic_json(path, state)


def find_near_dup(api_key: str, command: str, market: str, canonical: str, page: int = 1):
    """在时间窗内查找与当前检索式雷同（Jaccard≥阈值）的历史调用。"""
    # 翻页是同一检索的正常后续操作，不进入近似检索拦截。
    if page != 1:
        return None, 0.0
    toks = set(_private_tokens(api_key, canonical))
    key_fp = _key_fingerprint(api_key)
    best = None
    best_sim = 0.0
    for rec in reversed(recent_calls(DUP_WINDOW)):
        if (
            rec.get("key_fp") != key_fp
            or rec.get("command") != command
            or rec.get("market") != market
            or rec.get("page", 1) != 1
        ):
            continue
        if command == "semantic_fast":
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
            if rec.get("query_hash") == digest:
                return rec, 1.0
            continue
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        if rec.get("query_hash") == digest:
            return rec, 1.0
        # Legacy records cannot prove matching scope: only exact hashes block.
        if rec.get("scope_hash") != query_scope_hash(canonical):
            continue
        previous_tokens = set(rec.get("tokens") or [])
        # 新增 AND 关键特征、IPC、日期或排除条件是有效收窄。隐私日志不保存
        # 原始布尔结构，因此对严格 token 超集保守放行，由结果规模警告继续把关。
        if previous_tokens and previous_tokens < toks:
            continue
        sim = jaccard(toks, previous_tokens)
        if sim >= DUP_THRESHOLD and sim > best_sim:
            best, best_sim = rec, sim
    return best, best_sim


def session_summary(api_key: str, window: int = 3600) -> str:
    """汇总近 1 小时调用次数与累计积分，作为消耗刹车提示。"""
    key_fp = _key_fingerprint(api_key)
    calls = [c for c in recent_calls(window) if c.get("key_fp") == key_fp]
    n = len(calls)
    hits = sum(1 for c in calls if c.get("cached"))
    credits = sum(int(c.get("credits") or 0) for c in calls if not c.get("cached"))
    reserved = sum(int(c.get("reserved_credits", 5 if c.get("command") == "semantic" else 1)) for c in calls if not c.get("cached") and c.get("credits") is None)
    return f"[会话统计·近1h] 调用 {n} 次（其中缓存命中 {hits} 次·未扣费），累计消耗 {credits} 积分；未知费用预留 {reserved} 积分"


def broad_result_warning(total: int) -> str:
    """为过宽 Bool 结果生成可执行的收窄提示。"""
    if total < BROAD_RESULT_THRESHOLD:
        return ""
    cap = "；结果已达到或接近系统显示上限，当前数量不可用于统计" if total >= RESULT_CAP_HINT else ""
    return (
        f"[检索式过宽] 命中 {total} 条{cap}。不要直接把该批结果并入候选池。"
        "已逐篇核实的正面证据可保留；禁止用该总量推出密度、排名或穷尽。"
        "先抽样前5-10篇识别噪声，再增加至少一个关键区别特征（结构/步骤关系、"
        "特定部件、控制逻辑或参数），并优先配合已验证IPC或日期后重检。"
    )


def throttle(api_key: str, command: str = "bool") -> None:
    """同类请求最小间隔节流，避免请求过快触发 429（按命令区分间隔）。"""
    interval = MIN_INTERVAL.get(command, 1.0)
    key_fp = _key_fingerprint(api_key)
    calls = [c for c in recent_calls(60) if c.get("key_fp") == key_fp and c.get("upstream_command", c.get("command")) == command]
    if not calls:
        return
    last_api = [c for c in calls if not c.get("cached")]
    if not last_api:
        return
    gap = time.time() - max(c["ts"] for c in last_api)
    if gap < interval:
        time.sleep(interval - gap)


def _quota_exhausted_detail(resp):
    """若响应为「每日免额耗尽」，返回其 detail 字典；否则返回 None。

    2026-09-05 实测：`include_enrichment=false` 走**每日免额**（50 次/日，北京零点重置），
    用尽后返回 **HTTP 429** + `code=DETAIL_DAILY_QUOTA_EXHAUSTED`。
    ⚠️ 该错误与「限流」共用 429 状态码，但语义完全不同：
    限流等几秒即可恢复，免额耗尽须等到次日 00:00，**重试毫无意义**。
    老逻辑把它当限流退避重试 3 次（1s/2s/4s），白等 7 秒后仍失败。
    """
    if resp.status_code != 429:
        return None
    try:
        detail = resp.json().get("detail")
    except Exception:
        return None
    if isinstance(detail, dict) and detail.get("code") == "DETAIL_DAILY_QUOTA_EXHAUSTED":
        return detail
    return None


def _request(method: str, url: str, **kwargs):
    """Retry rejected/rate-limited calls and safe reads; never replay an ambiguous paid POST."""
    last = None
    for attempt in range(4):
        resp = requests.request(method, url, **kwargs)
        safe_retry = method.upper() in {"GET", "HEAD"} or bool((kwargs.get("headers") or {}).get("Idempotency-Key"))
        if resp.status_code in (429, 503) and attempt < 3 and (safe_retry or resp.status_code == 429):
            qd = _quota_exhausted_detail(resp)
            if qd is not None:
                # 免额耗尽：重试不会恢复，立即退出并给出可操作提示（不再退避）
                print(
                    f"[免额用尽] 今日基础详情免费额度已用完"
                    f"（{qd.get('daily_used')}/{qd.get('daily_limit')}，"
                    f"重置时间 {qd.get('daily_reset_at')}）。\n"
                    "  free_only 模式不会付费；auto 模式遇到此错误表示服务器尚未升级。\n"
                    "  不改变增强选项，不自动重复付费调用；请升级 API 或等待额度重置。",
                    file=sys.stderr,
                )
                sys.exit(2)
            try:
                wait = min(60, max(2 ** attempt, float(resp.headers.get("Retry-After", 0))))
            except (ValueError, TypeError, AttributeError):
                wait = 2 ** attempt
            print(f"[节流] 收到 {resp.status_code}，{wait}s 后重试（第 {attempt + 1} 次）...", file=sys.stderr)
            time.sleep(wait)
            last = resp
            continue
        resp.raise_for_status()
        return resp
    if last is not None:
        last.raise_for_status()
    return resp


def guard_or_exit(
    api_key: str,
    command: str,
    market: str,
    query: str,
    canonical: str,
    force: bool,
    page: int = 1,
) -> None:
    """执行前去重闸门：命中雷同且未加 --force 则拦截退出。"""
    if force:
        return
    dup, sim = find_near_dup(api_key, command, market, canonical, page=page)
    if dup:
        ago = int(time.time() - dup.get("ts", 0))
        match_label = "请求内容与上限相同" if command == "semantic_fast" else f"检索高度相似（相似度 {sim:.0%}）"
        print(f"[去重拦截] 与 {ago}s 前的一次 {command} {match_label}，已阻断以免重复扣费。", file=sys.stderr)
        print(f"  上次检索摘要: {dup.get('query_hash', 'N/A')}（技术原文未写入日志）", file=sys.stderr)
        print(f"  本次检索: {query}", file=sys.stderr)
        print("  处理建议:", file=sys.stderr)
        if command == "semantic_fast":
            print("    · 想看更多结果 → 可调整 --max-results（1–200，上限不是实际数量保证）", file=sys.stderr)
        else:
            print("    · 想看更多结果 → 用 --page 翻页，不要重跑整条检索", file=sys.stderr)
        print("    · 确需重复执行 → 加 --force 强制运行", file=sys.stderr)
        print("    · 想换角度 → 调整检索式后再执行", file=sys.stderr)
        # 退出码 4（原为 2）：与「用法错误 / 免额耗尽」的 2 区分开——
        # 去重拦截只需加 --force 即可立即重跑，而 2 类错误重试无意义。见 main() 顶部退出码约定。
        sys.exit(4)


def get_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def bool_search(
    api_key: str, query: str, page: int = 1, page_size: int = 20, market: str = "cn"
) -> dict:
    """Bool 检索，支持 AND/OR 逻辑组合、字段前缀（AP/IPC/PID/AN/AD/PD/NOT）

    market: "cn"（默认，中国专利）| "world"（国际/外文专利，如美国、欧洲、日本、韩国、PCT 等）
    两个库接受相同表面语法，但底层字段映射/分析器可能不同，需分别抽样验证。
    """
    # CN sends the reliable legacy field form. World retains caller spelling;
    # the deployed API accepts both forms. Cache identity normalizes both.
    if market == "cn":
        query = normalize_ipc_query(query)
    resp = _request(
        "POST",
        f"{BASE_URL}/v1/search",
        headers=get_headers(api_key),
        json={"query": query, "page": page, "page_size": page_size, "market": market},
        timeout=30,
    )
    return resp.json()


def get_patent(
    api_key: str,
    identifier: str,
    market: str = "cn",
    include_enrichment: bool = True,
    billing_mode: str = "auto",
    idempotency_key: str | None = None,
) -> dict:
    """按公开号或申请号获取单条专利详情及可选增强摘要。

    market: "cn"（默认，中国专利）| "world"（国际/外文专利）
    """
    if billing_mode not in {"auto", "free_only"}:
        raise ValueError("billing_mode必须为auto或free_only")
    if billing_mode == "free_only":
        if include_enrichment:
            raise ValueError("free_only需要--no-enrichment及完整公开号")
        # Public /openapi.json can be rewritten to HTML by the reverse proxy.
        # Invalid identifier + invalid enum probes validation without reaching
        # upstream or billing in either supported API generation.
        probe = requests.get(
            f"{BASE_URL}/v1/patent/__patseek_invalid_capability_probe__",
            headers=get_headers(api_key),
            params={"billing_mode": "__invalid__", "include_enrichment": "false"},
            timeout=30,
        )
        try:
            errors = probe.json().get("detail")
        except ValueError:
            errors = None
        supported = probe.status_code == 422 and isinstance(errors, list) and any(
            isinstance(e, dict) and e.get("loc") == ["query", "billing_mode"] for e in errors
        )
        if not supported:
            raise RuntimeError("服务器尚未声明free_only支持；未发送有效详情请求，避免意外扣费")
    normalized_identifier = identifier.strip().upper()
    if market == "cn" and is_foreign_identifier(normalized_identifier):
        raise ValueError("外文专利编号需要 --market world；当前默认cn库，未发送请求")
    if billing_mode == "auto" and needs_pid_detail_lookup(normalized_identifier, market):
        # Older detail routers misclassify TW I-prefixed and JP era PIDs
        # as an application number. One direct PID search avoids a billed miss
        # followed by another billed request. Do not fabricate enhancement.
        print("[编号兼容] 字母前缀公开号使用单次PID Bool读取基础全文；按实际响应计费，"
              "增强字段不可用，法律状态/优先权须另行核验。", file=sys.stderr)
        throttle(api_key, "bool")
        result = bool_search(api_key, f"PID=({normalized_identifier})", page_size=1, market=market)
        patents = result.get("patent_list", [])
        if any(p.get("pid", "").strip().upper() != normalized_identifier for p in patents):
            raise RuntimeError("PID精确读取返回身份不符，不能作为目标专利详情")
        return result
    encoded_identifier = urllib.parse.quote(normalized_identifier, safe=".-")
    resp = _request(
        "GET",
        f"{BASE_URL}/v1/patent/{encoded_identifier}",
        headers={**get_headers(api_key), "Idempotency-Key": idempotency_key or uuid.uuid4().hex},
        params={
            "market": market,
            "billing_mode": billing_mode,
            "include_enrichment": str(include_enrichment).lower(),
        },
        timeout=30,
    )
    result = resp.json()
    if (result.get("billing") or {}).get("reason") == "free_quota_exhausted":
        reset = (result.get("entitlement") or {}).get("daily_reset_at", "unknown")
        notice = CACHE_DIR / "billing-notices" / f"{_key_fingerprint(api_key)}.json"
        should_print = True
        try:
            if notice.exists():
                should_print = json.loads(notice.read_text()).get("reset") != reset
            if should_print:
                notice.parent.mkdir(parents=True, exist_ok=True)
                temporary = notice.with_name(f"{notice.name}.{uuid.uuid4().hex}.tmp")
                temporary.write_text(json.dumps({"reset": reset}))
                os.replace(temporary, notice)
        except (OSError, ValueError):
            pass  # A notice cache failure must never hide the patent response.
        if should_print:
            print(f"[基础详情计费] 免费额度已用完；本次按原基础详情返回，扣 {result.get('credits_charged', 0)} 积分。", file=sys.stderr)
    return result


def needs_pid_detail_lookup(identifier: str, market: str) -> bool:
    if market != "world":
        return False
    pid = identifier.strip().upper()
    if re.fullmatch(r"TWI\d{6,12}[A-Z]\d?", pid):
        flag = "PATSEEK_TWI_NATIVE_DETAIL"
    elif re.fullmatch(r"JP[HS]\d{5,9}[A-Z]\d?", pid):
        flag = "PATSEEK_JP_ERA_NATIVE_DETAIL"
    else:
        return False
    return os.environ.get(flag, "").lower() not in {"1", "true", "yes"}


def get_key_info(api_key: str) -> dict:
    """查询当前 API Key 的类型、权限、有效期与本地余额。"""
    resp = _request(
        "GET",
        f"{BASE_URL}/v1/key-info",
        headers=get_headers(api_key),
        timeout=30,
    )
    return resp.json()


def semantic_search_fast(api_key: str, query: str, max_results: int | None = None) -> dict:
    """One billed request, JSON transport, no automatic retry or deep fallback."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query 必须为非空技术描述")
    if max_results is not None and (type(max_results) is not int or not 1 <= max_results <= 200):
        raise ValueError("max_results 必须为 1–200 的整数")
    body = {"query": query.strip()}
    if max_results is not None:
        body["max_results"] = max_results
    resp = requests.request(
        "POST", f"{BASE_URL}/v1/semantic/fast",
        headers={**get_headers(api_key), "Accept": "application/json"},
        json=body, timeout=60,
    )
    resp.raise_for_status()
    try:
        result = resp.json()
    except ValueError as exc:
        raise RuntimeError("快速语义响应不是有效 JSON；请求可能已扣费，请勿盲目重发") from exc
    if not isinstance(result, dict) or not isinstance(result.get("results"), list) or not isinstance(result.get("meta"), dict):
        raise RuntimeError("快速语义响应缺少 results/meta；请求可能已扣费，请勿盲目重发")
    charged = result.get("credits_charged")
    if type(charged) not in (int, float) or not math.isfinite(charged) or charged < 0:
        raise RuntimeError("快速语义响应缺少有效计费信息；请求可能已扣费，请勿盲目重发")
    return result


def semantic_search_async_submit(api_key: str, query: str) -> dict:
    """提交异步语义检索任务，返回 task_id 等信息"""
    resp = _request(
        "POST",
        f"{BASE_URL}/v1/semantic/async",
        headers=get_headers(api_key),
        json={"query": query},
        timeout=30,
    )
    return resp.json()


def query_task(api_key: str, task_id: str, include_partial: bool = False) -> dict:
    """查询异步任务状态/结果"""
    params = {}
    if include_partial:
        params["include_partial"] = "true"
    resp = _request(
        "GET",
        f"{BASE_URL}/v1/tasks/{task_id}",
        headers=get_headers(api_key),
        params=params,
        timeout=30,
    )
    return resp.json()


def cancel_task(api_key: str, task_id: str) -> dict:
    """取消正在运行的异步任务"""
    resp = _request(
        "DELETE",
        f"{BASE_URL}/v1/tasks/{task_id}",
        headers=get_headers(api_key),
        timeout=30,
    )
    return resp.json()


def list_tasks(api_key: str, limit: int = 20) -> dict:
    """列出任务历史"""
    resp = _request(
        "GET",
        f"{BASE_URL}/v1/tasks",
        headers=get_headers(api_key),
        params={"limit": limit},
        timeout=30,
    )
    return resp.json()


def _print_credits(data: dict) -> None:
    """打印积分消耗信息（从 API 响应中提取）"""
    charged = data.get("credits_charged")
    if charged is None:
        charged = "未知（按计划预留，不能解释为免费）"
    remaining = data.get("credits_remaining", None)
    suffix = f", 剩余: {remaining}" if remaining is not None else ""
    print(f"[积分] 本次消耗: {charged}{suffix}", file=sys.stderr)


# ── 附图处理辅助函数 ──────────────────────────────────────────

def parse_figures(p: dict) -> list[dict]:
    """从专利数据中解析附图，返回 [{"url": ..., "label": ...}, ...]；空列表表示无附图
    
    支持两种格式：
    1. Google 专利图片 URL 列表（换行分隔）
       → 直接作为 URL，标签自动编号
    2. xinxin.chat 格式（分号分隔的 label:filename 对）
       例 "None:202610332006.JPG;图1:FT_1.JPG;图2:FT_2.JPG"
       → label "None" 替换为空，filename 补全为 https://xinxin.chat/view/<filename>
    """
    raw = p.get("figures", "")
    if not raw or not isinstance(raw, str) or not raw.strip():
        return []
    
    raw_stripped = raw.strip()
    
    # ── 格式判断 ──
    # xinxin 格式特征：包含分号分隔符，且至少有一个 ":" 出现在分号之前
    if ";" in raw_stripped:
        entries = [e.strip() for e in raw_stripped.split(";") if e.strip()]
        # 当以 "None" 开头时，仅第一张图片有效，后续条目忽略
        if entries and entries[0].startswith("None:"):
            entries = entries[:1]
        results = []
        for entry in entries:
            if ":" in entry:
                label, filename = entry.split(":", 1)
                label = label.strip()
                filename = filename.strip()
                url = f"https://xinxin.chat/view/{filename}"
                # "None" 标签表示无特定图号，使用"主图"标记
                if label.lower() == "none":
                    label = "主图"
            else:
                filename = entry.strip()
                url = f"https://xinxin.chat/view/{filename}"
                label = ""
            results.append({"url": url, "label": label})
        return results
    
    # Google 专利图片格式（换行分隔的 URL）
    urls = [u.strip() for u in raw_stripped.split("\n") if u.strip()]
    results = []
    for i, u in enumerate(urls, 1):
        parsed = urllib.parse.urlparse(u)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            results.append({"url": u, "label": f"图{i}"})
    return results


def download_figure(fig: dict, save_dir: str, index: int) -> str | None:
    """下载单张附图到指定目录，返回本地文件路径；失败返回 None"""
    url = fig.get("url", "")
    if not url:
        return None
    try:
        # 尝试从 URL 中提取原始扩展名
        parsed = urllib.parse.urlparse(url)
        path_part = parsed.path
        filename_base = os.path.basename(path_part)
        if not filename_base or "." not in filename_base:
            filename = f"{index:02d}.png"
        else:
            ext = os.path.splitext(filename_base)[1].lower()
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                ext = ".png"
            filename = f"{index:02d}{ext}"
        filepath = os.path.join(save_dir, filename)
        if os.path.exists(filepath):
            return filepath
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        with open(filepath, "wb") as f:
            f.write(resp.content)
        return filepath
    except Exception as e:
        print(f"  附图 {index} 下载失败: {e}", file=sys.stderr)
        return None


def download_all_figures(patent: dict, save_dir: str) -> list[str]:
    """下载专利所有附图，返回本地文件路径列表"""
    figures = parse_figures(patent)
    if not figures:
        return []
    os.makedirs(save_dir, exist_ok=True)
    saved = []
    for i, fig in enumerate(figures, 1):
        path = download_figure(fig, save_dir, i)
        if path:
            saved.append(path)
    return saved


# ── 格式化输出辅助函数 ──────────────────────────────────────────

def _format_figures_text(p: dict, indent: str = "") -> str:
    """格式化附图信息文本"""
    figures = parse_figures(p)
    if not figures:
        return f"{indent}附图:   无"
    lines = [f"{indent}附图:   {len(figures)} 张"]
    for i, fig in enumerate(figures, 1):
        label = fig.get("label", f"图{i}")
        url = fig.get("url", "")
        lines.append(f"{indent}        [{i}] {label}: {url}")
    return "\n".join(lines)


def semantic_search_async(api_key: str, query: str, timeout: int = 180) -> list:
    """
    异步语义检索完整流程：提交 -> 轮询 -> 返回结果列表

    轮询策略:
      全程每 20 秒查询一次
    """
    # 1. 提交任务
    submit_data = semantic_search_async_submit(api_key, query)
    task_id = submit_data["task_id"]
    status = submit_data["status"]
    print(json.dumps(submit_data, ensure_ascii=False), file=sys.stderr)

    # 如果缓存命中，直接返回
    if status == "succeeded":
        task_data = query_task(api_key, task_id)
        return task_data.get("result", [])

    # 2. 轮询
    elapsed = 0
    task_data = {}
    while elapsed < timeout:
        interval = task_poll_interval(elapsed)
        time.sleep(interval)
        elapsed += interval

        task_data = query_task(api_key, task_id, include_partial=True)
        status = task_data["status"]
        received = task_data.get("progress", {}).get("received", 0)
        print(
            f"  [{elapsed}s] status={status}, received={received}",
            file=sys.stderr,
        )

        if status == "succeeded":
            return task_data.get("result", [])
        elif status in ("failed", "cancelled"):
            # 关键：上游任务失败绝不能静默返回 []（会被误读为"0 命中/未检出现有技术"）。
            # 抛出异常，让调用方（如 patseek_adapter）以非零退出码明确失败。
            err = task_data.get("error")
            print(f"任务终止: {err}", file=sys.stderr)
            raise RuntimeError(f"语义检索任务{status}: {err}")

    # 轮询超时同样不能静默返回 []。附带已收到的部分结果数量，便于调用方决定是否放宽 timeout / 收窄检索式。
    partial = task_data.get("progress", {}).get("received", 0)
    print("轮询超时", file=sys.stderr)
    raise TimeoutError(f"语义检索轮询超时（{timeout}s，已收到部分结果约 {partial} 条，未完成即视为失败）")


# ── 格式化输出辅助函数 ──────────────────────────────────────────

_IPC_CODE_RE = re.compile(r"^[A-H]\d{2}[A-Z]?[\s\d/]*$")
_IPC_NEW_FAMILY_RE = re.compile(r"^[A-H]\d{2}$")  # 部+大类，如 H05 / F16 / G06

_CN_CC_RE = re.compile(r"CC\s*=\s*\(\s*CN\s*\)", re.IGNORECASE)
_CN_PID_RE = re.compile(r"PID\s*=\s*\(\s*CN", re.IGNORECASE)


def is_foreign_identifier(identifier):
    # ZL is a historical Chinese application-number prefix, not a country.
    return bool(re.fullmatch(r"(?!CN|ZL)[A-Z]{2}[A-Z]?\d{6,13}(?:[A-Z]\d?)?", identifier.strip().upper()))


def guard_china_in_world(query=None, identifier=None, market="cn"):
    """硬规则（2026-09-05 用户定）：中国专利不要用 world 库、更不要 `CC=(CN)`。

    依据：world 库**完全不含中国专利**——`CC=(CN)` 与 `PID=(CN…)` 在 world 均恒返回 0；
    而用 `--market world` 查 CN 号会得到 **HTTP 200 + 空列表**（不报错），
    极易被误判为"该专利没有数据"。

    ⇒ 被拦截的写法在 world 库下没有任何有效结果，拦截是纯收益，不会挡住正常用法。
    """
    # ① CC=(CN) 在任何库都无意义：world 库恒 0，cn 库则静默返回噪音。一律拦截。
    if query and _CN_CC_RE.search(query):
        print(
            "[用法错误] 不要写 CC=(CN)。\n"
            "  中国专利的国别由 cn 库本身限定，不需要也不支持用国家代码限定：\n"
            "   · world 库不含中国专利，CC=(CN) 恒返回 0；\n"
            "   · cn 库写 CC= 会匹配到一个几乎为空的字段，静默返回无意义的噪音。\n"
            "  → 查中国专利：不加 market 参数（默认 cn 库），并删除 CC=(CN)。",
            file=sys.stderr,
        )
        sys.exit(2)
    if market == "cn" and identifier and is_foreign_identifier(identifier):
        print("[用法错误] 外文专利编号需要 --market world；当前默认cn库，未发送请求。", file=sys.stderr)
        sys.exit(2)
    if market != "world":
        return
    if identifier and identifier.strip().upper().startswith("CN"):
        print(
            "[用法错误] 中国专利不要用 world 库查询。\n"
            "  world 库完全不含中国专利，这样查只会返回 HTTP 200 + 空列表（不报错），\n"
            "  看起来像『没数据』，实际是库选错了。\n"
            "  → 去掉 --market world：不加 market 参数即默认 cn 库。",
            file=sys.stderr,
        )
        sys.exit(2)
    if query and _CN_PID_RE.search(query):
        print(
            "[用法错误] 不要拿 CN 公开号去 world 库查。\n"
            "  world 库不含中国专利，PID=(CN…) 恒返回 0，会被误判为『无同族/无该专利』。\n"
            "  → 查这件中国专利：去掉 --market world（不加 market 参数即默认 cn 库）。\n"
            "  → 查其同族：在 world 库用「申请人 + IPC + 关键术语」定位，或转外部源核对。",
            file=sys.stderr,
        )
        sys.exit(2)


def normalize_ipc_display(value):
    """把 world 库的 ipcs 归一化成「最具体分类号」列表。

    2026-09-05 实测：两库 `ipcs` 数据格式完全不同——
      cn     : 'G02B 6/42;H04B 10/25'（干净分类号，分号分隔）
      world  : 'H\\nELECTRICITY\\n\\nH05\\nELECTRIC TECHNIQUES…\\n\\nH05K\\n…\\n\\nH05K7/00\\n…'
               ——由若干「IPC 族」依次展开，每族从「部+大类」（H05/F16/G06）起逐级下钻到最具体号，
               每级代码后跟一行英文释义，块间以空行分隔。

    原样打印的后果：一条专利的 IPC 占十几行，world 检索结果被撑爆，
    且「语义先行 → IPC 分布摘要」拿到的是一堵释义墙，无法做分布统计与收窄判断。
    本函数提取每族的**最具体**分类号，输出成 'H05K7/20772; F16L37/12' 形式。
    """
    if not isinstance(value, str):
        return value
    if "\n" not in value:          # cn 库已是干净分类号
        return value
    leaves, cur = [], None
    for block in value.split("\n\n"):
        code = block.strip().split("\n", 1)[0].strip()
        if not code or not _IPC_CODE_RE.match(code):
            continue               # 跳过英文释义行
        if _IPC_NEW_FAMILY_RE.match(code):
            if cur:
                leaves.append(cur)  # 上一族到此为止，取其最具体号
            cur = code
        elif cur is not None:
            cur = code              # 沿层级下钻，后者更具体
        else:
            cur = code
    if cur:
        leaves.append(cur)
    out = []
    for c in leaves:               # 去重保序（同一族常重复出现）
        if c not in out:
            out.append(c)
    return "; ".join(out) if out else value.replace("\n", " ")


def format_patent_brief(p: dict, show_figures: bool = False) -> str:
    """格式化单条专利的简要信息（Bool 检索结果）"""
    lines = [
        f"公开号: {p.get('pid', 'N/A')}",
        f"申请号: {p.get('appnum', 'N/A')}",
        f"名称:   {p.get('title', 'N/A')}",
        f"申请人: {p.get('applicant', 'N/A')}",
        f"IPC:    {normalize_ipc_display(p.get('ipcs', 'N/A'))}",
        f"申请日: {p.get('appdate', 'N/A')}  公开日: {p.get('pubdate', 'N/A')}",
    ]
    abstract = p.get("abstract", "")
    if abstract:
        lines.append(f"摘要:   {abstract[:200]}{'...' if len(abstract) > 200 else ''}")
    description = p.get("description")
    if description:  # 命中<10 时 API 返回；个别专利缺字段/空串时不打印
        lines.append(f"说明书: {description[:400]}{'...' if len(description) > 400 else ''}")
    if show_figures:
        lines.append(_format_figures_text(p, indent=""))
    return "\n".join(lines)


def structured_result(result: dict, *, from_cache: bool) -> dict:
    """Preserve the API schema while stating this invocation's cache and charge."""
    output = dict(result)
    output["local_cache_hit"] = from_cache
    if from_cache:
        if "credits_charged" in result:
            output["cached_response_credits_charged"] = result["credits_charged"]
        output["credits_charged"] = 0
    else:
        output.setdefault("credits_charged", None)
    return output


def format_enrichment_summary(p: dict) -> str:
    """格式化备用详情源提供的常用增强摘要；兼容旧 API 无此字段的响应。"""
    enrichment = p.get("enrichment") or {}
    aggregation = p.get("aggregation") or {}
    status = aggregation.get("status")
    if not enrichment:
        if status == "primary_only":
            return "扩展信息: 暂不可用（基础专利详情已正常返回）"
        if status == "identity_mismatch":
            return "扩展信息: 数据源身份不一致，已安全忽略；法律状态未由 PatSeek 返回"
        return ""

    lines = ["扩展信息:"]
    if aggregation.get("enrichment_relation") == "same_cn_publication_a_b":
        lines.append("  文献版本: A/B仅复用申请层元数据，A文本不能替代 B 的授权文本。")
    inventors = enrichment.get("inventors") or []
    if inventors:
        lines.append(f"  发明人: {', '.join(inventors)}")
    if enrichment.get("priority_date"):
        lines.append(f"  优先权日: {enrichment['priority_date']}")
    if enrichment.get("legal_status"):
        lines.append(f"  法律状态: {enrichment['legal_status']}")
    latest_event = enrichment.get("latest_legal_event") or {}
    if latest_event:
        event_text = " ".join(
            str(value) for value in (
                latest_event.get("date"),
                latest_event.get("code"),
                latest_event.get("title"),
            ) if value
        )
        if event_text:
            lines.append(f"  最新事件: {event_text}")
    lines.append(
        "  关系摘要: "
        f"同族 {enrichment.get('family_count', 0)} / "
        f"引用 {enrichment.get('citation_count', 0)} / "
        f"被引 {enrichment.get('cited_by_count', 0)} / "
        f"相似 {enrichment.get('similar_count', 0)}"
    )
    if enrichment.get("pdf_url"):
        lines.append(f"  PDF: {enrichment['pdf_url']}")
    if enrichment.get("canonical_url"):
        lines.append(f"  来源页: {enrichment['canonical_url']}")
    if status:
        cached = "，缓存命中" if aggregation.get("enrichment_cached") else ""
        lines.append(f"  聚合状态: {status}{cached}")
    return "\n".join(lines)


def format_semantic_patent_brief(p: dict, show_figures: bool = False) -> str:
    """格式化单条语义检索专利的简要信息"""
    lines = [
        f"公开号:   {p.get('pid', 'N/A')}",
        f"相似度:   {p.get('similarity', 'N/A')}",
        f"名称:     {p.get('title', 'N/A')}",
        f"申请人:   {p.get('applicant', 'N/A')}",
        f"IPC:      {normalize_ipc_display(p.get('ipcs', 'N/A'))}",
        f"申请日:   {p.get('appdate', 'N/A')}  公开日: {p.get('pubdate', 'N/A')}",
    ]
    abstract = p.get("abstract", "")
    if abstract:
        lines.append(f"摘要:     {abstract[:200]}{'...' if len(abstract) > 200 else ''}")
    if show_figures:
        lines.append(_format_figures_text(p, indent="  "))
    return "\n".join(lines)


# ── CLI 入口 ──────────────────────────────────────────────────

class ClientResponseError(ValueError):
    """A response was received but cannot be treated as search evidence."""


def validate_patent_response(value, require_total=False):
    if not isinstance(value, dict) or value.get("ok") is False:
        raise ClientResponseError("CLIENT_RESPONSE_FORMAT_ERROR: 专利响应不是成功对象，不能解释为0条")
    if not isinstance(value.get("patent_list"), list):
        raise ClientResponseError("CLIENT_RESPONSE_FORMAT_ERROR: 响应缺少有效patent_list，不能解释为0条")
    if require_total and (type(value.get("total")) is not int or value["total"] < 0):
        raise ClientResponseError("CLIENT_RESPONSE_FORMAT_ERROR: 响应缺少有效total，不能解释为0条")


def prepare_json_output(args, parser):
    """Reserve a fresh result path before any paid request.

    A failure leaves an explicit incomplete marker, never a previous query's
    successful result. Existing paths are not overwritten by another call.
    """
    if not args.output:
        return
    path = Path(args.output)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"ok": False, "status": "incomplete", "result": None,
                       "error": {"code": "CLI_OUTPUT_INCOMPLETE", "request_sent": None}}, handle)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        parser.error("--output 文件已存在；读取已有结果或选择新文件名，不覆盖旧结果；未发送 API 请求")
    except OSError:
        parser.error("--output 无法写入；选择可写目录；未发送 API 请求")


def emit_json_result(value, args):
    """Persist the same complete response independently of terminal streams."""
    if args.output:
        path = Path(args.output)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(value, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    if getattr(args, "quiet", False):
        rows = value.get("patent_list", value.get("results", value.get("result"))) if isinstance(value, dict) else None
        receipt = {
            "output_saved": True, "command": args.command,
            "output_file": str(Path(args.output).resolve()),
            "source_sha256": hashlib.sha256(Path(args.output).read_bytes()).hexdigest(),
            "source_status": value.get("status") if isinstance(value, dict) else None,
            "returned_count": len(rows) if isinstance(rows, list) else None,
            "total": value.get("total") if isinstance(value, dict) else None,
            "credits_charged": value.get("credits_charged") if isinstance(value, dict) else None,
            "local_cache_hit": value.get("local_cache_hit") if isinstance(value, dict) else None,
        }
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description="PatSeek 专利检索客户端",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # Bool 关键词检索
  python3 patseek_client.py bool "低空空域 AND 无人机" --page-size 5

  # Bool 检索 + 显示附图 URL
  python3 patseek_client.py bool "固态电池" --show-figures --page-size 3

  # Bool 检索 + 下载附图
  python3 patseek_client.py bool "固态电池" --figures-dir ./patent_images --page-size 3

退出码约定（脚本化调用请据此分支）：
  0  成功
  1  API/HTTP 错误（401 Key 无效、422 参数错误等）
  2  用法/输入/响应错误或 free_only 免额耗尽；先分类再处理。
     明确的本地参数拒绝可修正后重试；响应错误可能已请求上游，不盲目重发。
     中国专利用了 --market world、CC=(CN) 或 free_only 免额耗尽须修正范围/计费条件。
  3  专利未找到（patent 子命令；合法但库中无此号）
  4  重复检索被去重拦截 —— 加 --force 可立即重跑

  # 申请人限定
  python3 patseek_client.py bool "AP=(华为) 5G" --page-size 10

  # IPC + 日期
  python3 patseek_client.py bool "IPC=(H01M) AD>=2020" --page-size 10

  # 组合检索
  python3 patseek_client.py bool "AP=(比亚迪) IPC=(H01M) AD>=2020 NOT=(液态)"

  # 检索国际/外文专利（表面语法相同，结果需单独抽样验证）
  python3 patseek_client.py bool "battery management system" --market world --page-size 5

  # 限定国家/地区（仅 world 库支持，用 CC=() 前缀）
  python3 patseek_client.py bool "battery management system CC=(US)" --market world --page-size 5
  python3 patseek_client.py bool "battery management system CC=(US OR EP)" --market world --page-size 5

  # 按公开号获取专利详情（默认含发明人、法律状态、同族与引证摘要）
  python3 patseek_client.py patent CN118658342A --show-figures

  # 仅获取原有 Bool 主数据源详情
  python3 patseek_client.py patent CN118658342A --no-enrichment

  # 按公开号获取专利详情 + 下载附图
  python3 patseek_client.py patent CN114824336A --figures-dir ./figures

  # 异步语义检索
  python3 patseek_client.py semantic "新能源汽车电池管理系统"

  # 查询当前 API Key 的权限、有效期与余额
  python3 patseek_client.py key-info

  # 查询任务状态
  python3 patseek_client.py task <task_id>

  # 取消任务
  python3 patseek_client.py cancel <task_id>

  # 列出任务历史
  python3 patseek_client.py tasks --limit 5
        """,
    )
    parser.add_argument(
        "--api-key",
        default=API_KEY,
        help="PatSeek API Key (或设置环境变量 PATSEEK_API_KEY)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="跳过本地缓存，强制请求 API（仍会写入缓存与调用日志）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="跳过近似检索式去重拦截，强制执行本次检索",
    )
    parser.add_argument(
        "--no-call-log",
        action="store_true",
        help="不写入本地调用统计日志（缓存仍可正常使用）",
    )
    parser.add_argument("--json", action="store_true", help="输出完整 JSON；可放在子命令前或后")
    parser.add_argument("--output", help="将完整 JSON 写入新文件（隐含 --json，拒绝覆盖已有文件）")
    parser.add_argument("--quiet", action="store_true", help="配合 --output，仅打印文件、数量与费用回执")

    def add_common_subcommand_args(subparser):
        """允许公共参数写在子命令之前或之后，且不覆盖主解析器已经取得的值。"""
        subparser.add_argument("--api-key", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument("--no-cache", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument("--force", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument("--no-call-log", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                               help="输出完整 JSON（诊断信息在 stderr）")
        subparser.add_argument("--output", default=argparse.SUPPRESS,
                               help="将完整 JSON 写入新文件（隐含 --json）")
        subparser.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS,
                               help="配合 --output，仅打印简洁回执")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # bool 子命令
    bool_parser = subparsers.add_parser("bool", help="Bool 检索（支持 AND/OR、字段前缀 AP/IPC/PID/AN/AD/PD/NOT）")
    add_common_subcommand_args(bool_parser)
    bool_parser.add_argument("query", help='检索表达式，如 "AP=(华为) IPC=(H01M) AD>=2020"')
    bool_parser.add_argument("--page", type=int, default=1, help="页码 (默认 1)")
    bool_parser.add_argument("--page-size", type=int, default=20, help="每页条数 1-50 (默认 20)")
    bool_parser.add_argument(
        "--market", choices=["cn", "world"], default="cn",
        help="专利库: cn=中国专利(默认), world=国际/外文专利(美国/欧洲/日本/韩国/PCT等)",
    )
    bool_parser.add_argument("--show-figures", action="store_true", help="显示附图 URL")
    bool_parser.add_argument("--figures-dir", default=None, help="下载附图到此目录")

    # patent 子命令
    patent_parser = subparsers.add_parser("patent", help="按公开号/申请号获取专利详情")
    add_common_subcommand_args(patent_parser)
    patent_parser.add_argument("identifier", help="公开号或申请号，如 CN118658342A")
    patent_parser.add_argument(
        "--market", choices=["cn", "world"], default="cn",
        help="专利库: cn=中国专利(默认), world=国际/外文专利",
    )
    patent_parser.add_argument("--show-figures", action="store_true", help="显示附图 URL")
    patent_parser.add_argument("--figures-dir", default=None, help="下载附图到此目录")
    patent_parser.add_argument(
        "--no-enrichment",
        action="store_true",
        help="仅返回主 Bool 数据源详情，不调用备用详情增强",
    )

    patent_parser.add_argument("--billing-mode", choices=["auto", "free_only"], default="auto",
                              help="auto免费优先、超额付费；free_only仅免费（需--no-enrichment）")

    fast_parser = subparsers.add_parser("semantic-fast", help="快速语义检索（独立同步接口，默认估算 1 积分）")
    add_common_subcommand_args(fast_parser)
    fast_parser.add_argument("query", help="技术方案或技术问题描述")
    fast_parser.add_argument("--max-results", type=int, default=None, help="上限 1–200；省略使用服务端默认")

    # semantic 子命令
    semantic_parser = subparsers.add_parser("semantic", help="异步语义检索")
    add_common_subcommand_args(semantic_parser)
    semantic_parser.add_argument("query", help="技术方案或技术问题描述")
    semantic_parser.add_argument("--timeout", type=int, default=180, help="轮询超时秒数 (默认 180)")

    # key-info 子命令
    key_info_parser = subparsers.add_parser("key-info", help="查询当前 API Key 的权限、有效期与余额")
    add_common_subcommand_args(key_info_parser)

    # task 子命令
    task_parser = subparsers.add_parser("task", help="查询异步任务状态/结果")
    add_common_subcommand_args(task_parser)
    task_parser.add_argument("task_id", help="任务 ID")
    task_parser.add_argument("--include-partial", action="store_true", help="是否返回运行中的部分结果")

    # cancel 子命令
    cancel_parser = subparsers.add_parser("cancel", help="取消异步任务")
    add_common_subcommand_args(cancel_parser)
    cancel_parser.add_argument("task_id", help="任务 ID")

    # tasks 子命令
    tasks_parser = subparsers.add_parser("tasks", help="列出任务历史")
    add_common_subcommand_args(tasks_parser)
    tasks_parser.add_argument("--limit", type=int, default=20, help="返回条数 1-100 (默认 20)")

    capabilities_parser = subparsers.add_parser("capabilities", help="离线查询 CLI 协议能力（无需 Key，不调用 API）")
    add_common_subcommand_args(capabilities_parser)

    args = parser.parse_args()
    args.json = args.json or bool(args.output)

    if args.quiet and not args.output:
        parser.error("--quiet 需要 --output；未发送 API 请求")

    if args.json and getattr(args, "figures_dir", None):
        parser.error("--json/--output 与 --figures-dir 请分别调用；JSON 已包含原始附图字段")
    if args.command == "semantic-fast":
        if not args.query.strip():
            parser.error("query 必须为非空技术描述")
        if args.max_results is not None and not 1 <= args.max_results <= 200:
            parser.error("--max-results 必须为 1–200")

    if args.command == "capabilities":
        prepare_json_output(args, parser)
        emit_json_result({
            "skill_version": "1.9.2", "cli_contract_version": 1,
            "cli_revision": 3,
            "client_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "output_file": {"supported": True, "implies_json": True, "overwrite": False,
                            "failure_marker_status": "incomplete", "quiet_receipt": True},
            "json_flag_positions": ["before_subcommand", "after_subcommand"],
            "json_success_stdout": "single_json_document", "diagnostics": "stderr",
            "commands": {name: {"json": True, "result_field": field} for name, field in (
                ("bool", "patent_list"), ("patent", "patent_list"),
                ("semantic-fast", "results"), ("semantic", "results"),
                ("key-info", None), ("task", "result"), ("cancel", None),
                ("tasks", None), ("capabilities", "commands"))},
            "semantic": {"status_field": "status", "success_status": "succeeded",
                         "total_kind": "ranked_sample", "full_results": True},
        }, args)
        return

    if not args.api_key:
        print("错误: 未提供 PatSeek API Key", file=sys.stderr)
        print("", file=sys.stderr)
        print("请通过以下方式之一提供 API Key：", file=sys.stderr)
        print("  1. 设置环境变量：export PATSEEK_API_KEY=ps_你的Key", file=sys.stderr)
        print("  2. 使用 --api-key 参数：python3 patseek_client.py --api-key ps_你的Key ...", file=sys.stderr)
        print("", file=sys.stderr)
        print("如何获取 API Key？", file=sys.stderr)
        print("  → 访问 https://patseek.cn 注册登录", file=sys.stderr)
        print("  → 进入「个人中心 → API Key 管理」创建新 Key", file=sys.stderr)
        print("  → Key 为不透明凭证，请使用控制台生成的完整值", file=sys.stderr)
        sys.exit(1)

    prepare_json_output(args, parser)
    uncertain_operation = None
    def record_uncertain():
        if uncertain_operation is not None:
            command, market, canonical, event_id = uncertain_operation
            log_call(args.api_key, command, market, canonical, False, None,
                     disabled=args.no_call_log, event_id=event_id)
            print("[费用待核] 不将未收到回包解释为免费；按上限检查预算，禁用账本时须手动预留；核验后再重试。", file=sys.stderr)

    try:
        if args.command == "key-info":
            result = get_key_info(args.api_key)
            emit_json_result(result, args)

        elif args.command == "bool":
            show_figs = getattr(args, "show_figures", False)
            figs_dir = getattr(args, "figures_dir", None)
            market = getattr(args, "market", "cn")
            guard_china_in_world(query=args.query, market=market)
            effective_query = normalize_ipc_query(args.query) if market == "cn" else args.query
            canonical = bool_cache_identity(effective_query, market)
            key = _cache_key(args.api_key, "bool", market, args.page, args.page_size, canonical)
            result = None
            from_cache = False
            if not args.no_cache:
                cached = load_cache("bool", key, CACHE_TTL["bool"])
                if cached is not None:
                    result = cached
                    from_cache = True
                    print("[缓存命中·未扣积分] 返回近 15 分钟内的相同检索结果（如需最新数据加 --no-cache）\n", file=sys.stderr)
            if result is None:
                if not args.no_cache:
                    guard_or_exit(args.api_key, "bool", market, args.query, canonical, args.force, page=args.page)
                throttle(args.api_key, "bool")
                uncertain_operation = ("bool", market, canonical, uuid.uuid4().hex)
                result = bool_search(args.api_key, effective_query, args.page, args.page_size, market)
                if not isinstance(result, dict):
                    validate_patent_response(result, require_total=True)
                log_call(args.api_key, "bool", market, canonical, False, result.get("credits_charged"), page=args.page, disabled=args.no_call_log, event_id=uncertain_operation[3])
                uncertain_operation = None
                validate_patent_response(result, require_total=True)
                save_cache("bool", key, result, effective_query)
            validate_patent_response(result, require_total=True)
            if from_cache:
                log_call(args.api_key, "bool", market, canonical, True, 0,
                         page=args.page, disabled=args.no_call_log)
            warning = broad_result_warning(int(result.get("total", 0)))
            if warning:
                print(warning, file=sys.stderr)
            if args.json:
                emit_json_result(structured_result(result, from_cache=from_cache), args)
                if not from_cache:
                    _print_credits(result)
                if not args.no_call_log and not CALL_LOG_DISABLED:
                    print(session_summary(args.api_key), file=sys.stderr)
                return
            market_label = " [World 国际专利库]" if market == "world" else ""
            print(f"检索结果{market_label}: 共 {result['total']} 条, 第 {result['current_page']}/{result['total_pages']} 页\n")
            for i, p in enumerate(result.get("patent_list", []), 1):
                print(f"--- 第 {i} 条 ---")
                print(format_patent_brief(p, show_figures=show_figs))
                if figs_dir:
                    patent_figs_dir = os.path.join(figs_dir, p.get("pid", f"patent_{i}"))
                    saved = download_all_figures(p, patent_figs_dir)
                    if saved:
                        print(f"  附图已下载至: {patent_figs_dir} ({len(saved)} 张)")
                print()
            if not from_cache:
                _print_credits(result)
            if not args.no_call_log and not CALL_LOG_DISABLED:
                print(session_summary(args.api_key), file=sys.stderr)

        elif args.command == "patent":
            show_figs = getattr(args, "show_figures", False)
            figs_dir = getattr(args, "figures_dir", None)
            market = getattr(args, "market", "cn")
            guard_china_in_world(identifier=args.identifier, market=market)
            include_enrichment = not getattr(args, "no_enrichment", False)
            canonical = args.identifier.strip().upper()
            billing_mode = getattr(args, "billing_mode", "auto")
            pid_fallback = billing_mode == "auto" and needs_pid_detail_lookup(canonical, market)
            detail_source = "pid-bool-v190" if pid_fallback else "detail"
            cache_variant = f"{canonical}|enrichment={str(include_enrichment).lower()}|schema=v3|source={detail_source}"
            if billing_mode == "free_only":
                cache_variant += "|billing=free_only"
            key = _cache_key(args.api_key, "patent", market, 0, 0, cache_variant)
            result = None
            from_cache = False
            if not args.no_cache:
                cached = load_cache("patent", key, CACHE_TTL["patent"])
                if cached is not None:
                    result = cached
                    from_cache = True
                    print("[缓存命中·未扣积分] 返回近 12 小时内的相同专利详情（如需最新数据加 --no-cache）\n", file=sys.stderr)
                    if needs_pid_detail_lookup(canonical, market):
                        print("[编号兼容] 此缓存来自PID Bool基础全文，不含增强；法律状态/优先权须另行核验。", file=sys.stderr)
            if result is None:
                throttle(args.api_key, "patent")
                if billing_mode != "free_only":
                    uncertain_operation = ("patent", market, canonical, uuid.uuid4().hex)
                result = get_patent(
                    args.api_key,
                    args.identifier,
                    market,
                    include_enrichment=include_enrichment,
                    **({"billing_mode": billing_mode} if billing_mode != "auto" else {}),
                )
                if not isinstance(result, dict):
                    validate_patent_response(result)
                log_call(args.api_key, "patent", market, canonical, False, result.get("credits_charged"), disabled=args.no_call_log, upstream_command="bool" if pid_fallback else None, event_id=uncertain_operation[3] if uncertain_operation else None)
                uncertain_operation = None
                validate_patent_response(result)
                save_cache("patent", key, result, args.identifier)
            validate_patent_response(result)
            if from_cache:
                log_call(args.api_key, "patent", market, canonical, True, 0,
                         disabled=args.no_call_log, upstream_command="bool" if pid_fallback else None)
            if args.json:
                emit_json_result(structured_result(result, from_cache=from_cache), args)
                if not from_cache:
                    _print_credits(result)
                if not args.no_call_log and not CALL_LOG_DISABLED:
                    print(session_summary(args.api_key), file=sys.stderr)
                if not result.get("patent_list"):
                    print(f"未找到专利: {args.identifier}", file=sys.stderr)
                    sys.exit(3)
                return
            patents = result.get("patent_list", [])
            if not patents:
                # P4：未找到时用非 0 退出码，脚本化流程才能区分「查到」与「没查到」。
                # 此前 exit 0 会让调用方把「未找到」静默当成功继续走。
                print(f"未找到专利: {args.identifier}", file=sys.stderr)
                sys.exit(3)
            else:
                p = patents[0]
                print(f"公开号:   {p.get('pid', 'N/A')}")
                print(f"申请号:   {p.get('appnum', 'N/A')}")
                print(f"名称:     {p.get('title', 'N/A')}")
                print(f"申请人:   {p.get('applicant', 'N/A')}")
                print(f"IPC:      {normalize_ipc_display(p.get('ipcs', 'N/A'))}")
                print(f"申请日:   {p.get('appdate', 'N/A')}")
                print(f"公开日:   {p.get('pubdate', 'N/A')}")
                # P2：原读顶层 `cited_cnt`（API 响应中根本不存在该键）⇒ 恒为 N/A，
                # 与文末「关系摘要」的「被引 N」自相矛盾。正确值在 enrichment.cited_by_count，
                # 且需区分「确为 0」与「无数据」（0 不能显示成 N/A）。
                _cited = (p.get("enrichment") or {}).get("cited_by_count")
                print(f"被引次数: {'N/A' if _cited is None else _cited}")
                print(f"\n摘要:\n{p.get('abstract', 'N/A')}")
                # P3：enrichment 摘要（含法律状态/发明人/同族/PDF）前移到长文本之前，
                # 避免被 2000 字说明书埋掉——FTO 的 legal_status 是最不能漏看的字段。
                enrichment_summary = format_enrichment_summary(p)
                if enrichment_summary:
                    print(f"\n{enrichment_summary}")
                print(f"\n权利要求:\n{p.get('claims', 'N/A')}")
                description = p.get("description") or ""
                if description:
                    print(f"\n说明书（文本摘要展示；--json 获取完整正文）:\n{description[:2000]}{'...' if len(description) > 2000 else ''}")
                else:
                    print("\n说明书: 本次响应未提供说明书正文；必要时核对 PID Bool 或官源")
                if show_figs:
                    print(f"\n{_format_figures_text(p)}")
                if figs_dir:
                    patent_figs_dir = os.path.join(figs_dir, p.get("pid", args.identifier))
                    saved = download_all_figures(p, patent_figs_dir)
                    if saved:
                        print(f"\n附图已下载至: {patent_figs_dir} ({len(saved)} 张)")
            if not from_cache:
                _print_credits(result)
            if not args.no_call_log and not CALL_LOG_DISABLED:
                print(session_summary(args.api_key), file=sys.stderr)

        elif args.command == "semantic-fast":
            canonical = fast_request_identity(args.query, args.max_results)
            # no-store: do not persist responses; --no-cache is a no-op here.
            guard_or_exit(args.api_key, "semantic_fast", "single_source", args.query, canonical, args.force)
            throttle(args.api_key, "semantic_fast")
            uncertain_operation = ("semantic_fast", "single_source", canonical, uuid.uuid4().hex)
            result = semantic_search_fast(args.api_key, args.query, args.max_results)
            log_call(args.api_key, "semantic_fast", "single_source", canonical, False,
                     result.get("credits_charged"), disabled=args.no_call_log, event_id=uncertain_operation[3])
            uncertain_operation = None
            if args.json:
                emit_json_result(result, args)
            else:
                print(f"快速语义结果: {len(result['results'])} 条；按上游相关度顺序，未提供相似度分值")
                for i, patent in enumerate(result["results"], 1):
                    print(f"\n--- 排名 {i} ---")
                    print(format_semantic_patent_brief(patent))
                print("\n元数据: " + json.dumps(result["meta"], ensure_ascii=False))
            _print_credits(result)
            if not args.no_call_log and not CALL_LOG_DISABLED:
                print(session_summary(args.api_key), file=sys.stderr)

        elif args.command == "semantic":
            canonical = canonical_query(args.query)
            key = _cache_key(args.api_key, "semantic", "cn", 0, 0, canonical)
            results = None
            from_cache = False
            if not args.no_cache:
                cached = load_cache("semantic", key, CACHE_TTL["semantic"])
                if cached is not None:
                    results = cached
                    from_cache = True
                    print("[缓存命中·未扣积分] 返回近 60 分钟内的相同语义检索结果（如需最新数据加 --no-cache）", file=sys.stderr)

            if results is None and not pending_semantic(args.api_key, canonical):
                if not args.no_cache:
                    guard_or_exit(args.api_key, "semantic", "cn", args.query, canonical, args.force)
                throttle(args.api_key, "semantic")
            # 语义检索：提交时打印积分信息
            submit_charged = 0
            submit_data = {}
            task_data = {}
            task_id = None
            resumed = False
            if results is None:
                pending = pending_semantic(args.api_key, canonical)
                resumed = bool(pending and pending.get("task_id")
                               and pending.get("status") not in {"failed", "cancelled"})
                submit_data = durable_semantic_submit(args.api_key, args.query, canonical, force=args.force, disabled=args.no_call_log)
                print(json.dumps(submit_data, ensure_ascii=False), file=sys.stderr)
                _print_credits(submit_data)
                submit_charged = submit_data.get("credits_charged")
                # Submission can be billed even if polling later fails or
                # times out. Record it before any task status read.
                log_call(args.api_key, "semantic", "cn", canonical, False,
                         submit_charged, disabled=args.no_call_log, event_id=submit_data["event_id"])
                task_id = submit_data["task_id"]
                status = submit_data["status"]

                if status == "succeeded":
                    task_data = query_task(args.api_key, task_id)
                    results = task_data.get("result", [])
                else:
                    # 轮询
                    elapsed = 0
                    while elapsed < args.timeout:
                        interval = task_poll_interval(elapsed)
                        time.sleep(interval)
                        elapsed += interval
                        task_data = query_task(args.api_key, task_id, include_partial=True)
                        status = task_data["status"]
                        received = task_data.get("progress", {}).get("received", 0)
                        print(f"  [{elapsed}s] status={status}, received={received}", file=sys.stderr)
                        if status == "succeeded":
                            results = task_data.get("result", [])
                            break
                        elif status in ("failed", "cancelled"):
                            finish_semantic(args.api_key, canonical, status, task_data.get("credits_charged"), disabled=args.no_call_log)
                            raise RuntimeError(f"语义检索任务{status}: {task_data.get('error') or '未提供原因'}")
                    else:
                        raise TimeoutError(f"语义检索轮询超时（{args.timeout}s），不能将失败解释为 0 条结果")

                finish_semantic(args.api_key, canonical, "succeeded", task_data.get("credits_charged"), disabled=args.no_call_log)
                # 仅在成功且有结果时写入缓存，避免把失败/超时的空结果缓存住
                if results:
                    save_cache("semantic", key, results, args.query)

            if from_cache:
                log_call(args.api_key, "semantic", "cn", canonical, True, 0,
                         disabled=args.no_call_log)
            if args.json:
                # Keep legacy list caches/Python API intact; the CLI envelope
                # exposes all candidates and never confuses a sample with a
                # database population. A resumed task is not a new submission.
                task_charged = task_data.get("credits_charged")
                if task_charged is None:
                    task_charged = submit_charged
                emit_json_result({
                    "command": "semantic", "status": "succeeded", "query": args.query,
                    "task_id": task_id, "results": results, "total": len(results),
                    "total_kind": "ranked_sample", "source": "semantic",
                    "meta": {"returned_count": len(results)},
                    "local_cache_hit": from_cache, "cache_hit": from_cache,
                    "resumed": resumed,
                    "credits_charged": 0 if from_cache or resumed else task_charged,
                    "task_credits_charged": None if from_cache else task_charged,
                    "credits_remaining": task_data.get("credits_remaining", submit_data.get("credits_remaining")),
                }, args)
            else:
                print(f"\n语义检索完成，共 {len(results)} 条结果\n")
                for i, p in enumerate(results[:20], 1):
                    print(f"--- 第 {i} 条 (相似度 {p.get('similarity', 'N/A')}%) ---")
                    print(format_semantic_patent_brief(p))
                    print()
                if len(results) > 20:
                    print(f"... 还有 {len(results) - 20} 条结果未显示")
            if not args.no_call_log and not CALL_LOG_DISABLED:
                print(session_summary(args.api_key), file=sys.stderr)

        elif args.command == "task":
            result = query_task(args.api_key, args.task_id, args.include_partial)
            emit_json_result(result, args)

        elif args.command == "cancel":
            result = cancel_task(args.api_key, args.task_id)
            emit_json_result(result, args)

        elif args.command == "tasks":
            result = list_tasks(args.api_key, args.limit)
            emit_json_result(result, args)

        elif args.command == "account":
            result = get_account(args.api_key)
            emit_json_result(result, args)

    except requests.exceptions.HTTPError as e:
        resp = e.response
        status = resp.status_code
        if status >= 500:
            record_uncertain()
        try:
            body = resp.json()
        except Exception:
            body = resp.text
        safe_body = str(body).replace(args.api_key, "[REDACTED]")
        print(f"HTTP 错误 {status}: {safe_body}", file=sys.stderr)
        if status == 401:
            print("", file=sys.stderr)
            print("提示: API Key 无效或已过期", file=sys.stderr)
            print("  → 请访问 https://patseek.cn 登录后检查 Key 状态", file=sys.stderr)
            print("  → 或在「个人中心 → API Key 管理」中重新创建 Key", file=sys.stderr)
            print("", file=sys.stderr)
            print("[重要] API Key 失效后，必须停止检索并询问用户选择：", file=sys.stderr)
            print("  1. 更新 API Key（到 https://patseek.cn 获取）", file=sys.stderr)
            print("  2. 改用互联网引擎检索（需用户确认，且报告须标注来源差异）", file=sys.stderr)
            print("  禁止自行转向 Google/互联网检索，必须由用户决定。", file=sys.stderr)
        elif status == 402:
            print("", file=sys.stderr)
            print("提示: 积分不足，无法完成本次请求", file=sys.stderr)
            print("  → 请访问 https://patseek.cn 登录后充值积分", file=sys.stderr)
            print("  → 或在「个人中心」查看积分余额", file=sys.stderr)
            print("", file=sys.stderr)
            print("[重要] 积分不足时，必须停止检索并询问用户选择：", file=sys.stderr)
            print("  1. 充值积分后继续使用 PatSeek", file=sys.stderr)
            print("  2. 改用互联网引擎检索（需用户确认，且报告须标注来源差异）", file=sys.stderr)
            print("  禁止自行转向 Google/互联网检索，必须由用户决定。", file=sys.stderr)
        elif status == 403:
            print("", file=sys.stderr)
            print("提示: 该 API Key 已被禁用", file=sys.stderr)
            print("  → 请访问 https://patseek.cn 联系平台管理员", file=sys.stderr)
            print("", file=sys.stderr)
            print("[重要] Key 被禁用时，必须停止检索并询问用户选择：", file=sys.stderr)
            print("  1. 联系管理员解禁或创建新 Key", file=sys.stderr)
            print("  2. 改用互联网引擎检索（需用户确认，且报告须标注来源差异）", file=sys.stderr)
            print("  禁止自行转向 Google/互联网检索，必须由用户决定。", file=sys.stderr)
        sys.exit(1)
    except requests.exceptions.Timeout:
        record_uncertain()
        print("请求超时", file=sys.stderr)
        sys.exit(1)
    except requests.exceptions.ConnectionError:
        record_uncertain()
        print("连接失败，请检查网络", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        if isinstance(e, (requests.exceptions.JSONDecodeError, ClientResponseError)):
            record_uncertain()
        print(f"输入或响应错误: {e}", file=sys.stderr)
        sys.exit(2)
    except (TimeoutError, RuntimeError) as e:
        record_uncertain()
        print(f"任务失败: {e}", file=sys.stderr)
        sys.exit(1)
    except OSError:
        record_uncertain()
        print("本地文件写入失败；请求可能已完成，请核对缓存/原任务/费用日志，不盲目重发付费请求。", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
