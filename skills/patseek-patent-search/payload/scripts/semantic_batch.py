#!/usr/bin/env python3
"""Run independent PatSeek semantic angles serially with durable checkpoints."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import math
import importlib.util
import json
import os
import re
import time
from pathlib import Path

_runtime_spec = importlib.util.spec_from_file_location("batch_runtime", Path(__file__).with_name("runtime_state.py"))
_runtime = importlib.util.module_from_spec(_runtime_spec)
_runtime_spec.loader.exec_module(_runtime)


CLIENT_PATH = Path(__file__).with_name("patseek_client.py")
MIN_SUBMIT_INTERVAL = 60.0


def load_client():
    spec = importlib.util.spec_from_file_location("patseek_batch_client", CLIENT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


def load_tasks(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("任务文件为空")
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            payload = payload.get("tasks")
        tasks = payload if isinstance(payload, list) else None
    except json.JSONDecodeError:
        tasks = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("任务文件必须是JSON数组、含tasks的对象或JSONL")
    seen = set()
    normalized = []
    for index, task in enumerate(tasks, 1):
        if not isinstance(task, dict):
            raise ValueError(f"第{index}项不是对象")
        task_id = str(task.get("id") or "").strip()
        query = str(task.get("query") or "").strip()
        if not task_id or not query:
            raise ValueError(f"第{index}项必须包含非空id和query")
        if task_id in seen:
            raise ValueError(f"任务id重复: {task_id}")
        seen.add(task_id)
        normalized.append({"id": task_id, "query": query})
    return normalized


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    base = cleaned[:80] or "task"
    return base if base == value else base + "-" + hashlib.sha256(value.encode()).hexdigest()[:12]


def append_checkpoint(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def completed_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    completed = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("status") == "succeeded" and record.get("id"):
            completed.add(str(record["id"]))
    return completed


def write_result(output_dir: Path, task_id: str, payload: dict) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{safe_name(task_id)}.json"
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)
    return target


def wait_for_task(client, api_key: str, remote_task_id: str, timeout: int) -> dict:
    elapsed = 0
    last = {}
    while elapsed < timeout:
        interval = client.task_poll_interval(elapsed)
        time.sleep(interval)
        elapsed += interval
        last = client.query_task(api_key, remote_task_id, include_partial=True)
        status = last.get("status")
        received = (last.get("progress") or {}).get("received", 0)
        print(f"  [{elapsed}s] status={status}, received={received}", flush=True)
        if status in {"succeeded", "failed", "cancelled"}:
            return last
    return {
        "status": "timeout",
        "task_id": remote_task_id,
        "progress": last.get("progress") or {},
        "error": f"轮询超过{timeout}秒",
    }


def run_batch(client, api_key: str, tasks: list[dict], checkpoint: Path, output_dir: Path, interval: float, timeout: int, retry_failed: bool = False) -> int:
    # One owner per checkpoint, including submission and polling. Separate
    # checkpoints can progress independently; server concurrency rules still apply.
    with _runtime.file_lock(str(checkpoint) + ".run.lock"):
        return _run_batch(client, api_key, tasks, checkpoint, output_dir, interval, timeout, retry_failed)


def _run_batch(client, api_key, tasks, checkpoint, output_dir, interval, timeout, retry_failed):
    if not math.isfinite(interval) or interval < MIN_SUBMIT_INTERVAL:
        raise ValueError("相邻语义任务提交间隔不得少于60秒")
    records = {}
    if checkpoint.exists():
        for line in checkpoint.read_text(encoding="utf-8").splitlines():
            try:
                old = json.loads(line)
            except ValueError:
                continue
            if old.get("id"):
                records.setdefault(old["id"], {}).update(old)
    key_fp = hashlib.sha256(api_key.encode()).hexdigest()[:12]
    last_submit = max((r.get("submitted_at", 0) for r in records.values()), default=0)
    failures = 0
    for task in tasks:
        digest = hashlib.sha256(task["query"].encode()).hexdigest()
        state = dict(records.get(task["id"], {}))
        if state.get("query_hash", digest) != digest or state.get("key_fp", key_fp) != key_fp:
            raise ValueError(f"任务 {task['id']} 的查询或账户已改变；请使用新的id/检查点")
        namespace = os.environ.get("PATSEEK_TASK_ID", "")
        if state.get("namespace", namespace) != namespace:
            raise ValueError("检查点的任务预算归属已改变；恢复时保留原 PATSEEK_TASK_ID")
        state.update(id=task["id"], query_hash=digest, key_fp=key_fp, namespace=namespace)
        def save(**changes):
            state.update(changes, timestamp=time.time())
            append_checkpoint(checkpoint, state)
        def account():
            if hasattr(client, "log_call") and state.get("event_id"):
                client.log_call(api_key, "semantic", "cn", task["query"], False,
                                state.get("credits_charged"), event_id=state["event_id"])
        remote_id = state.get("task_id")
        if remote_id:
            account()  # Repairs a crash between checkpoint and ledger write.
        if state.get("status") == "succeeded" and (not state.get("result_file") or Path(state["result_file"]).exists()):
            print(f"[跳过] {task['id']} 已成功保存", flush=True)
            continue
        if state.get("status") in {"submission_intent", "submission_unknown"} and not remote_id:
            failures += 1
            print(f"[待核验] {task['id']} 提交结果未知；保留断点，不重复付费提交", flush=True)
            continue
        if state.get("status") in {"failed", "cancelled"}:
            if not retry_failed:
                failures += 1
                print(f"[跳过] {task['id']} 已终止；新增付费任务需 --retry-failed", flush=True)
                continue
            remote_id = None
        try:
            if not remote_id:
                remaining = interval - (time.time() - last_submit)
                if remaining > 0:
                    time.sleep(remaining)
                import uuid
                # Persist intent before POST: an ambiguous transport failure must
                # never silently become a second billable submission on resume.
                save(status="submission_intent", task_id=None, credits_charged=None,
                     event_id="semantic-submit:" + uuid.uuid4().hex, submitted_at=time.time())
                last_submit = state["submitted_at"]
                submitted = client.semantic_search_async_submit(api_key, task["query"])
                remote_id = str(submitted.get("task_id") or "")
                save(status="submitted" if remote_id else "submission_unknown", task_id=remote_id,
                     credits_charged=submitted.get("credits_charged"))
                account()
                if not remote_id:
                    raise RuntimeError("提交响应缺少task_id；不可直接重复提交")
            result = client.query_task(api_key, remote_id, include_partial=True)
            if result.get("status") not in {"succeeded", "failed", "cancelled"}:
                result = wait_for_task(client, api_key, remote_id, timeout)
            if state.get("credits_charged") is None and result.get("credits_charged") is not None:
                save(credits_charged=result["credits_charged"])
                account()
            status = result.get("status")
            received = (result.get("progress") or {}).get("received", len(result.get("result") or []))
            if status == "succeeded":
                result_path = write_result(output_dir, task["id"], result)
                save(status="succeeded", task_id=remote_id, received=received, result_file=str(result_path))
                print(f"[完成] {task['id']}: {received} 条 -> {result_path}", flush=True)
            else:
                failures += 1
                save(status=status or "pending", task_id=remote_id, received=received, error=result.get("error"))
                print(f"[待续] {task['id']}: status={status}, received={received}", flush=True)
        except Exception as exc:
            failures += 1
            save(status="client_error" if remote_id else "submission_unknown", task_id=remote_id,
                 error=type(exc).__name__)
            response = getattr(exc, "response", None)
            if not remote_id and response is not None and response.status_code in {401, 402, 403, 422, 429}:
                save(status="rejected", credits_charged=0)
            if not remote_id:
                account()
            print(f"[待续] {task['id']}: {type(exc).__name__}；已保存断点", flush=True)
            response = getattr(exc, "response", None)
            if response is not None and response.status_code in {401, 402, 403}:
                break
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PatSeek串行语义批处理（带断点和结果持久化）")
    parser.add_argument("tasks", type=Path, help="JSON/JSONL任务文件；每项包含id和query")
    parser.add_argument("--checkpoint", type=Path, required=True, help="追加式脱敏JSONL检查点")
    parser.add_argument("--output-dir", type=Path, required=True, help="逐任务完整结果目录")
    parser.add_argument("--interval", type=float, default=60.0, help="提交起点间隔，最少60秒")
    parser.add_argument("--timeout", type=int, default=300, help="单任务轮询超时秒数")
    parser.add_argument("--retry-failed", action="store_true", help="明确允许重新提交已失败/取消的付费任务；不适用于未知提交")
    args = parser.parse_args()
    key = os.environ.get("PATSEEK_API_KEY", "") or getpass.getpass("PatSeek API key: ")
    if not key:
        raise SystemExit("PatSeek API key is required")
    try:
        tasks = load_tasks(args.tasks)
        return run_batch(load_client(), key, tasks, args.checkpoint, args.output_dir, args.interval, args.timeout, args.retry_failed)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
