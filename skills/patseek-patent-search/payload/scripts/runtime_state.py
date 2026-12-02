"""Local durable state; cache remains shared, task budgets are optional namespaces."""
import json
import os
import hashlib
from pathlib import Path
from contextlib import contextmanager

@contextmanager
def file_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        if os.name == "nt":
            import msvcrt
            import time
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write("0")
                handle.flush()
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def append_once(path, record):
    path = Path(path)
    with file_lock(str(path) + ".lock"):
        if record.get("event_id") and path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                try:
                    old = json.loads(line)
                except ValueError:
                    continue
                if old.get("event_id") == record["event_id"] and old.get("key_fp") == record.get("key_fp"):
                    if old.get("credits") is None and record.get("credits") is not None:
                        # Same operation, now an authoritative fee receipt. Keep
                        # original attribution/time; replace its reserve atomically.
                        old.update(credits=record["credits"], fee_status="known", reserved_credits=0)
                        lines[index] = json.dumps(old, ensure_ascii=False)
                        temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
                        with temporary.open("w", encoding="utf-8") as handle:
                            handle.write("\n".join(lines) + "\n")
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(temporary, path)
                        return True
                    return False
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    return True

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)

def task_directory(cache_dir):
    task_id = os.environ.get("PATSEEK_TASK_ID", "")
    return Path(cache_dir) / "tasks" / hashlib.sha256(task_id.encode()).hexdigest()[:24] if task_id else Path(cache_dir)
