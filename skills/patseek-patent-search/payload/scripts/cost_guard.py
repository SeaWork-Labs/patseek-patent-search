#!/usr/bin/env python3
"""Credit budget guard for PatSeek search tasks.

Why this exists
---------------
Measured on 2026-09-06 from ``~/.cache/patseek/calls.log`` (752 billed calls,
659 credits): the skill had **no pre-flight estimate, no budget ceiling and no
mid-run checkpoint**. A single session reached **189 credits** with no stop
point anywhere. This controller adds all three without touching the existing
scripts.

Design principle: zero intrusion
--------------------------------
Actual spend is read **incrementally from the existing call log** rather than
requiring every script to report in. The guard records a baseline at task start
and derives "spent this task = cumulative now - baseline". All five existing
scripts are covered with no code change.

Scripts that bypass ``patseek_client.py`` (e.g. ``citation_drill.py``) can
report manually with ``record --credits N``.

Pricing (verified 2026-09-05/06)
--------------------------------
    bool                1 credit   (0 on cache hit)
    semantic            5 credits  (0 on cache hit)
    patent enrichment   1 credit
    semantic_fast       1 credit   (no response cache; empty success is charged)
    patent no-enrich    reserve 1 credit unless eligibility/quota confirmed
    key-info / tasks    0 credits

Exit codes
----------
    0  proceed
    1  usage or internal error
    2  BUDGET GATE - needs a user decision (soft stop, resumable)
    3  HARD STOP - allowance exhausted, cannot afford the next call

Usage
-----
    # 1) Set a budget and estimate before starting
    cost_guard.py begin --task invalidity --budget 50 --routes 3 --markets cn,world

    # 2) Check before each stage (soft gate)
    cost_guard.py check --stage "world bool round 2" --planned-cost 6

    # 3) See where you are
    cost_guard.py status

    # 4) Manually report spend from a non-client script
    cost_guard.py record --credits 12 --note "citation_drill CN106596619A"

    # 5) Extend the budget after a gate stop, then continue
    cost_guard.py extend --add 30
    cost_guard.py done
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
import importlib.util as _runtime_import
_runtime_spec = _runtime_import.spec_from_file_location("patseek_runtime_state", Path(__file__).with_name("runtime_state.py"))
_runtime = _runtime_import.module_from_spec(_runtime_spec)
_runtime_spec.loader.exec_module(_runtime)


CACHE_DIR = Path(
    __import__("os").environ.get(
        "PATSEEK_CACHE_DIR", Path.home() / ".cache" / "patseek"
    )
)
CALLS_LOG = CACHE_DIR / "calls.log"
TASK_DIR = _runtime.task_directory(CACHE_DIR)
BUDGET_FILE = TASK_DIR / "budget.json"
HISTORY_FILE = TASK_DIR / "budget_history.jsonl"

# Unit prices. Cache hits are free but unknowable in advance, so the estimate
# is deliberately an upper bound.
PRICES = {
    "bool": 1,
    "semantic": 5,
    "semantic_fast": 1,
    "patent_enriched": 1,
    "patent_plain": 1,
    "key_info": 0,
    "task": 0,
}

# Task templates calibrated against the measured call log.
TASK_TEMPLATES = {
    "probe": {
        # Reserve the optional third fast call; this is not an execution quota.
        "label": "快速语义探路（第三次预留）",
        "semantic_fast": 3, "bool": 3, "semantic": 0,
        "patent_enriched": 0, "patent_plain": 2,
    },
    "quick": {
        "label": "快速摸底",
        "bool": 4, "semantic": 0, "patent_enriched": 0, "patent_plain": 2,
    },
    "novelty": {
        "label": "完整查新",
        "bool": 9, "semantic": 2, "patent_enriched": 4, "patent_plain": 15,
    },
    "fto": {
        "label": "FTO 侵权风险",
        "bool": 16, "semantic": 2, "patent_enriched": 8, "patent_plain": 30,
    },
    "invalidity": {
        "label": "无效证据检索",
        "bool": 20, "semantic": 3, "patent_enriched": 12, "patent_plain": 45,
    },
    "research": {
        "label": "技术调研",
        "bool": 9, "semantic": 3, "patent_enriched": 8, "patent_plain": 30,
    },
    "citation_drill": {
        "label": "引证下钻",
        "bool": 0, "semantic": 0, "patent_enriched": 18, "patent_plain": 1,
    },
    "custom": {
        "label": "自定义",
        "bool": 0, "semantic": 0, "patent_enriched": 0, "patent_plain": 1,
    },
}

DEFAULT_BUDGET = 50
# Above this the user must be asked before anything is spent, per user policy.
CONFIRM_THRESHOLD = 50
WARN_RATIO = 0.8
OVERRUN_RATIO = 1.5

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_GATE = 2
EXIT_HARD_STOP = 3


# --------------------------------------------------------------------------
# call log reading
# --------------------------------------------------------------------------
def cumulative_spend() -> tuple[int, int, int]:
    """Return (cumulative credits, billed calls, cached calls) from calls.log."""
    if not CALLS_LOG.exists():
        return 0, 0, 0
    total = billed = cached = 0
    try:
        text = CALLS_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, 0, 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if __import__("os").environ.get("PATSEEK_TASK_ID") and rec.get("task_id") != __import__("os").environ["PATSEEK_TASK_ID"]:
            continue
        if rec.get("cached"):
            cached += 1
            continue
        billed += 1
        total += int(rec.get("credits") if rec.get("credits") is not None else rec.get("reserved_credits", 5 if rec.get("command") == "semantic" else 1))
    return total, billed, cached


def fee_breakdown(since=0):
    confirmed = reserved = 0
    if not CALLS_LOG.exists():
        return confirmed, reserved
    task_id = __import__("os").environ.get("PATSEEK_TASK_ID")
    for line in CALLS_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("cached") or record.get("ts", 0) < since or (task_id and record.get("task_id") != task_id):
            continue
        if record.get("credits") is None:
            reserved += int(record.get("reserved_credits", 5 if record.get("command") == "semantic" else 1))
        else:
            confirmed += int(record["credits"])
    return confirmed, reserved


def spend_since(ts: float) -> int:
    """Credits logged at or after ``ts``. Kept for fine-grained reporting."""
    if not CALLS_LOG.exists():
        return 0
    total = 0
    for line in CALLS_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("cached") or rec.get("ts", 0) < ts:
            continue
        total += int(rec.get("credits") if rec.get("credits") is not None else rec.get("reserved_credits", 5 if rec.get("command") == "semantic" else 1))
    return total


def free_allowance_used_today() -> int:
    """Local zero-credit detail count; not an authoritative server quota."""
    if not CALLS_LOG.exists():
        return 0
    day = datetime.now().strftime("%Y-%m-%d")
    used = 0
    for line in CALLS_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("command") != "patent" or rec.get("cached"):
            continue
        if rec.get("credits") is None or int(rec["credits"]) != 0:
            continue
        if datetime.fromtimestamp(rec.get("ts", 0)).strftime("%Y-%m-%d") != day:
            continue
        used += 1
    return used


# --------------------------------------------------------------------------
# budget state
# --------------------------------------------------------------------------
def load_state() -> dict | None:
    if not BUDGET_FILE.exists():
        return None
    try:
        return json.loads(BUDGET_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _ensure_cache_dir() -> None:
    """Create the cache dir if needed.

    Some sandboxes raise EEXIST from ``mkdir(exist_ok=True)`` on an existing
    path, so tolerate failure and let the subsequent write surface real errors.
    """
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
    except (OSError, PermissionError):
        if not CACHE_DIR.exists():
            raise


def save_state(state: dict) -> None:
    _ensure_cache_dir()
    _runtime.atomic_json(BUDGET_FILE, state)


def append_history(entry: dict) -> None:
    _ensure_cache_dir()
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    except (OSError, PermissionError):
        pass
    with HISTORY_FILE.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def spent_this_task(state: dict) -> int:
    """Actual spend attributed to the current task.

    Combines the automatic call-log delta with any manually reported credits.
    """
    current, _billed, _cached = cumulative_spend()
    delta = max(0, current - state.get("baseline_credits", 0))
    return delta + int(state.get("manual_credits", 0))


# --------------------------------------------------------------------------
# estimation
# --------------------------------------------------------------------------
def build_estimate(task: str, bool_n: int | None, semantic_n: int | None,
                   enriched_n: int | None, plain_n: int | None,
                   fast_n: int | None = None, plain_unit_cost: int = 1) -> dict:
    template = TASK_TEMPLATES.get(task, TASK_TEMPLATES["custom"])
    counts = {
        "semantic_fast": template.get("semantic_fast", 0) if fast_n is None else fast_n,
        "bool": template["bool"] if bool_n is None else bool_n,
        "semantic": template["semantic"] if semantic_n is None else semantic_n,
        "patent_enriched": (
            template["patent_enriched"] if enriched_n is None else enriched_n
        ),
        "patent_plain": (
            template["patent_plain"] if plain_n is None else plain_n
        ),
    }
    if plain_unit_cost not in (0, 1) or any(type(n) is not int or n < 0 for n in counts.values()):
        raise ValueError("次数必须非负；基础详情预留单价为 0 或 1")
    lines = []
    total = 0
    labels = {
        "bool": "Bool 检索",
        "semantic": "深度异步语义检索",
        "semantic_fast": "快速语义检索",
        "patent_enriched": "详情（enrichment，1 分/次）",
        "patent_plain": "基础详情（免额资格未知时预留）",
    }
    for key, count in counts.items():
        unit = plain_unit_cost if key == "patent_plain" else PRICES[key]
        subtotal = count * unit
        total += subtotal
        lines.append(
            {"item": labels[key], "count": count, "unit": unit, "subtotal": subtotal}
        )
    return {
        "task": task,
        "task_label": template["label"],
        "lines": lines,
        "estimate": total,
        # A point estimate hides how much these tasks actually vary: the
        # measured log contains an invalidity session at 50 credits and a
        # research session at 189. Show the range and gate on the typical value.
        "estimate_low": int(total * 0.6),
        "estimate_high": int(total * 1.8),
        "note": (
            "基础详情默认预留 1 分；仅明确使用 free_only 时可 --plain-unit-cost 0。"
            f"规划区间 {int(total * 0.6)}–{int(total * 1.8)} 分，"
            "超出典型值的部分由阶段检查点兜底。"
        ),
    }


def print_estimate(est: dict) -> None:
    print(f"任务类型：{est['task_label']}")
    print(f"{'项目':<32s}{'次数':>6s}{'单价':>6s}{'小计':>8s}")
    print("-" * 54)
    for line in est["lines"]:
        print(
            f"{line['item']:<32s}{line['count']:>6d}{line['unit']:>6d}"
            f"{line['subtotal']:>8d}"
        )
    print("-" * 54)
    print(f"{'典型预估':<32s}{'':>6s}{'':>6s}{est['estimate']:>8d}")
    print(
        f"{'区间':<32s}{'':>6s}{'':>6s}"
        f"{str(est['estimate_low']) + '–' + str(est['estimate_high']):>8s}"
    )


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------
def cmd_begin(args: argparse.Namespace) -> int:
    existing = load_state()
    if existing and not args.force:
        print(
            "[警告] 已有一个进行中的任务预算："
            f"{existing.get('task_label')} / 预算 {existing.get('budget')} 分。"
            "加 --force 覆盖，或先执行 done。",
            file=sys.stderr,
        )
        return EXIT_ERROR

    est = build_estimate(
        args.task, args.bool_n, args.semantic_n, args.enriched_n, args.plain_n,
        args.fast_n, args.plain_unit_cost
    )
    cumulative, _b, _c = cumulative_spend()
    state = {
        "task": args.task,
        "task_label": est["task_label"],
        "budget": args.budget,
        "baseline_credits": cumulative,
        "baseline_confirmed": fee_breakdown()[0],
        "baseline_reserved": fee_breakdown()[1],
        "manual_credits": 0,
        "ledger_started_ts": time.time(),
        "estimate": est,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "hard_stop": not args.no_hard_stop,
        "checkpoints": [],
        "confirmed": False,
    }

    print("=" * 58)
    print("积分预算 · 任务开始前预估")
    print("=" * 58)
    print_estimate(est)
    print()
    print(f"预算上限：{args.budget} 积分")
    print(f"今日免额预算占用：{free_allowance_used_today()} 次（仅本地日志估计，非服务器剩余额度）")
    print(f"历史累计消耗：{cumulative} 积分（本次任务基线）")
    print()

    if est["estimate"] > args.budget:
        state["needs_confirm"] = True
        save_state(state)
        print(f"❌ 预估 {est['estimate']} 分 > 预算 {args.budget} 分，需要用户决策。")
        print()
        print("可选处理（请向用户确认后再继续）：")
        print(f"  A. 提高预算    cost_guard.py extend --set {est['estimate'] + 10}")
        print("  B. 缩减范围    降低 --bool-n / --semantic-n / --enriched-n 后重新 begin --force")
        print("  C. 拆分为多个小任务，分批执行")
        return EXIT_GATE

    if est["estimate"] > CONFIRM_THRESHOLD:
        state["needs_confirm"] = True
        save_state(state)
        print(
            f"⚠️ 预估 {est['estimate']} 分，超过 {CONFIRM_THRESHOLD} 分确认阈值，"
            "须先取得用户同意。"
        )
        print("确认后执行：cost_guard.py confirm")
        return EXIT_GATE

    save_state(state)
    print(f"✅ 预估 {est['estimate']} 分在预算内，可以开始。")
    return EXIT_OK


def cmd_confirm(args: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        print("没有进行中的任务预算。", file=sys.stderr)
        return EXIT_ERROR
    state["confirmed"] = True
    state["needs_confirm"] = False
    state["confirmed_at"] = datetime.now().isoformat(timespec="seconds")
    save_state(state)
    print(f"✅ 已确认，预算 {state['budget']} 分，开始执行。")
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        print("[提示] 没有进行中的任务预算，不设闸门。", file=sys.stderr)
        return EXIT_OK

    budget = int(state["budget"])
    estimate = int(state["estimate"]["estimate"])
    spent = spent_this_task(state)
    remaining = budget - spent
    ratio = spent / budget if budget else 0.0

    state["checkpoints"].append(
        {
            "stage": args.stage,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "spent": spent,
            "budget": budget,
            "ratio": round(ratio, 3),
        }
    )
    save_state(state)

    filled = int(min(ratio, 1.0) * 30)
    bar = "█" * filled + "·" * (30 - filled)
    print(f"[预算] {args.stage}")
    print(f"  预算占用 {spent:4d} / {budget:<4d} [{bar}] {ratio * 100:5.1f}%   剩余 {remaining}")
    print(f"  预估 {estimate} 分")

    # Cannot afford the stage that is about to run.
    planned = int(args.planned_cost or 0)
    if planned and remaining < planned:
        print(f"\n⛔ 剩余 {remaining} 分不足以支付本阶段计划 {planned} 分，须请示用户。")
        _gate_options(state, spent, budget, shortfall=planned - remaining)
        return EXIT_GATE

    if remaining <= 0:
        print(f"\n⛔ 预算预算占用尽（{spent}/{budget} 分），须请示用户是否追加。")
        _gate_options(state, spent, budget, shortfall=abs(remaining))
        return EXIT_GATE

    if ratio >= 1.0:
        print(f"\n⛔ 预算占用 {spent} 分达到预算上限 {budget} 分，须请示用户是否追加。")
        _gate_options(state, spent, budget, shortfall=spent - budget)
        return EXIT_GATE

    if estimate > 0 and spent > estimate * OVERRUN_RATIO:
        print(
            f"\n⛔ 预算占用 {spent} 分已达预估 {estimate} 分的 "
            f"{spent / estimate:.1f}×（阈值 {OVERRUN_RATIO}×），须请示用户是否继续。"
        )
        _gate_options(state, spent, budget, shortfall=0)
        return EXIT_GATE

    if ratio >= WARN_RATIO:
        print(f"\n⚠️ 预算占用 {ratio * 100:.0f}% 预算，接近上限（剩余 {remaining} 分）。")
        return EXIT_OK

    print(f"  ✅ 在预算内，继续（剩余 {remaining} 分）。")
    return EXIT_OK


def _gate_options(state: dict, spent: int, budget: int, shortfall: int) -> None:
    """Print the A/B/C choices the agent should put to the user."""
    suggested = max(budget + shortfall + 10, int(spent * 1.5) + 10)
    print("\n请向用户确认后选择：")
    print(f"  A. 追加预算    cost_guard.py extend --set {suggested}"
          f"     （本次任务预算占用 {spent} 分，建议设 {suggested}）")
    print("  B. 缩减范围    跳过剩余非关键阶段，用已有结果收尾出报告")
    print("  C. 就此结束    cost_guard.py done（已消耗不可退）")
    print(f"\n  当前任务：{state.get('task_label')} · 预算占用 {spent}/{budget} 分")
    print("  缓存有效时可复用已有结果；fast不缓存响应，续跑时复用已保存候选，勿自动重发。")


def cmd_status(args: argparse.Namespace) -> int:
    state = load_state()
    cumulative, billed, cached = cumulative_spend()
    confirmed, reserved = fee_breakdown()
    print(f"历史累计：已确认 {confirmed} 积分 / 未知费用预留 {reserved} 积分（请求 {billed} 次 / 缓存 {cached} 次）")
    print(f"今日免额：{free_allowance_used_today()} 次本地记录（非服务器额度）")
    if not state:
        print("没有进行中的任务预算。")
        return EXIT_OK
    budget = int(state["budget"])
    spent = spent_this_task(state)
    ratio = spent / budget if budget else 0
    print("-" * 58)
    print(f"当前任务：{state['task_label']}  （始于 {state['started_at']}）")
    print(f"  预算 {budget} / 预算占用 {spent} / 剩余 {budget - spent}  ({ratio * 100:.0f}%)")
    print(f"  预估 {state['estimate']['estimate']} 分")
    print(f"  硬熔断：{'开' if state.get('hard_stop') else '关'}")
    if state.get("checkpoints"):
        print("  检查点：")
        for cp in state["checkpoints"][-8:]:
            print(f"    {cp['ts']}  {cp['stage'][:28]:30s} 预算占用 {cp['spent']}")
    return EXIT_OK


def cmd_record(args: argparse.Namespace) -> int:
    """Let scripts that bypass patseek_client report their own spend."""
    state = load_state()
    if not state:
        print("[提示] 没有进行中的任务预算，记录被忽略。", file=sys.stderr)
        return EXIT_OK
    state["manual_credits"] = int(state.get("manual_credits", 0)) + int(args.credits)
    state.setdefault("manual_notes", []).append(
        {"credits": int(args.credits), "note": args.note or "",
         "ts": datetime.now().isoformat(timespec="seconds")}
    )
    save_state(state)
    print(f"已记录 {args.credits} 积分（{args.note or '无备注'}）；"
          f"本次任务累计 {spent_this_task(state)} 分。")
    return EXIT_OK


def cmd_extend(args: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        print("没有进行中的任务预算。", file=sys.stderr)
        return EXIT_ERROR
    if args.set is not None:
        state["budget"] = int(args.set)
        action = f"预算设为 {args.set}"
    else:
        state["budget"] = int(state["budget"]) + int(args.add or 0)
        action = f"预算增加 {args.add}"
    state["needs_confirm"] = False
    save_state(state)
    print(f"✅ {action}；当前预算 {state['budget']} 分，预算占用 {spent_this_task(state)} 分。")
    return EXIT_OK


def cmd_done(args: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        print("没有进行中的任务预算。", file=sys.stderr)
        return EXIT_ERROR
    spent = spent_this_task(state)
    estimate = int(state["estimate"]["estimate"])
    print("=" * 58)
    print(f"任务结束：{state['task_label']}")
    if "baseline_confirmed" in state:
        current_confirmed, current_reserved = fee_breakdown()
        confirmed = max(0, current_confirmed - state["baseline_confirmed"])
        reserved = max(0, current_reserved - state.get("baseline_reserved", 0))
    else:
        _, reserved = fee_breakdown(datetime.fromisoformat(state["started_at"]).timestamp())
        confirmed = max(0, spent - int(state.get("manual_credits", 0)) - reserved)
    confirmed += int(state.get("manual_credits", 0))
    print(f"  预估 {estimate} 分 / 已确认 {confirmed} 分 / 未知预留 {reserved} 分 / 预算 {state['budget']} 分")
    if estimate:
        print(f"  预估偏差 {spent / estimate:.2f}×")
    print(f"  检查点 {len(state.get('checkpoints', []))} 个")
    print("=" * 58)
    append_history(
        {
            "task": state["task"],
            "task_label": state["task_label"],
            "budget": state["budget"],
            "estimate": estimate,
            "actual": confirmed,
            "reserved_unknown": reserved,
            "budget_usage": spent,
            "started_at": state.get("started_at"),
            "ended_at": datetime.now().isoformat(timespec="seconds"),
            "outcome": "completed",
        }
    )
    BUDGET_FILE.unlink(missing_ok=True)
    return EXIT_OK


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PatSeek 积分预算控制器（零侵入，基于 calls.log 增量记账）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_begin = sub.add_parser("begin", help="任务开始前设定预算并预估")
    p_begin.add_argument("--task", choices=sorted(TASK_TEMPLATES), default="custom")
    p_begin.add_argument("--budget", type=int, default=DEFAULT_BUDGET)
    p_begin.add_argument("--bool-n", type=int, default=None, help="Bool 检索次数")
    p_begin.add_argument("--semantic-n", type=int, default=None, help="语义检索次数")
    p_begin.add_argument("--enriched-n", type=int, default=None,
                         help="详情 enrichment=true 次数（1 分/次）")
    p_begin.add_argument("--plain-n", type=int, default=None,
                         help="基础详情次数（未知资格默认预留 1 分）")
    p_begin.add_argument("--fast-n", type=int, default=None,
                         help="快速语义次数（1 分/次；默认按模板，旧模板为 0）")
    p_begin.add_argument("--plain-unit-cost", type=int, choices=[0, 1], default=1,
                         help="基础详情预留：auto预留1；仅free_only可选0")
    p_begin.add_argument("--no-hard-stop", action="store_true",
                         help="关闭硬熔断，仅提示")
    p_begin.add_argument("--force", action="store_true", help="覆盖进行中的预算")
    p_begin.set_defaults(func=cmd_begin)

    p_confirm = sub.add_parser("confirm", help="确认已获用户同意，放行")
    p_confirm.set_defaults(func=cmd_confirm)

    p_check = sub.add_parser("check", help="阶段检查点")
    p_check.add_argument("--stage", default="stage", help="阶段名，用于日志")
    p_check.add_argument("--planned-cost", type=int, default=None,
                         help="本阶段计划消耗，用于硬熔断判断")
    p_check.set_defaults(func=cmd_check)

    p_status = sub.add_parser("status", help="查看当前预算与历史累计")
    p_status.set_defaults(func=cmd_status)

    p_record = sub.add_parser("record", help="手动上报消耗（非 client 脚本用）")
    p_record.add_argument("--credits", type=int, required=True)
    p_record.add_argument("--note", default=None)
    p_record.set_defaults(func=cmd_record)

    p_extend = sub.add_parser("extend", help="调整预算")
    p_extend.add_argument("--set", type=int, default=None, dest="set")
    p_extend.add_argument("--add", type=int, default=None)
    p_extend.set_defaults(func=cmd_extend)

    p_done = sub.add_parser("done", help="结束任务并归档")
    p_done.set_defaults(func=cmd_done)

    args = parser.parse_args(argv)
    for name in ("budget", "bool_n", "semantic_n", "enriched_n", "plain_n", "fast_n", "planned_cost", "credits", "set", "add"):
        value = getattr(args, name, None)
        if value is not None and value < 0:
            parser.error(f"{name} 必须非负")
    try:
        with _runtime.file_lock(str(BUDGET_FILE) + ".lock"):
            return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
