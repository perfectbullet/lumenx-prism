"""Offline TeleStyle batch selection; retains failures and all review outcomes."""
import argparse
import csv
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

BATCH = 'telestyle-v2-20261127-standard-rerun1'


def select_batch(rows, batch=BATCH):
    return [r for r in rows if (r['job']['request'].get('context') or {}).get('batch') == batch]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--comparison', type=Path, required=True)
    args = parser.parse_args()
    for name, expected in json.loads((args.snapshot / 'checksums.json').read_text()).items():
        assert hashlib.sha256((args.snapshot / name).read_bytes()).hexdigest() == expected, name
    rows = [json.loads(s) for s in (args.snapshot / 'telestyle/records.jsonl').read_text().splitlines()]
    selected = select_batch(rows)
    args.out.mkdir(parents=True, exist_ok=False)
    target = args.out / 'telestyle'; target.mkdir()
    ids = {r['job']['_id'] for r in selected}
    (target / 'records.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in selected))
    for name in ('tasks.csv', 'reviews.csv', 'media-index.csv'):
        with (args.snapshot / 'telestyle' / name).open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f); fields = reader.fieldnames
            kept = [r for r in reader if r['job_id'] in ids]
        with (target / name).open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader(); writer.writerows(kept)
    reports = target / 'technical-reports'; reports.mkdir()
    for job_id in sorted(ids):
        source = args.snapshot / 'telestyle/technical-reports' / (job_id + '.json')
        if source.exists(): shutil.copyfile(source, reports / source.name)
    groups = defaultdict(list)
    for r in selected:
        m = r['metrics']; groups[(m['output_width'], m['output_height'], m['output_fps'], m['output_frames'])].append(r)
    strata = []
    for key, group in sorted(groups.items(), key=lambda x: str(x[0])):
        ts = [r['metrics']['comfy_seconds'] for r in group if r['metrics']['timing_complete'] and r['metrics']['comfy_seconds'] is not None]
        strata.append({'output_spec': key, 'n': len(group), 'reviews': dict(Counter(r['job']['quality_status'] for r in group)),
                       'comfy_seconds_min_median_max': [min(ts), median(ts), max(ts)] if ts else None})
    summary = {'source_snapshot': str(args.snapshot), 'batch': BATCH, 'retained_total': len(rows), 'selected': len(selected),
               'technical': dict(Counter(r['job']['status'] for r in selected)),
               'reviews': dict(Counter(r['job']['quality_status'] for r in selected)), 'strata': strata,
               'comments': [{'job_id': r['job']['_id'], 'notes': r['job']['review_notes']} for r in selected if r['job'].get('review_notes')]}
    comparisons = {m: [json.loads(s) for s in (args.comparison / m / 'records.jsonl').read_text().splitlines()] for m in ('idv2v', 'remake')}
    pairs = []
    for t in selected:
        if not t.get('pair_key'): continue
        matches = {m: [r for r in records if r.get('pair_key') == t['pair_key']] for m, records in comparisons.items()}
        for a in matches['idv2v']:
            for b in matches['remake']:
                pairs.append({'case': t['case_title'], 'style': t['style_name'], 'pair_key': t['pair_key'],
                              'telestyle_job': t['job']['_id'], 'idv2v_job': a['job']['_id'], 'remake_job': b['job']['_id'],
                              'telestyle_review': t['job']['quality_status'], 'idv2v_review': a['job']['quality_status'], 'remake_review': b['job']['quality_status'],
                              'warning': 'Same source/reference hashes; different GPUs/output FPS may apply. Not a pure speed benchmark.'})
    with (args.out / '三模型共同输入索引.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(pairs[0]) if pairs else ['pair_key']); writer.writeheader(); writer.writerows(pairs)
    summary['three_model_common_groups'] = len({r['pair_key'] for r in pairs})
    summary['three_model_common_telestyle_reviews'] = dict(Counter(r['telestyle_review'] for r in pairs))
    (args.out / 'analysis.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    checksums = {str(f.relative_to(args.out)): hashlib.sha256(f.read_bytes()).hexdigest() for f in args.out.rglob('*') if f.is_file()}
    (args.out / 'checksums.json').write_text(json.dumps(checksums, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__': main()
