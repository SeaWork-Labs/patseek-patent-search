#!/usr/bin/env python3
"""Choose an explicitly supplied Python runtime without API calls or installs."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROBE = """
import json, sys
value = {'executable': sys.executable, 'version': list(sys.version_info[:3])}
try:
    import requests
    value.update(requests_importable=True, requests_version=requests.__version__)
except Exception as error:
    value.update(requests_importable=False, error_kind=type(error).__name__)
print(json.dumps(value))
"""
MIN_PYTHON = (3, 10)


def probe(candidate, timeout):
    executable = shutil.which(candidate) if not Path(candidate).is_absolute() else candidate
    if not executable:
        return {'candidate': candidate, 'ready': False, 'code': 'INTERPRETER_NOT_FOUND'}
    started = time.monotonic()
    try:
        process = subprocess.run([executable, '-B', '-c', PROBE], capture_output=True,
                                 text=True, timeout=timeout,
                                 env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if process.returncode:
            value = {'candidate': candidate, 'ready': False, 'code': 'INTERPRETER_START_FAILED'}
        else:
            data = json.loads(process.stdout)
            if not isinstance(data, dict) or not isinstance(data.get('version'), list) or len(data['version']) != 3:
                raise ValueError('Unexpected runtime probe structure')
            supported = tuple(data['version'][:2]) >= MIN_PYTHON
            ready = supported and data.get('requests_importable') is True
            value = {'candidate': candidate, 'executable': data.get('executable'),
                     'version': data['version'], 'ready': ready,
                     'requests_importable': data.get('requests_importable') is True,
                     'requests_version': data.get('requests_version'),
                     'code': 'READY' if ready else 'PYTHON_TOO_OLD' if not supported else 'DEPENDENCY_MISSING'}
    except subprocess.TimeoutExpired:
        value = {'candidate': candidate, 'ready': False, 'code': 'INTERPRETER_PROBE_TIMEOUT'}
    except (OSError, ValueError, TypeError):
        value = {'candidate': candidate, 'ready': False, 'code': 'INTERPRETER_PROBE_FAILED'}
    value['elapsed_seconds'] = round(time.monotonic() - started, 4)
    return value


def check(candidates, timeout=5):
    scripts = Path(__file__).resolve().parent
    required = ['patseek_client.py', 'ipc_query.py', 'runtime_state.py', 'read_search_result.py']
    missing = [name for name in required if not (scripts / name).is_file()]
    checks = []
    selected = None
    for candidate in dict.fromkeys(candidates):
        result = probe(candidate, timeout)
        checks.append(result)
        if result['ready']:
            selected = result['executable']
            break
    client = scripts / 'patseek_client.py'
    ready = selected is not None and not missing
    return {
        'ok': ready, 'status': 'ready' if ready else 'environment_unavailable',
        'selected_python': selected, 'minimum_python': '3.10', 'checks': checks,
        'missing_skill_files': missing,
        'client_sha256': hashlib.sha256(client.read_bytes()).hexdigest() if client.is_file() else None,
        'request_sent': False, 'network_requests': 0,
        'next_action': 'Reuse selected_python for this session; no need to repeat this check per command.' if ready
                       else 'Supply a known runtime with --python; fix missing package files if listed. No installation or API retry was attempted.',
    }


def main():
    parser = argparse.ArgumentParser(description='离线检查并选择可用Python；仅用标准库启动，不安装依赖、不调用API')
    parser.add_argument('--python', action='append', dest='candidates', help='已知解释器路径/命令，可重复；按给定顺序选择，不扫描整台机器')
    parser.add_argument('--timeout', type=float, default=5, help='每个解释器检查上限，默认5秒')
    args = parser.parse_args()
    if not 0 < args.timeout <= 30:
        parser.error('--timeout 必须大于0且不超过30秒')
    result = check(args.candidates or [sys.executable], args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
