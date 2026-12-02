#!/usr/bin/env python3
"""Optional offline invalidity scheme checks; no Goal/API/model dependency.

Checks declared source anchors and structured judgments. It cannot determine
semantic disclosure, authenticate expert review, or produce a legal opinion.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import math
from pathlib import Path

_spec = importlib.util.spec_from_file_location('invalidity_scheme_admission', Path(__file__).with_name('report_admission.py'))
_admission = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_admission)
STATUSES = {'explicit', 'implicit', 'partial', 'contradicted', 'ambiguous', 'not_checked', 'not_found_in_reviewed_scope'}
POSITIVE = {'explicit', 'implicit'}
TYPES = {'component', 'relation', 'step', 'parameter', 'functional'}


def target_hash(packet):
    target = copy.deepcopy(packet.get('target', {}))
    if isinstance(target, dict):
        target.pop('source_path', None)  # Portable path; content still bound.
    return _admission.fingerprint({k: target if k == 'target' else packet.get(k, [])
                                  for k in ('target', 'entities', 'atoms', 'targets')})


def present(value):
    return isinstance(value, str) and bool(value.strip())


def constraint_equal(left, right):
    """Compare normalized constraints without confusing bool and number."""
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if type(left) in (int, float) and type(right) in (int, float):
        return math.isfinite(left) and math.isfinite(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(constraint_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(constraint_equal(a, b) for a, b in zip(left, right))
    return type(left) is type(right) and left == right


def assess(packet, base=None):
    base = Path(base or Path.cwd())
    out = {'mode': 'structured', 'issues': [], 'rows': [], 'novelty_candidates': [], 'creativity_routes': [],
           'target_valid': False, 'legal_qualification': 'unverified', 'semantic_truth': 'reviewer_judgment'}
    if not isinstance(packet, dict):
        raise ValueError('input must be an object')
    if 'schema_version' not in packet:
        out.update(mode='legacy_unverified')
        out['issues'].append({'item': 'input', 'reason': '旧数据继续可用；未提供目标理解与语义矩阵，不自动晋级'})
        return out

    def issue(item, reason):
        out['issues'].append({'item': str(item), 'reason': reason})

    if type(packet.get('schema_version')) is not int or packet['schema_version'] != 1:
        issue('schema_version', '仅支持独立理解记录schema_version=1')
        return out

    def listing(value, name):
        if not isinstance(value, list):
            issue(name, '须为列表')
            return []
        return value

    def index(value, name):
        rows = listing(value, name)
        result, duplicate = {}, set()
        for n, row in enumerate(rows):
            if not isinstance(row, dict) or not present(row.get('id')):
                issue(f'{name}[{n}]', '缺少非空唯一ID')
                continue
            identity = row['id']
            if identity in result or identity in duplicate:
                result.pop(identity, None)
                duplicate.add(identity)
                issue(name + '.' + identity, 'ID重复，不能任意选择一个解释')
            else:
                result[identity] = row
        return result

    def source(record, where):
        if not isinstance(record, dict) or not present(record.get('pid')) or not present(record.get('source_path')):
            issue(where, '缺少PID和原始来源路径')
            return None
        try:
            path = Path(record['source_path'])
            doc = _admission.source_document(path if path.is_absolute() else base / path, record['pid'].strip().upper())
            if record.get('source_sha256') != _admission.fingerprint(doc):
                raise ValueError('来源指纹不匹配；不能沿用历史解释')
            return doc
        except (OSError, ValueError, TypeError):
            issue(where, '来源不可用、身份不唯一或内容指纹已改变')
            return None

    def anchor(raw, doc, where, fields=('claims', 'description')):
        if not isinstance(raw, dict) or doc is None:
            issue(where, '缺少可核验原文')
            return False
        field = raw.get('field')
        value = doc.get(field) if isinstance(field, str) and field in fields else None
        start, end = raw.get('start'), raw.get('end')
        if (not isinstance(value, str) or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(value) or value[start:end] != raw.get('quote')):
            issue(where, '原文、字段或字符位置不匹配')
            return False
        return True

    target = packet.get('target')
    if not isinstance(target, dict):
        issue('target', '缺少目标原文和权项版本')
        return out
    target_doc = source(target, 'target.source')
    claims = index(target.get('claims'), 'target.claims')
    entities = index(packet.get('entities', []), 'entities')
    for identity, entity in entities.items():
        if not present(entity.get('text')):
            issue('entities.' + identity, '实体须有具体构件或步骤名称')
    atoms = index(packet.get('atoms'), 'atoms')
    targets = index(packet.get('targets'), 'targets')
    if not claims or not atoms or not targets:
        issue('target', '至少需要一个权项、必要子限定和比对目标')
    if not present(target.get('version')) or target.get('version_status') not in ('verified', 'unverified'):
        issue('target.version', '记录文本版本和verified/unverified；不可猜测授权范围')
    if target_doc is not None and _admission._quality.assess(target_doc)['claim_mapping_blocked']:
        issue('target.source_quality', '目标原文存在源质量限制，继续取词但不晋级完整方案')
    if packet.get('target_sha256') != target_hash(packet):
        issue('target_sha256', '目标解释、闭包、实体或子限定已改变；比对记录待重新核对绑定')
    for identity, claim in claims.items():
        anchor(claim.get('source'), target_doc, 'target.claims.' + identity, ('claims',))
        options = claim.get('dependency_options')
        if not isinstance(options, list) or any(not isinstance(path, list) or not path or any(not isinstance(v, str) or v not in claims for v in path) for path in options):
            issue('target.claims.' + identity, '引用路径须为已登记权项列表；多项从属备选路径分开记录')
            claim = {**claim, 'dependency_options': []}
            claims[identity] = claim

    # Enumerate explicit alternative dependency paths; never union OR choices.
    def closures(identity, stack=()):
        if identity in stack:
            raise ValueError('权项引用循环')
        options = claims[identity].get('dependency_options', [])
        if not options:
            return {frozenset([identity])}
        results = set()
        for parents in options:
            combinations = {frozenset([identity])}
            for parent in parents:
                combinations = {a | b for a in combinations for b in closures(parent, (*stack, identity))}
                if len(combinations) > 256:
                    raise ValueError('引用路径过多，按实际备选目标拆分记录')
            results.update(combinations)
        return results

    closed = {}
    for identity in claims:
        try:
            closed[identity] = closures(identity)
        except (ValueError, KeyError, TypeError) as exc:
            issue('target.claims.' + identity, str(exc))
    for identity, item in targets.items():
        ids = item.get('claim_ids')
        if not isinstance(ids, list) or not ids or any(not isinstance(v, str) or v not in claims for v in ids) or len(set(ids)) != len(ids):
            issue('targets.' + identity, '缺少有效且不重复的闭包权项列表')
            continue
        if item.get('kind', 'claim') == 'claim':
            primary = item.get('claim_id')
            if not isinstance(primary, str) or frozenset(ids) not in closed.get(primary, set()):
                issue('targets.' + identity, '闭包遗漏或混入其他备选/未引用从属项')
        elif item.get('kind') == 'compound':
            if not present(item.get('reason')) or not all(any(path <= set(ids) for path in closed.get(v, set())) for v in ids):
                issue('targets.' + identity, '组合目标须明确理由且保留各项引用闭包')
        else:
            issue('targets.' + identity, '仅支持claim或明确标识的compound目标')
    for identity, atom in atoms.items():
        claim = claims.get(atom.get('claim_id')) if isinstance(atom.get('claim_id'), str) else None
        ref = atom.get('source')
        valid = anchor(ref, target_doc, 'atoms.' + identity, ('claims',))
        claim_ref = (claim or {}).get('source') or {}
        claim_ref = claim_ref if isinstance(claim_ref, dict) else {}
        if (not claim or not valid or type(claim_ref.get('start')) is not int or type(claim_ref.get('end')) is not int
                or not claim_ref['start'] <= ref['start'] < ref['end'] <= claim_ref['end']):
            issue('atoms.' + identity, '子限定不属于声明的权项原文区间')
        if not isinstance(atom.get('type'), str) or atom.get('type') not in TYPES or not present(atom.get('interpretation')) or atom.get('required') is not True:
            issue('atoms.' + identity, '记录必要限定的类型与解释，不根据区分力删除权项限定')
        ids = atom.get('entity_ids', [])
        if not isinstance(ids, list) or any(not isinstance(v, str) or v not in entities for v in ids):
            issue('atoms.' + identity, '实体引用未登记')
        constraints = atom.get('constraints', {})
        if not isinstance(constraints, dict) or (atom.get('type') in ('relation', 'step', 'parameter') and (not constraints or not ids)):
            issue('atoms.' + identity, '关系/步骤/参数须保留实体及结构化条件')
    for identity, claim in claims.items():
        ref = claim.get('source') or {}
        if not anchor(ref, target_doc, 'target.coverage.' + identity, ('claims',)):
            continue
        spans = [a['source'] for a in atoms.values() if a.get('claim_id') == identity and isinstance(a.get('source'), dict)]
        if any(not any(type(s.get('start')) is int and type(s.get('end')) is int and s['start'] <= pos < s['end'] for s in spans)
               for pos in range(ref['start'], ref['end']) if target_doc['claims'][pos].isalnum()):
            issue('target.coverage.' + identity, '权项含未归入解释的文字；检查遗漏限定，不能用概要替代')
    out['target_valid'] = not out['issues']
    if not out['target_valid']:
        return out  # Return a pending summary, not a failure of the agent task.

    documents = index(packet.get('documents', []), 'documents')
    doc_sources, doc_ok = {}, {}
    for identity, record in documents.items():
        doc = source(record, 'documents.' + identity)
        doc_sources[identity] = doc
        flags = record.get('quality_flags', {})
        allowed = {'formula_missing', 'text_truncated', 'claim_head_missing', 'identity_mismatch', 'source_unavailable', 'conflicting_dates', 'version_verified'}
        valid_flags = isinstance(flags, dict) and not set(flags) - allowed and all(type(v) is bool for v in flags.values())
        if not valid_flags:
            issue('documents.' + identity, '源质量标记须使用受支持的布尔值')
        quality_doc = dict(doc or {})
        if valid_flags:
            for flag, value in flags.items():
                quality_doc[flag] = (value and quality_doc.get(flag, True)) if flag == 'version_verified' else (value or quality_doc.get(flag, False))
        try:
            quality = _admission._quality.assess(quality_doc, packet.get('critical_date'))
            doc_ok[identity] = bool(doc) and valid_flags and not quality['claim_mapping_blocked'] and quality['date_screen'] == 'before_critical_date'
        except (ValueError, TypeError):
            doc_ok[identity] = False
        if not doc_ok[identity]:
            issue('documents.' + identity, '日期或源质量未通过普通现有技术初筛；保留线索/抵触申请待另核')

    def quotes(raw, where, expected=None):
        refs = listing(raw, where)
        if not refs:
            issue(where, '缺少原文依据')
            return False
        okay = True
        for n, ref in enumerate(refs):
            doc_id = ref.get('document_id') if isinstance(ref, dict) else None
            doc = target_doc if doc_id == 'target' else doc_sources.get(doc_id) if isinstance(doc_id, str) else None
            if expected is not None and doc_id != expected:
                issue(where, '引用来自另一文献，不能拼接单篇披露')
                okay = False
            okay = anchor(ref, doc, f'{where}[{n}]') and okay
        return okay

    schemes = index(packet.get('schemes', []), 'schemes')
    scheme_ok = {}
    for identity, item in schemes.items():
        doc_id = item.get('document_id')
        scheme_ok[identity] = isinstance(doc_id, str) and doc_id in documents and present(item.get('context_reason'))
        scheme_ok[identity] = quotes(item.get('context_quotes'), 'schemes.' + identity, doc_id) and scheme_ok[identity]
        if item.get('review_status') not in ('agent_reviewed', 'expert_reviewed'):
            issue('schemes.' + identity, '记录同一公开技术方案的核验方式')
            scheme_ok[identity] = False
    cells, repeated = {}, set()
    for n, raw in enumerate(listing(packet.get('mappings', []), 'mappings')):
        where = f'mappings[{n}]'
        if not isinstance(raw, dict):
            issue(where, '须为对象')
            continue
        key = tuple(raw.get(k) for k in ('target_id', 'scheme_id', 'atom_id'))
        if any(not isinstance(v, str) for v in key) or key[0] not in targets or key[1] not in schemes or key[2] not in atoms:
            issue(where, '目标、公开方案或子限定引用无效')
            continue
        if key in cells:
            repeated.add(key)
            issue(where, '矩阵单元重复，不能任意选择支持判断')
            continue
        atom, scheme, item_target = atoms[key[2]], schemes[key[1]], targets[key[0]]
        doc_id = scheme.get('document_id')
        if not isinstance(doc_id, str):
            issue(where, '公开方案未绑定有效文献')
            continue
        row = {**copy.deepcopy(raw), 'document_id': doc_id, 'accepted_support': False}
        cells[key] = row
        status = raw.get('status')
        if not isinstance(status, str) or status not in STATUSES or atom.get('claim_id') not in item_target.get('claim_ids', []):
            issue(where, '披露状态无效或限定超出本目标闭包')
            continue
        if status == 'not_checked':
            continue
        reason_ok = present(raw.get('reason'))
        if not reason_ok:
            issue(where, '缺少支持/不支持理由')
        refs_ok = quotes(raw.get('quotes'), where + '.quotes', doc_id) if status in POSITIVE | {'partial', 'contradicted'} else True
        if status == 'partial' and not (isinstance(raw.get('unmet_conditions'), list) and raw['unmet_conditions'] and all(present(v) for v in raw['unmet_conditions'])):
            issue(where, '部分公开须指出未满足条件')
            refs_ok = False
        if status not in POSITIVE:
            continue
        entity_map = raw.get('entity_mapping')
        if not isinstance(entity_map, dict) or any(not present(entity_map.get(v)) for v in (atom.get('entity_ids') if isinstance(atom.get('entity_ids'), list) else [])):
            issue(where, '缺少目标实体与候选构件/步骤的对应')
            continue
        observed = raw.get('observed_constraints')
        wanted = atom.get('constraints', {})
        if not isinstance(observed, dict) or not isinstance(wanted, dict) or set(wanted) - set(observed):
            issue(where, '关键条件未比对，保留ambiguous/partial而非完整公开')
            row['status'] = 'ambiguous'
            continue
        if any(not constraint_equal(wanted[k], observed[k]) for k in wanted):
            issue(where, '已标注的数量、方向、构件身份、顺序或参数条件存在差异')
            row['status'] = 'contradicted'
            continue
        if status == 'implicit':
            inference = raw.get('inference')
            if not isinstance(inference, dict) or any(not present(inference.get(k)) for k in ('premises', 'necessity', 'alternatives_ruled_out')):
                issue(where, '隐含公开须给出前提、必然性及合理其他实现排除理由')
                continue
        row['accepted_support'] = out['target_valid'] and reason_ok and refs_ok and doc_ok.get(doc_id, False) and scheme_ok.get(key[1], False)
    for key in repeated:
        cells[key]['accepted_support'] = False
    out['rows'] = list(cells.values())
    if out['target_valid']:
        for target_id, item in targets.items():
            required = {identity for identity, a in atoms.items() if a['claim_id'] in item['claim_ids']}
            for scheme_id, scheme in schemes.items():
                supported = {a for (t, s, a), row in cells.items() if t == target_id and s == scheme_id and row['accepted_support']}
                if required and required <= supported:
                    out['novelty_candidates'].append({'target_id': target_id, 'scheme_id': scheme_id,
                        'pid': documents[scheme['document_id']]['pid'], 'status': 'single_document_mapping_candidate',
                        'target_version_status': target['version_status'], 'review_status': scheme['review_status'],
                        'professional_review_required': True, 'legal_qualification': 'unverified'})

    for identity, route in index(packet.get('creativity_routes', []), 'creativity_routes').items():
        where = 'creativity_routes.' + identity
        before = len(out['issues'])
        target_id, base_id = route.get('target_id'), route.get('base_scheme_id')
        if not isinstance(target_id, str) or target_id not in targets or not isinstance(base_id, str) or base_id not in schemes:
            issue(where, '缺少有效目标和已核读基础方案')
            continue
        required = {a for a, atom in atoms.items() if atom['claim_id'] in targets[target_id]['claim_ids']}
        supported = {a for (t, s, a), row in cells.items() if t == target_id and s == base_id and row['accepted_support']}
        difference = route.get('distinguishing_atom_ids')
        if not isinstance(difference, list) or not difference or any(not isinstance(v, str) for v in difference) or set(difference) != required - supported:
            issue(where, '区别限定与已核读基础方案的实际差异不一致')
        secondaries = route.get('secondary_scheme_ids', [])
        if not isinstance(secondaries, list) or any(not isinstance(v, str) or not scheme_ok.get(v) for v in secondaries):
            issue(where, '补充方案未核读')
            secondaries = []
        combined = {a for (t, s, a), row in cells.items() if t == target_id and s in [base_id, *secondaries] and row['accepted_support']}
        if not required <= combined:
            issue(where, '组合仍有未确认限定，不宣称完整攻击路线')
        for field in ('base_selection_reason', 'objective_problem', 'integration_analysis', 'compatibility_analysis'):
            if not present(route.get(field)):
                issue(where + '.' + field, '需说明基础选择、效果导出问题、接入方式与兼容条件')
        quotes(route.get('effect_quotes'), where + '.effects')
        quotes(route.get('motivation_quotes'), where + '.motivation')
        motivation = route.get('motivation_quotes')
        if isinstance(motivation, list) and any(not isinstance(ref, dict) or not isinstance(ref.get('document_id'), str) or not doc_ok.get(ref['document_id']) for ref in motivation):
            issue(where, '结合启示不能来自目标本身或未通过日期/源初筛的文献')
        if not present(route.get('effect_reason')) or not present(route.get('motivation_reason')):
            issue(where, '效果与结合启示需要解释，不能只附引文')
        contrary = route.get('contrary_teaching')
        if not isinstance(contrary, dict) or contrary.get('status') not in ('present', 'not_found_in_reviewed_scope') or not present(contrary.get('reason')):
            issue(where, '反向教导尚未核读')
        elif contrary['status'] == 'present':
            quotes(contrary.get('quotes'), where + '.contrary')
            issue(where, '存在反向教导，保留专业核验问题')
        expectation = route.get('expectation')
        if not isinstance(expectation, dict) or expectation.get('status') != 'supported' or not present(expectation.get('reason')):
            issue(where, '预期效果尚未形成支持理由')
        if not supported or not out['target_valid']:
            issue(where, '基础方案或目标理解尚未通过检查')
        out['creativity_routes'].append({'id': identity, 'status': 'combination_candidate_for_review' if len(out['issues']) == before else 'draft_with_gaps',
                                         'professional_review_required': True})
    return out


def render(result):
    lines = ['# 无效方案理解与比对检查', '', '本地校验核对来源及已声明的判断；语义解释由核读者负责，法律资格尚未确认。', '',
             '模式：' + result['mode'], '', '## 披露矩阵', '', '| 目标 | 公开方案 | 子限定 | 状态 | 支持记录通过 |', '| --- | --- | --- | --- | --- |']
    for row in result['rows']:
        lines.append('| ' + ' | '.join(str(row.get(k, '')).replace('|', '\\|').replace('\n', ' ') for k in ('target_id', 'scheme_id', 'atom_id', 'status', 'accepted_support')) + ' |')
    lines.extend(['', '## 单篇比对候选', '', json.dumps(result['novelty_candidates'], ensure_ascii=False, indent=2), '',
                  '## 创造性路线状态', '', json.dumps(result['creativity_routes'], ensure_ascii=False, indent=2), '', '## 待核项', ''])
    lines.extend('- ' + r['item'] + '：' + r['reason'] for r in result['issues'])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description='可选的本地无效方案检查，无API/模型/Goal依赖')
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, help='保存JSON检查结果')
    parser.add_argument('--report', type=Path, help='保存简明Markdown核验摘要')
    args = parser.parse_args()
    try:
        result = assess(json.loads(args.input.read_text(encoding='utf-8')), args.input.parent)
        for path, content in ((args.output, json.dumps(result, ensure_ascii=False, indent=2)), (args.report, render(result))):
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding='utf-8')
        if not args.output:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
