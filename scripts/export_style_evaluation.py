"""Freeze retained ID-V2V/Remake evidence. Read-only MongoDB; no inference calls.

Run inside the Prism checkout/environment. Export JSON evidence and UTF-8-BOM CSV;
videos remain indexed by immutable media IDs/hashes rather than downloaded in bulk.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from collections import Counter

BASE = 'http://192.168.8.231:17178'
KINDS = {'idv2v': 'idv2v_video_generation', 'remake': 'remake_video_generation'}
ALL_KINDS = {**KINDS, 'telestyle': 'video_style_transfer'}
PAGES = {'idv2v': 'idv2v-video', 'remake': 'remake-video', 'telestyle': 'video-style-transfer'}


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()
                if not any(s in str(k).lower() for s in ('api_key', 'access_key', 'secret', 'password', 'authorization', 'credential', 'mongodb_uri'))}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or timezone.utc).isoformat()
    return value


def write_json(path, value):
    path.write_text(json.dumps(clean(value), ensure_ascii=False, indent=2, default=str) + '\n')


def write_jsonl(path, rows):
    path.write_text(''.join(json.dumps(clean(r), ensure_ascii=False, default=str) + '\n' for r in rows))


def write_csv(path, rows, fields=None):
    fields = fields or list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            output = {}
            for key in fields:
                value = row.get(key)
                if isinstance(value, (dict, list)):
                    value = json.dumps(clean(value), ensure_ascii=False, default=str)
                if isinstance(value, str) and value.startswith(('=', '+', '-', '@')):
                    value = "'" + value  # Keep spreadsheet applications from executing cell formulas.
                output[key] = value
            writer.writerow(output)


def issue_tags(notes):
    # These are searchable comment labels, not numerical per-dimension scores or causes.
    vocabulary = {'mouth': r'嘴|唇|口型', 'face_eye': r'脸|眼|五官|牙', 'motion': r'动作|运动',
                  'temporal': r'闪|漂移|跳变', 'background': r'背景', 'style': r'画风|风格',
                  'reference_mentioned': r'首帧|参考图|图片本来'}
    return [label for label, pattern in vocabulary.items() if re.search(pattern, notes or '')]


def metric(job):
    request = job.get('request') or {}
    spec = job.get('source_spec') or {}
    artifacts = (job.get('result') or {}).get('artifacts', [])
    generated = next((a for a in artifacts if a.get('role') == 'generated_video'), {})
    duration = generated.get('duration_seconds') or spec.get('duration_seconds')
    execution = job.get('execution_timing') or {}
    seconds = execution.get('duration_ms')
    seconds = seconds / 1000 if isinstance(seconds, (float, int)) else None
    usage = job.get('resource_usage') or {}
    peak = usage.get('observed_gpu_used_peak_bytes')
    return {'output_width': generated.get('width', spec.get('width')),
            'output_height': generated.get('height', spec.get('height')),
            'output_fps': generated.get('fps', spec.get('fps')), 'output_seconds': duration,
            'output_frames': spec.get('frame_count'), 'model_frames': spec.get('model_frames'),
            'window_count': len(job.get('windows') or []) or None,
            'computed_frames': sum(w.get('model_frames', 0) for w in job.get('windows', [])) or spec.get('model_frames'),
            'comfy_seconds': seconds, 'timing_complete': execution.get('complete'),
            'seconds_per_output_second': seconds / duration if seconds is not None and duration else None,
            'total_seconds_including_wait': job.get('duration_ms') / 1000 if isinstance(job.get('duration_ms'), (int, float)) else None,
            'preprocess_seconds': (job.get('preprocessing_timing') or {}).get('duration_seconds'),
            'postprocess_seconds': (job.get('postprocessing_timing') or {}).get('duration_seconds'),
            'gpu_observed_gib': peak / 1024**3 if isinstance(peak, (int, float)) else None,
            'gpu_samples': usage.get('samples'), 'gpu_device': (usage.get('latest') or {}).get('device'),
            'runtime': (usage.get('latest') or {}).get('runtime'), 'ram_peak': 'not_collected',
            'audio_mode': request.get('audio_mode')}


def export(db, root, media_root, kinds=None):
    kinds = kinds or KINDS
    started = datetime.now(timezone.utc)
    root.mkdir(parents=True, exist_ok=False)
    jobs = list(db.ai_jobs.find({'type': {'$in': list(kinds.values())}, 'created_at': {'$lte': started}}).sort('created_at', 1))
    plans = {p['_id']: p for p in db.video_test_style_plans.find({})}
    cases = {c['_id']: c for c in db.video_test_cases.find({})}
    media_cache = {}
    def media(id):
        if not id: return {}
        if id not in media_cache: media_cache[id] = db.ai_media.find_one({'_id': id}) or {}
        return media_cache[id]
    prep_ids = {j['request'].get('preparation_id') for j in jobs if j['type'] == KINDS['idv2v']}
    preps = {p['_id']: p for p in db.ai_jobs.find({'_id': {'$in': list(prep_ids - {None})}})}
    for prep in list(preps.values()):
        origin_id = prep.get('control_origin_id')
        if origin_id and origin_id not in preps:
            origin = db.ai_jobs.find_one({'_id': origin_id})
            if origin: preps[origin_id] = origin
    records, flat = [], []
    document_gaps = []
    for model, kind in kinds.items():
        folder = root / model; folder.mkdir(); (folder / 'technical-reports').mkdir()
        own, media_rows, seen = [], [], set()
        for job in jobs:
            if job['type'] != kind: continue
            request = job.get('request') or {}; context = request.get('context') or {}
            plan = plans.get(context.get('style_plan_id'), {})
            case_id = context.get('case_id') or context.get('video_case_id') or plan.get('case_id')
            case = cases.get(case_id, {})
            refs = {a['id']: a for a in job.get('reference_snapshot', [])}
            source_id, frame_id = request.get('source_video_media_id'), request.get('stylized_first_frame_media_id')
            source = refs.get(source_id) or media(source_id); frame = refs.get(frame_id) or media(frame_id)
            prep = preps.get(request.get('preparation_id'), {})
            origin = preps.get(prep.get('control_origin_id'), prep)
            control_status = prep.get('control_quality_status', 'pending_review') if prep else 'not_available'
            origin_status = origin.get('control_quality_status', 'pending_review') if origin else 'not_available'
            if model in ('remake', 'telestyle'): eligibility = 'no_extra_control_required'
            elif 'rejected' in (control_status, origin_status): eligibility = 'control_rejected'
            elif control_status == origin_status == 'accepted': eligibility = 'control_accepted'
            else: eligibility = 'control_review_missing'
            style = plan.get('style_snapshot') or {}
            style_id = context.get('style_sample_id') or plan.get('style_sample_id')
            # Without frozen source/reference hashes and a style association, do not fabricate a matched pair.
            pair_key = '|'.join([source.get('sha256', ''), frame.get('sha256', ''), str(style_id or '')]) if source.get('sha256') and frame.get('sha256') and style_id else None
            snapshot = {key: job.get(key) for key in ('_id', 'type', 'status', 'phase', 'created_at', 'started_at', 'finished_at',
                'request', 'effective_prompt', 'negative_prompt', 'effective_parameters', 'workflow_snapshot', 'reference_snapshot',
                'source_spec', 'execution_timing', 'preprocessing_timing', 'postprocessing_timing', 'queue_timing',
                'resource_usage', 'quality_status', 'review_notes', 'reviewed_at', 'error_code', 'error_context', 'result',
                'windows', 'cache_admission', 'cache_cleanup', 'duration_ms', 'scheduling_paused', 'stop_reason')}
            config = job.get('model_config') or {}
            snapshot['model_config'] = {k: config.get(k) for k in ('id', 'name', 'revision', 'model', 'provider', 'comfyui_api_config_id')}
            entry = {'model': model, 'job': snapshot, 'case_id': case_id, 'case_title': case.get('title'),
                     'case_provenance': case.get('provenance'), 'style_id': style_id, 'style_name': style.get('name'),
                     'plan_id': plan.get('_id'), 'submitted_plan_revision': context.get('plan_revision'),
                     'current_plan_revision': plan.get('revision'),
                     'plan_metadata_note': 'Case/style names are current labels; media and submitted revision come from job snapshots.',
                     'preparation_id': prep.get('_id'), 'control_origin_id': origin.get('_id'),
                     'control_mode': prep.get('request', {}).get('control_mode', 'sam2_box') if prep else None,
                     'control_quality_status': control_status, 'control_origin_quality_status': origin_status,
                     'input_eligibility': eligibility, 'pair_key': pair_key,
                     'source_sha256': source.get('sha256'), 'reference_sha256': frame.get('sha256'),
                     'metrics': metric(job), 'comment_tags': issue_tags(job.get('review_notes'))}
            own.append(entry); records.append(entry)
            row = {k: entry.get(k) for k in ('model', 'case_id', 'case_title', 'style_id', 'style_name', 'plan_id',
                   'submitted_plan_revision', 'preparation_id', 'control_origin_id', 'control_mode', 'control_quality_status',
                   'control_origin_quality_status', 'input_eligibility', 'source_sha256', 'reference_sha256', 'pair_key')}
            row.update(job_id=job['_id'], name=request.get('name'), status=job.get('status'),
                       quality_status=job.get('quality_status', 'pending_review'), review_notes=job.get('review_notes', ''),
                       reviewed_at=job.get('reviewed_at'), seed=request.get('seed'), model_revision=config.get('revision'),
                       parameters=job.get('effective_parameters'), prompt=job.get('effective_prompt') or request.get('prompt'),
                       negative_prompt=request.get('negative_prompt'), error_code=job.get('error_code'),
                       comment_tags=entry['comment_tags'], source_media_id=source_id, reference_media_id=frame_id,
                       source_width=source.get('width'), source_height=source.get('height'), source_fps=source.get('fps'),
                       source_seconds=source.get('duration_seconds'),
                       task_url=BASE+'/tools/'+PAGES[model]+'?job='+job['_id'],
                       **entry['metrics'])
            flat.append(row)
            artifacts = [(a, a.get('role')) for a in (job.get('result') or {}).get('artifacts', [])]
            artifacts += [(source, 'source_video'), (frame, 'style_first_frame')]
            artifacts += [(a, 'control_'+str(a.get('role'))) for a in (prep.get('result') or {}).get('artifacts', [])]
            for artifact, role in artifacts:
                id = artifact.get('id') or artifact.get('_id')
                if not id or (job['_id'], id, role) in seen: continue
                seen.add((job['_id'], id, role)); stored = media(id)
                media_rows.append({'job_id': job['_id'], 'role': role, 'media_id': id,
                                   'sha256': artifact.get('sha256') or stored.get('sha256'),
                                   'width': artifact.get('width') or stored.get('width'), 'height': artifact.get('height') or stored.get('height'),
                                   'download_url': BASE+'/v1/media/'+id+'/download'})
                if role == 'report':
                    try:
                        path = (media_root / stored['relative_path']).resolve()
                        if not path.is_relative_to(media_root.resolve()): raise ValueError('outside_media_root')
                        data = path.read_bytes()
                        if hashlib.sha256(data).hexdigest() != stored['sha256']: raise ValueError('hash_mismatch')
                        write_json(folder/'technical-reports'/(job['_id']+'.json'), json.loads(data))
                    except Exception as exc:
                        document_gaps.append({'model': model, 'job_id': job['_id'], 'report_id': id, 'reason': type(exc).__name__})
        write_jsonl(folder/'records.jsonl', own)
        model_flat = [r for r in flat if r['model'] == model]
        write_csv(folder/'tasks.csv', model_flat)
        write_csv(folder/'reviews.csv', [r for r in model_flat if r['quality_status'] in ('accepted','rejected')])
        write_csv(folder/'media-index.csv', media_rows)
        if model == 'idv2v': write_jsonl(folder/'preparations.jsonl', list(preps.values()))
    write_jsonl(root/'cases.jsonl', [v for k,v in cases.items() if k in {r['case_id'] for r in records}])
    write_jsonl(root/'plans.jsonl', [{k:v for k,v in p.items() if k not in ('image_jobs','video_runs')} for p in plans.values() if p['_id'] in {r['plan_id'] for r in records}])
    write_json(root/'summary.json', {m: {'records': len([r for r in flat if r['model']==m]),
        'technical': dict(Counter(r['status'] for r in flat if r['model']==m)),
        'reviews': dict(Counter(r['quality_status'] for r in flat if r['model']==m and r['status']=='succeeded')),
        'input_eligibility': dict(Counter(r['input_eligibility'] for r in flat if r['model']==m))} for m in kinds})
    write_json(root/'manifest.json', {'schema_version':1, 'snapshot_started_at':started, 'snapshot_finished_at':datetime.now(timezone.utc),
        'scope':'All retained jobs of selected types created by snapshot start; no atomic cross-collection transaction.', 'job_types': kinds,
        'warning':'Retained records are not an exhaustive execution history. Do not infer reliability from absence of deleted failures.',
        'redaction':'Credential-like object keys removed; no environment/configuration credentials exported.',
        'media_policy':'Media IDs/hashes/download indexes only; technical JSON reports copied and sanitized, no bulk video download.',
        'document_gaps':document_gaps, 'job_count':len(jobs)})
    checksums = {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
    write_json(root/'checksums.json', checksums)
    return {'out':str(root), 'jobs':len(jobs), 'document_gaps':len(document_gaps)}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',required=True);parser.add_argument('--models', nargs='+', choices=list(ALL_KINDS), default=list(KINDS));args=parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from lumenx_prism.history import MongoHistory
    repo=MongoHistory(os.environ['PRISM_MONGODB_URI'],'lumenx_prism')
    try:
        print(json.dumps(export(repo.client['lumenx_prism'],Path(args.out),Path(os.getenv('PRISM_MEDIA_ROOT','data/media')), {m:ALL_KINDS[m] for m in args.models}),ensure_ascii=False))
    finally:repo.close()


if __name__=='__main__':main()
