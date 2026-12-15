"""Rebuild all thesis tables from receipts; missing/failed samples never disappear."""

from collections import Counter, defaultdict
import csv
import math
from pathlib import Path
import shutil
import statistics

from .experiment_analysis import analyze
from .experiments import ROOT, PROTOCOL, digest, wilson
from .io import read_json, sha256, write_json


def _pct(x):
    return '—' if x is None else f'{x:.1%}'


def _num(x, digits=4):
    return '—' if x is None or not math.isfinite(float(x)) else f'{float(x):.{digits}g}'


def describe(values):
    values = sorted(float(x) for x in values if x is not None and math.isfinite(float(x)))
    if not values:
        return {'n': 0, 'mean': None, 'median': None, 'p95': None, 'max': None}
    i = (len(values) - 1) * 0.95
    p95 = values[int(i)] + (values[math.ceil(i)] - values[int(i)]) * (i % 1)
    return {'n': len(values), 'mean': statistics.mean(values), 'median': statistics.median(values),
            'p95': p95, 'max': max(values)}


def failure_category(error, unresolved=None):
    text = (error or '').lower()
    if unresolved:
        reason = unresolved.get('reason', '').lower()
        if 'offsetlimit' in reason or 'limits' in reason:
            return 'unsupported_feature_limits'
        if 'spline' in reason:
            return 'unsupported_sketch_or_topology'
        if 'depends on' in reason:
            return 'unresolved_dependency'
        if 'axis' in reason:
            return 'unsupported_axis_or_topology'
        return 'unsupported_' + unresolved.get('source_command', 'feature')
    if 'timeout' in text or 'timed out' in text:
        return 'timeout'
    if 'unavailable' in text:
        return 'runtime_unavailable'
    if any(k in text for k in ('wire', 'closed', 'loop', 'zero length', 'arc', 'face')):
        return 'profile_geometry_failure'
    if any(k in text for k in ('invalid', 'empty', 'solid', 'extrude', 'revol', 'boolean')):
        return 'solid_or_boolean_failure'
    return 'other_execution_or_conversion_failure'


def csv_write(path, rows):
    if not rows:
        path.write_text('', encoding='utf-8-sig')
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def property_pass(comp, tolerances):
    return bool(comp and comp.get('valid') and comp.get('solid_count_match') and
                all(comp.get(k, math.inf) <= v for k, v in tolerances.items()))


def report(protocol=PROTOCOL, output=None):
    protocol, output = Path(protocol), Path(output or ROOT / 'runs/current')
    dest = output / 'report'
    dest.mkdir(parents=True, exist_ok=True)
    manifest, config = read_json(protocol / 'manifest.json'), read_json(protocol / 'config.json')
    environment = read_json(output / 'environment.json')
    fingerprint = digest(environment)
    originals = {r['id']: r for r in manifest['samples']}
    rows, comparisons, feature_rows = [], [], []
    missing = []
    for selection in sorted(output.glob('*/selection.json')):
        lock = read_json(selection)
        if lock['fingerprint'] != fingerprint:
            raise ValueError('mixed environment fingerprints in experiment')
        suite = selection.parent.name
        for identifier in lock['ids']:
            sample_dir = selection.parent / identifier.replace('/', '__')
            source = originals.get(identifier, {'split': 'analytic', 'stratum': 'analytic'})
            receipt_path = sample_dir / 'receipt.json'
            receipt = read_json(receipt_path) if receipt_path.exists() else {'status': 'not_run'}
            summary_path = sample_dir / 'summary.json'
            summary = {}
            if receipt['status'] == 'completed' and summary_path.exists():
                if receipt.get('summary_sha256') != sha256(summary_path):
                    raise ValueError(f'changed summary: {summary_path}')
                summary = read_json(summary_path)
                if summary['experiment_fingerprint'] != fingerprint:
                    raise ValueError('stale summary fingerprint')
            if receipt['status'] == 'not_run':
                missing.append(f'{suite}/{identifier}')
            decoded_path = sample_dir / 'decoded.ir.json'
            decoded = read_json(decoded_path) if decoded_path.exists() else {}
            unresolved = [o for o in decoded.get('operations', []) if o['kind'] == 'unresolved']
            first = unresolved[0] if unresolved else None
            feature_rows.append({'suite': suite, 'id': identifier, 'stratum': source['stratum'],
                                 'operation_count': len(decoded.get('operations', [])),
                                 'unresolved_count': len(unresolved),
                                 'first_unresolved_command': first['source_command'] if first else '',
                                 'first_unresolved_reason': first['reason'] if first else ''})
            for backend in config['backends']:
                result = summary.get('backends', {}).get(backend, {})
                geometry = result.get('geometry', {})
                partial = bool(summary.get('partial', lock['prefix']))
                full = result.get('status') == 'ok' and not partial and receipt['status'] == 'completed'
                valid = full and bool(geometry.get('valid')) and geometry.get('solid_count', 0) > 0
                comps = [c for c in summary.get('comparisons', []) if c.get('actual') == backend]
                official = next((c for c in comps if c['type'] == 'official_step_reference'), None)
                analytic = next((c for c in comps if c['type'] == 'analytic_reference'), None)
                cross = next((c for c in summary.get('comparisons', []) if c['type'] == 'cross_backend_consistency'), None)
                properties_only = {k: v for k, v in config['property_tolerances'].items()
                                   if k != 'symmetric_difference_relative_volume'}
                error = result.get('error', '')
                if not result:
                    log = sample_dir / 'worker.stderr.log'
                    error = receipt.get('error') or (log.read_text(encoding='utf-8', errors='replace')[-1600:]
                                                     if log.exists() else receipt['status'])
                category = '' if full else failure_category(error, first)
                if receipt['status'] != 'completed':
                    category = receipt['status'] if receipt['status'] in ('timeout', 'not_run', 'data_unavailable') else category
                row = {'suite': suite, 'id': identifier, 'split': source['split'], 'stratum': source['stratum'],
                       'backend': backend, 'worker_status': receipt['status'],
                       'backend_status': result.get('status', 'not_executed'), 'partial': partial,
                       'full_execution': full, 'valid_full': valid,
                       'step_available': source.get('step', {}).get('status') == 'ok',
                       'mesh_available': source.get('mesh', {}).get('status') == 'ok',
                       'step_evaluated': bool(official),
                       'step_properties_pass': valid and property_pass(official, properties_only),
                       'step_brep_pass': valid and property_pass(official, config['property_tolerances']),
                       'analytic_evaluated': bool(analytic),
                       'analytic_pass': valid and bool(analytic and analytic.get('passes')),
                       'cross_evaluated': bool(cross),
                       'cross_properties_pass': valid and property_pass(cross, properties_only),
                       'worker_seconds': receipt.get('seconds'), 'backend_seconds': result.get('seconds'),
                       'decode_failed': bool(first) or receipt.get('decode_failed', False),
                       'decode_status': (read_json(sample_dir / 'input_status.json').get('status')
                                         if (sample_dir / 'input_status.json').exists()
                                         else ('unresolved' if first else 'decoded' if decoded else 'unknown')),
                       'volume': geometry.get('volume'), 'solid_count': geometry.get('solid_count'),
                       'failure_category': category, 'error': error,
                       'evaluation_error_count': len(summary.get('evaluation_errors', []))}
                rows.append(row)
                for comp in comps:
                    comparisons.append({'suite': suite, 'id': identifier, 'stratum': source['stratum'],
                                        'backend': backend, 'full_execution': full, **comp})
    csv_write(dest / 'per_sample.csv', rows)
    csv_write(dest / 'geometry_metrics.csv', comparisons)
    csv_write(dest / 'feature_coverage.csv', feature_rows)
    groups = defaultdict(list)
    for row in rows:
        groups[(row['suite'], row['stratum'], row['backend'])].append(row)
    stats, failures = [], []
    for (suite, stratum, backend), group in sorted(groups.items()):
        n = len(group)
        s = {'suite': suite, 'stratum': stratum, 'backend': backend, 'attempted': n}
        for key in ('full_execution', 'valid_full', 'step_available', 'mesh_available', 'step_evaluated',
                    'step_properties_pass', 'step_brep_pass', 'analytic_evaluated', 'analytic_pass',
                    'cross_evaluated', 'cross_properties_pass'):
            s[key] = sum(bool(r[key]) for r in group)
        s['full_execution_rate'] = s['full_execution'] / n
        s['full_execution_wilson_95'] = wilson(s['full_execution'], n)
        s['valid_full_wilson_95'] = wilson(s['valid_full'], n)
        s['partial_outputs'] = sum(r['backend_status'] == 'partial' for r in group)
        s['backend_seconds_successful'] = describe([r['backend_seconds'] for r in group if r['valid_full']])
        s['note'] = 'Wilson intervals are descriptive binomial approximations, not finite-population exact intervals'
        stats.append(s)
        for category, count in Counter(r['failure_category'] for r in group if r['failure_category']).items():
            failures.append({'suite': suite, 'stratum': stratum, 'backend': backend,
                             'category': category, 'count': count})
    metric_groups = defaultdict(list)
    keys = ('volume_relative_error', 'area_relative_error', 'bbox_relative_error',
            'symmetric_difference_relative_volume', 'chamfer_squared_normalized', 'hausdorff_sampled_normalized')
    for c in comparisons:
        # Never mix prefix metrics into full results, nor different kinds of references.
        for key in keys:
            if key in c:
                metric_groups[(c['suite'], c['stratum'], c['backend'], c['type'], bool(c['full_execution']), key)].append(c[key])
    metrics = [{'suite': k[0], 'stratum': k[1], 'backend': k[2], 'reference_type': k[3],
                'full_execution': k[4], 'metric': k[5], **describe(v)} for k, v in sorted(metric_groups.items())]
    csv_write(dest / 'summary.csv', stats)
    csv_write(dest / 'failures.csv', failures)
    csv_write(dest / 'metric_summary.csv', metrics)
    analysis = analyze(rows, comparisons)
    csv_write(dest / 'failure_funnel.csv', analysis['funnel'])
    csv_write(dest / 'failure_layers.csv', analysis['layer_breakdown'])
    csv_write(dest / 'failure_reasons_by_layer.csv', analysis['failure_reasons'])
    csv_write(dest / 'freecad_high_tail_symmetric_difference.csv', analysis['high_tail']['samples'])
    report_data = {'protocol': config, 'environment_fingerprint': fingerprint,
                   'statistics': stats, 'metrics': metrics, 'failures': failures,
                   'failure_analysis': analysis,
                   'not_run': missing, 'complete_receipts': not missing,
                   'llm_result_available': any('_llm' in s['suite'] or '_multi-agent' in s['suite'] for s in stats),
                   'limitations': ['balanced sample not population representative', 'both backends use OCCT',
                                   'mm is a declared normalized coordinate unit, not recovered manufacturing units',
                                   'STEP property plus symmetric difference is a measured geometric check, not native history equivalence',
                                   'finite mesh sampling has nonzero self-distance; coarse upstream STL causes extra error',
                                   'no LLM/multi-agent result unless actually called',
                                   'post-test engineering changes require a new protocol/output and disclosure']}
    write_json(dest / 'results.json', report_data)
    text = [
        '# IR4CAD 毕设实验结果（程序从原始回执生成）', '',
        f'环境指纹：`{fingerprint}`。所有已选择样本保留在分母中；超时、下载或转换失败不删除、不补抽。', '',
        '## 1. 数据与评价口径', '',
        f'- WHUCAD 序列版本：`{manifest["dataset_revision"]}`。',
        f'- 作者 STEP 版本：`{manifest["brep_revision"]}`；作者 STL 版本：`{manifest["mesh_revision"]}`。',
        '- 从官方 validation/test 分别按人工构建 manual、增强 augmented 分层，用固定哈希排序抽样。',
        f'- 各层抽样数量：`{config["counts_per_stratum"]}`；本实验不是完整官方测试集。',
        '- 规则转换、不训练模型。序列 → IR → CadQuery / FreeCAD → 几何评价。',
        '- 不使用逐模型缩放、平移配准或 ICP；归一化源坐标按 1:1 映射到声明的 mm 坐标，不代表真实制造尺寸。',
        '- 执行成功、有效实体、跨后端一致、独立参考几何一致是不同指标。',
        '- BREP 几何通过：完整有效重构、实体数一致，体积/面积/包围盒相对误差与对称差体积比均不超过固定阈值。',
        f'- 固定阈值：`{config["property_tolerances"]}`。STEP 参考使用作者几何而非从本项目 IR 生成。',
        '- 采样 Chamfer 为双向最近邻平方距离均值，再除参考包围盒对角线平方；采样 Hausdorff 除参考对角线。',
        f'- 采样点数 {config["mesh_samples"]}，种子 {config["mesh_seed"]}。这些是采样近似，不是精确曲面 Hausdorff。',
        '- 下列 95% Wilson 区间是描述性二项近似；未进行有限总体修正。两层平衡抽样不能直接汇总称为整个 WHUCAD 成功率。', '',
        '## 2. 全部执行结果', '',
        '| 实验 | 层 | 后端 | 尝试 | 完整执行 | 有效完整 | 完整执行率 [95% CI] | 部分输出 |',
        '|---|---|---|---:|---:|---:|---|---:|',
    ]
    for s in stats:
        lo, hi = s['full_execution_wilson_95']
        text.append(f"| {s['suite']} | {s['stratum']} | {s['backend']} | {s['attempted']} | "
                    f"{s['full_execution']} | {s['valid_full']} | {s['full_execution_rate']:.1%} "
                    f"[{lo:.1%}, {hi:.1%}] | {s['partial_outputs']} |")
    text += ['', '## 3. 独立 STEP 参考评价', '',
             '通过数以所有尝试为分母保留覆盖限制；条件通过率只在实际获得 STEP 比较的完整模型上计算。', '',
             '| 实验 | 层 | 后端 | 尝试 | 参考可得 | 已比较 | 属性通过 | BREP 通过 |',
             '|---|---|---|---:|---:|---:|---:|---:|']
    for s in stats:
        if s['stratum'] == 'analytic':
            continue
        text.append(f"| {s['suite']} | {s['stratum']} | {s['backend']} | {s['attempted']} | "
                    f"{s['step_available']} | {s['step_evaluated']} | {s['step_properties_pass']} | {s['step_brep_pass']} |")
    text += ['', '## 4. 解析案例与坐标变换验证', '',
             '8 个建模示例加 18 个矩形块尺度/旋转/平移控制，共 26 个案例。圆角、倒角示例没有独立闭式体积标签，仅测执行与后端一致性。', '',
             '| 后端 | 完整执行 | 可作解析比较 | 解析比较通过 |', '|---|---:|---:|---:|']
    for s in stats:
        if s['stratum'] == 'analytic':
            text.append(f"| {s['backend']} | {s['full_execution']}/{s['attempted']} | "
                        f"{s['analytic_evaluated']} | {s['analytic_pass']} |")
    text += ['', '## 5. 几何误差（中位数 / P95 / 最大值）', '',
             '仅下表注明为 full 的结果可作为完整模型误差；prefix 结果单独标识，不计入完整成功。', '',
             '| 实验 | 层 | 后端 | 参考 | 完整 | 指标 | N | Median | P95 | Max |',
             '|---|---|---|---|---|---|---:|---:|---:|---:|']
    for m in metrics:
        text.append(f"| {m['suite']} | {m['stratum']} | {m['backend']} | {m['reference_type']} | "
                    f"{m['full_execution']} | {m['metric']} | {m['n']} | {m['median']:.4g} | "
                    f"{m['p95']:.4g} | {m['max']:.4g} |")
    text += ['', '## 6. 失败原因', '', '| 实验 | 层 | 后端 | 原因 | 数量 |', '|---|---|---|---|---:|']
    for f in failures:
        text.append(f"| {f['suite']} | {f['stratum']} | {f['backend']} | {f['category']} | {f['count']} |")
    text += ['', '### 6.1 分层失败漏斗（解码 → 重构 → 几何等价）', '',
             '失败不是单一"跑不通"：解码拒绝、后端拒绝/崩溃、几何不一致属于不同层，需分开计数与解释。', '',
             '| 层 | 后端 | 尝试 | 解码成功 | 完整重构 | 参考比较通过 | 解码失败率 | 重构失败率 | 参考不一致率 | 端到端成功率 |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for item in analysis['funnel']:
        text.append(f"| {item['suite']} / {item['stratum']} | {item['backend']} | {item['attempted']} | {item['decoded']} | "
                    f"{item['reconstructed']} | {item['reference_passed']} | "
                    f"{_pct(item['decode_failure_rate'])} | {_pct(item['reconstruct_failure_rate'])} | "
                    f"{_pct(item['reference_failure_rate'])} | {_pct(item['end_to_end_rate'])} |")
    text += ['', '### 6.2 各层失败原因分布', '',
             '| 层 | 后端 | 层 | 类别 | 数量 |', '|---|---|---|---|---:|']
    for item in analysis['failure_reasons']:
        text.append(f"| {item['suite']} / {item['stratum']} | {item['backend']} | {item['layer']} | {item['category']} | {item['count']} |")
    tail = analysis['high_tail']
    text += ['', f"### 6.3 {tail['backend'].capitalize()} 对称差高尾样本（≥ P95）", '',
             f"指标 `{tail['metric']}`，分位 `{tail['quantile']}`，按实验套件和数据层分别计算阈值，共 {tail['count']} 个样本。", '',
             tail['explanation'], '',
             '| 样本 | 层 | 参考 | 对称差 | 体积误差 | 包围盒误差 | 采样 Hausdorff | 是 P95 的倍数 |',
             '|---|---|---|---:|---:|---:|---:|---:|']
    for sample in tail['samples']:
        text.append(f"| {sample['suite']} / {sample['id']} | {sample['stratum']} | {sample['reference_type']} | "
                    f"{_num(sample['symmetric_difference_relative_volume'])} | "
                    f"{_num(sample['volume_relative_error'])} | {_num(sample['bbox_relative_error'])} | "
                    f"{_num(sample['hausdorff_sampled_normalized'])} | {_num(sample['multiple_of_p95'])} |")
    text += ['', '端到端通过率为参考比较通过数/全部尝试数；未评价不算通过，也不等同于几何错误。验证集和测试集按 suite 分开。', '', '每个高尾样本需逐个查看其布尔历史/重建序列，再判断是 FreeCAD 特有缺陷还是共享前端误差被放大。', '',
             '高级特征/拓扑选择无法解析时显式拒绝，不能通过删除特征伪装成完整重构。', '',
             '## 7. 结论与不能声称的内容', '',
             '- 本轮为限定操作集的跨后端重构实验；不是全特征 CAD 转换或全数据集基准。',
             '- CadQuery 和 FreeCAD 共享 OCCT 生态，不能视为两个独立几何内核；CadQuery 没有 FreeCAD 原生特征历史。',
             '- 与作者 STEP 的属性与对称差体积一致，比单纯跨后端一致更有说服力，但不证明原生参数约束或命名拓扑完全一致。',
             '- 工业 CAD COM 适配与完整拓扑匹配尚未完成；是否满足多平台验收需导师确认。',
             '- 大模型/多智能体未实际调用时，不给出其效果、优越性、token 消耗或消融结论。',
             '- 可选 LLM 工作流不再重写 IR，而是基于确定性中性序列规划平台建模序列与几何拓扑选择；'
              '草稿只有在回跑后与确定性结果几何一致才会被采纳，否则整体丢弃。',
              '- LLM 路径不执行模型生成的 Python：模型只返回 JSON，由平台编译器转成原生脚本。',
             '- 规则方法没有学习训练过程；validation 用于工程检查，test 结果不得用于事后挑选阈值或无披露地改代码。',
             '- 时间统计在本机有限并发下测得，不作为跨机器或 API 公平耗时比较。', '',
             f'尚无执行回执的样本数：{len(missing)}。', '',
             '本轮沿用已查看过的 WHUCAD 测试样本，属于软件回归验证，不作为新的未见测试。', '',
             '原始证据位于每个样本的 job.json、receipt.json、summary.json、IR、几何文件与日志。',
             '统计表见 per_sample.csv、geometry_metrics.csv、feature_coverage.csv、failures.csv 与 results.json。',
             '采样指标底噪/扰动检验及原生参数编辑检验由附加脚本写入 supplementary 目录，未运行不得声称完成。', '']
    (dest / 'REPORT.md').write_text('\n'.join(text), encoding='utf-8')
    figures(rows, failures, comparisons, dest)
    # Compact source-controlled evidence; bulky models and machine-specific logs stay in runs/.
    published = protocol / 'results'
    published.mkdir(exist_ok=True)
    for p in dest.iterdir():
        if p.is_file():
            shutil.copy2(p, published / p.name)
    print(f'Report: {dest / "REPORT.md"}', flush=True)
    return report_data


def figures(rows, failures, comparisons, dest):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({'font.size': 10, 'svg.fonttype': 'none'})
    selected = [r for r in rows if r['suite'] == 'test_rule']
    if not selected:
        return
    fig, ax = plt.subplots(figsize=(8, 4.5))
    x = np.arange(2)
    for i, backend in enumerate(('cadquery', 'freecad')):
        values, low, high = [], [], []
        for stratum in ('manual', 'augmented'):
            group = [r for r in selected if r['backend'] == backend and r['stratum'] == stratum]
            n, k = len(group), sum(r['full_execution'] for r in group)
            rate = k / n if n else 0
            interval = wilson(k, n) or [0, 0]
            values.append(rate * 100)
            low.append((rate - interval[0]) * 100)
            high.append((interval[1] - rate) * 100)
        ax.bar(x + (i - 0.5) * 0.34, values, width=0.34, label=backend,
               yerr=[low, high], capsize=4)
    ax.set(xticks=x, xticklabels=['Manual (balanced test subset)', 'Augmented (balanced test subset)'],
           ylabel='Full execution rate (%)', ylim=(0, 105), title='WHUCAD full execution, Wilson 95% intervals')
    ax.legend()
    ax.grid(axis='y', alpha=.2)
    fig.tight_layout()
    for ext in ('png', 'svg'):
        fig.savefig(dest / f'01_execution_rates.{ext}', dpi=180)
    plt.close(fig)
    counts = Counter()
    for f in failures:
        if f['suite'] == 'test_rule' and f['backend'] == 'cadquery':
            counts[f['category']] += f['count']
    if counts:
        names, values = zip(*counts.most_common())
        fig, ax = plt.subplots(figsize=(9, max(3, len(names) * .35)))
        ax.barh(list(reversed(names)), list(reversed(values)), color='#6677aa')
        ax.set(xlabel='Samples (CadQuery, balanced test subset)', title='First failure / unsupported feature categories')
        fig.tight_layout()
        for ext in ('png', 'svg'):
            fig.savefig(dest / f'02_failure_categories.{ext}', dpi=180)
        plt.close(fig)
    groups = defaultdict(list)
    for c in comparisons:
        if c['suite'] == 'test_rule' and c['type'] == 'external_reference' and c['full_execution']:
            groups[(c['stratum'], c['backend'])].append(c['chamfer_squared_normalized'])
    if groups:
        fig, ax = plt.subplots(figsize=(8, 4.5))
        keys = sorted(groups)
        ax.boxplot([groups[k] for k in keys], tick_labels=['\n'.join(k) for k in keys], showfliers=True)
        ax.set(yscale='log', ylabel='Normalized sampled squared Chamfer',
               title='Official STL comparison (completed outputs only; nonzero sampling floor)')
        ax.grid(axis='y', alpha=.2)
        fig.tight_layout()
        for ext in ('png', 'svg'):
            fig.savefig(dest / f'03_official_mesh_errors.{ext}', dpi=180)
        plt.close(fig)