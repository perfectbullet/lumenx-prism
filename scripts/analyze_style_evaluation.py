"""Analyze a frozen export offline. Keep all repeats; never select a best result."""
import argparse
import csv
import hashlib
import itertools
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median


def selection_scope(data):
    return {**data, 'idv2v': [r for r in data['idv2v'] if r.get('control_mode') == 'sam3_person']}


def comparable(a, b):
    """Specification equality is necessary, not sufficient for causal comparison."""
    keys = ('output_width', 'output_height', 'output_fps', 'output_frames')
    return all(a['metrics'].get(k) is not None and
               a['metrics'].get(k) == b['metrics'].get(k) for k in keys)


def pair_rows(data):
    grouped = defaultdict(lambda: defaultdict(list))
    for model, records in data.items():
        for row in records:
            if row.get('pair_key'):
                grouped[row['pair_key']][model].append(row)
    output = []
    for key, models in sorted(grouped.items()):
        for a, b in itertools.product(models.get('idv2v', []), models.get('remake', [])):
            reviewed = all(x['job'].get('quality_status') in ('accepted', 'rejected') for x in (a, b))
            output.append({
                'pair_key': key, 'case': b['case_title'], 'style': b['style_name'],
                'idv2v_job_id': a['job']['_id'], 'remake_job_id': b['job']['_id'],
                'idv2v_control_mode': a['control_mode'],
                'idv2v_config_revision': (a['job'].get('model_config') or {}).get('revision'),
                'idv2v_review': a['job'].get('quality_status'), 'remake_review': b['job'].get('quality_status'),
                'idv2v_input_status': a['input_eligibility'],
                'same_output_spec': comparable(a, b), 'both_reviewed': reviewed,
                'control_verified_and_same_spec': a['input_eligibility'] == 'control_accepted' and comparable(a, b),
                'reference_comment_flag': 'reference_mentioned' in a['comment_tags'] or 'reference_mentioned' in b['comment_tags'],
                'idv2v_seconds': a['metrics'].get('comfy_seconds'), 'remake_seconds': b['metrics'].get('comfy_seconds'),
                'idv2v_output_fps': a['metrics'].get('output_fps'), 'remake_output_fps': b['metrics'].get('output_fps'),
                'idv2v_output_seconds': a['metrics'].get('output_seconds'), 'remake_output_seconds': b['metrics'].get('output_seconds'),
                'idv2v_notes': a['job'].get('review_notes'), 'remake_notes': b['job'].get('review_notes'),
            })
    return output


def describe(rows):
    groups = defaultdict(list)
    for r in rows:
        m = r['metrics']
        key = (r['control_mode'], (r['job'].get('model_config') or {}).get('revision'),
               m.get('output_width'), m.get('output_height'), m.get('output_fps'),
               m.get('window_count'), m.get('computed_frames'))
        groups[key].append(r)
    result = []
    for key, items in sorted(groups.items(), key=lambda x: str(x[0])):
        t = [x['metrics']['comfy_seconds'] for x in items if x['metrics'].get('timing_complete') and x['metrics'].get('comfy_seconds') is not None]
        v = [x['metrics']['gpu_observed_gib'] for x in items if x['metrics'].get('gpu_observed_gib') is not None]
        result.append({'stratum': key, 'count': len(items), 'complete_timing_count': len(t),
                       'comfy_min_median_max_seconds': [min(t), median(t), max(t)] if t else None,
                       'gpu_observed_min_max_gib': [min(v), max(v)] if v else None})
    return {'records': len(rows), 'reviews': dict(Counter(x['job'].get('quality_status') for x in rows)), 'strata': result}


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('snapshot', type=Path); parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    # Validate the frozen evidence before deriving anything from it.
    for name, expected in json.loads((args.snapshot / 'checksums.json').read_text()).items():
        assert hashlib.sha256((args.snapshot / name).read_bytes()).hexdigest() == expected, name
    data = {m: [json.loads(s) for s in (args.snapshot / m / 'records.jsonl').read_text().splitlines()] for m in ('idv2v', 'remake')}
    # Current selection scope: only SAM3 ID-V2V tasks, irrespective of review outcome.
    data = selection_scope(data)
    args.out.mkdir(parents=True, exist_ok=False)
    for model, rows in data.items():
        target = args.out / model
        target.mkdir()
        ids = {r['job']['_id'] for r in rows}
        (target / 'records.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
        for name in ('tasks.csv', 'reviews.csv', 'media-index.csv'):
            with (args.snapshot / model / name).open(encoding='utf-8-sig', newline='') as f:
                reader = csv.DictReader(f)
                fields = reader.fieldnames
                selected = [r for r in reader if r['job_id'] in ids]
            with (target / name).open('w', encoding='utf-8-sig', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader(); writer.writerows(selected)
        reports = target / 'technical-reports'
        reports.mkdir()
        for job_id in sorted(ids):
            source = args.snapshot / model / 'technical-reports' / (job_id + '.json')
            if source.exists():
                shutil.copyfile(source, reports / source.name)
        if model == 'idv2v':
            controls = {r[k] for r in rows for k in ('preparation_id', 'control_origin_id') if r.get(k)}
            preparations = [json.loads(s) for s in (args.snapshot / model / 'preparations.jsonl').read_text().splitlines()]
            (target / 'preparations.jsonl').write_text(''.join(json.dumps(p, ensure_ascii=False) + '\n' for p in preparations if p['_id'] in controls))
    pairs = pair_rows(data)
    with (args.out / '共同输入配对表.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(pairs[0]) if pairs else ['pair_key'])
        writer.writeheader()
        for p in pairs:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v for k, v in p.items()})
    summary = {m: describe(r) for m, r in data.items()}
    summary['scope'] = {'idv2v_control_mode': 'sam3_person', 'source_snapshot': str(args.snapshot)}
    summary['pairing'] = {'groups': len(set(p['pair_key'] for p in pairs)), 'all_combinations': len(pairs),
                          'sam3_combinations': sum(p['idv2v_control_mode'] == 'sam3_person' for p in pairs),
                          'verified_control_and_equal_spec': sum(p['control_verified_and_same_spec'] for p in pairs)}
    (args.out / 'analysis.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
