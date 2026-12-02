#!/usr/bin/env python3
"""Validate saved responses and expose bounded indexes or exact source text."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

SUCCESS = {'succeeded', 'completed', 'cached', 'success'}
COMMANDS = ('bool', 'patent', 'semantic-fast', 'semantic', 'task', 'key-info')
TEXT_FIELDS = ('title', 'abstract', 'claims', 'description')


class ResultError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def rows_for(value, command):
    if not isinstance(value, dict) or value.get('ok') is False or value.get('error'):
        raise ResultError('RESULT_NOT_SUCCESSFUL', '不是成功结果对象；未完成/失败不得解释为0条')
    if value.get('status') == 'incomplete':
        raise ResultError('RESULT_INCOMPLETE', '输出文件尚未完成；核对原退出码和任务，不能重发付费请求')
    if value.get('output_saved') is True:
        raise ResultError('RECEIPT_NOT_RESULT', '这是简洁文件回执，请读取output_file指向的原结果文件')
    declared = value.get('command')
    if declared in COMMANDS and declared != command:
        raise ResultError('COMMAND_MISMATCH', '命令类型与保存结果不一致')
    if command in {'semantic', 'task'} and value.get('status') not in SUCCESS:
        raise ResultError('TASK_NOT_SUCCEEDED', '语义任务未成功完成，不能解释为0条；继续查询原任务')
    field = 'patent_list' if command in {'bool', 'patent'} else 'result' if command == 'task' else 'results'
    rows = value.get(field)
    if not isinstance(rows, list):
        raise ResultError('RESULT_SCHEMA_INVALID', '缺少有效' + field + '列表，不能解释为0条')
    if command == 'bool' and (type(value.get('total')) is not int or value['total'] < 0):
        raise ResultError('RESULT_SCHEMA_INVALID', 'Bool缺少非负整数total，不能解释为0条')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('pid'), str) or not row['pid'].strip():
            raise ResultError('PATENT_ID_MISSING', '候选缺少有效pid，不能猜测文献身份')
    return rows


def key_view(value):
    if not isinstance(value.get('active'), bool) or value.get('billing_mode') not in {'local', 'web_wallet'}:
        raise ResultError('KEY_INFO_SCHEMA_INVALID', 'key-info缺少有效状态或计费模式')
    credits = value.get('credits')
    if credits is not None and (type(credits) is not int or credits < 0):
        raise ResultError('KEY_INFO_SCHEMA_INVALID', '余额字段无效，不能按0处理')
    available = 'unknown' if value['billing_mode'] == 'web_wallet' or credits is None else 'zero' if credits == 0 else 'positive'
    return {key: value.get(key) for key in ('active', 'billing_mode', 'expires_at', 'allowed_routes', 'blocked_routes', 'free_routes')} | {
        'credits': credits, 'paid_balance_state': available,
        'balance_note': '余额状态不等于Key是否失效；unknown不能按0处理，zero须结合免费路由/资格判断。',
    }


def read_result(path, command, *, pid=None, field=None, full=False, start=0, max_chars=2000, offset=0, limit=10):
    raw = Path(path).read_bytes()
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ResultError('RESULT_NOT_JSON', '文件不是完整JSON；不能猜花括号位置、推断限流或解释为0条') from None
    if not isinstance(value, dict) or value.get('ok') is False or value.get('error'):
        raise ResultError('RESULT_NOT_SUCCESSFUL', '失败/未完成文件不能当成功结果')
    if value.get('output_saved') is True:
        raise ResultError('RECEIPT_NOT_RESULT', '这是简洁文件回执，请读取output_file指向的原结果文件')
    if value.get('command') in COMMANDS and value['command'] != command:
        raise ResultError('COMMAND_MISMATCH', '命令类型与保存结果不一致')
    result = {'ok': True, 'command': command, 'source_file': str(Path(path).resolve()),
              'source_sha256': hashlib.sha256(raw).hexdigest(), 'request_sent': False,
              'source_status': value.get('status'),
              'credits_charged': value.get('credits_charged'), 'local_cache_hit': value.get('local_cache_hit')}
    if command == 'key-info':
        if pid or field:
            raise ResultError('INVALID_SELECTION', 'key-info不是专利列表，不能选择pid或原文字段')
        result['key_info'] = key_view(value)
        return result
    rows = rows_for(value, command)
    result.update(returned_count=len(rows), database_total=value['total'] if command == 'bool' else None,
                  total_kind=value.get('total_kind', 'database_reported') if command == 'bool'
                             else 'ranked_sample' if command in {'semantic', 'semantic-fast', 'task'} else 'detail_response')
    selected = rows
    if pid:
        selected = [row for row in rows if row['pid'].strip().upper() == pid.strip().upper()]
        if not selected:
            raise ResultError('PID_NOT_IN_RESULT', '指定pid不在本结果中；不能取列表第一项替代目标')
        if len(selected) != 1:
            raise ResultError('AMBIGUOUS_PID', '同一pid有多条记录，先核对重复及版本，不能自动选第一项')
    if field:
        if not pid:
            raise ResultError('PID_REQUIRED', '读取原文须提供--pid，防止误读列表第一篇')
        text = selected[0].get(field)
        if not isinstance(text, str) or not text:
            raise ResultError('SOURCE_FIELD_MISSING', '本次响应未提供有效' + field + '原文')
        end = len(text) if full else min(len(text), start + max_chars)
        if start > len(text):
            raise ResultError('OFFSET_OUT_OF_RANGE', '起始位置超过原文长度')
        result.update(pid=selected[0]['pid'], field=field, text=text[start:end],
                      char_start=start, char_end=end, total_chars=len(text),
                      truncated=start != 0 or end < len(text),
                      next_start=end if end < len(text) else None,
                      read_complete=start == 0 and end == len(text))
        return result
    shown = selected[offset:offset + limit]
    result.update(selected_count=len(selected), shown_count=len(shown), offset=offset,
                  next_offset=offset + len(shown) if offset + len(shown) < len(selected) else None,
                  preview_only=True,
                  patents=[{**{key: row.get(key) for key in ('pid', 'title', 'appdate', 'pubdate')},
                            'abstract_preview': row['abstract'][:240] if isinstance(row.get('abstract'), str) else None,
                            'available_fields': [key for key in TEXT_FIELDS if isinstance(row.get(key), str) and row[key]]}
                           for row in shown])
    return result


def main():
    parser = argparse.ArgumentParser(description='离线统一读取检索结果；默认轻量索引，指定pid后读取原文')
    parser.add_argument('path', help='--output保存的完整JSON文件，不是终端混合日志或简洁回执')
    parser.add_argument('--command', required=True, choices=COMMANDS, help='明确原命令，不能猜列表字段')
    parser.add_argument('--pid', help='明确要核对的公开号，大小写不敏感')
    parser.add_argument('--field', choices=TEXT_FIELDS, help='指定原文字段；必须同时指定pid')
    parser.add_argument('--full', action='store_true', help='完整读取指定字段，不截断')
    parser.add_argument('--start', type=int, default=0, help='原文字符起点，默认0')
    parser.add_argument('--max-chars', type=int, default=2000, help='单次窗口长度1–10000，默认2000')
    parser.add_argument('--offset', type=int, default=0, help='本地候选索引起点，不重新检索')
    parser.add_argument('--limit', type=int, default=10, help='索引显示条数1–100，默认10')
    args = parser.parse_args()
    if min(args.start, args.offset) < 0 or not 1 <= args.max_chars <= 10000 or not 1 <= args.limit <= 100:
        parser.error('位置须非负，max-chars须1–10000，limit须1–100')
    if (args.full or args.start != 0) and not args.field:
        parser.error('--full/--start须配合--field')
    if args.full and args.start:
        parser.error('--full与非零--start不能同时使用')
    try:
        result = read_result(args.path, args.command, pid=args.pid, field=args.field,
                             full=args.full, start=args.start, max_chars=args.max_chars,
                             offset=args.offset, limit=args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ResultError) as error:
        code = error.code if isinstance(error, ResultError) else 'RESULT_FILE_UNREADABLE'
        message = str(error) if isinstance(error, ResultError) else '结果文件不可读取；未请求API'
        print(json.dumps({'ok': False, 'error': {'code': code, 'message': message},
                          'request_sent': False}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
