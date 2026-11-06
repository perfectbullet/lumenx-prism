"""通过 Prism HTTP 提交冻结的整集执行包；默认只校验，--submit 才入队。

读取最终 prompt.txt 而非原始 Agent JSON。按 manifest 顺序提交，保留已完成
样片，参考图按哈希验证、复用或上传。每次 POST 前保存请求及稳定幂等键，
中断后可原命令重跑，不产生重复任务；不操作 ComfyUI、不恢复暂缓任务。
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import httpx
from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parents[2]
DATA = PROJECT / 'data/experiments/h3_skill_agent'
BASE = 'http://192.168.8.231:17178'

def digest(content):
    return hashlib.sha256(content).hexdigest()

def read(path):
    return json.loads(path.read_text())

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.pending')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')
    temp.replace(path)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submit', action='store_true')
    args = parser.parse_args()
    episode = DATA/'production/EP02-v1'
    manifest = read(episode/'manifest.json')
    validation = read(episode/'validation.json')
    assets = read(episode/'asset-catalog.json')['reference_images']
    if len(validation['clips']) != len(manifest['clips']) or not all(c['passed'] for c in validation['clips']):
        raise ValueError('Episode validation incomplete')
    if digest((DATA/manifest['source_path']).read_bytes()) != manifest['source_sha256']:
        raise ValueError('Source changed after freezing')
    for asset in assets:
        if digest((DATA/'materials'/asset['relative_path']).read_bytes()) != asset['sha256']:
            raise ValueError('Reference changed: '+asset['reference_code'])
    for clip in manifest['clips']:
        prompt = (episode/clip['prompt_path']).read_text()
        if digest(prompt.encode()) != clip['prompt_sha256'] or prompt != clip['request_template']['payload_without_image_ids']['prompt']:
            raise ValueError('Frozen prompt mismatch: '+clip['id'])
    new = [c['id'] for c in manifest['clips'] if not c['existing_candidates']]
    print(json.dumps({'validated':len(manifest['clips']), 'submit':new, 'reuse':[c['id'] for c in manifest['clips'] if c['existing_candidates']]},ensure_ascii=False),flush=True)
    if not args.submit:
        return
    directory = episode/'submissions'
    env = dotenv_values(PROJECT/'.env')
    headers = {'Authorization':'Bearer '+env['AI_SERVICE_API_KEY']} if env.get('AI_SERVICE_API_KEY') else {}
    with httpx.Client(base_url=BASE, headers=headers, timeout=90, trust_env=False) as client:
        # 全部已完成样片先回读确认，保留多个候选，不替用户做审美选择。
        reused = {}
        for clip in manifest['clips']:
            for candidate in clip['existing_candidates']:
                response = client.get('/v1/jobs/'+candidate['job_id'])
                response.raise_for_status()
                job = response.json()
                if job['status'] != 'succeeded':
                    raise ValueError('Existing candidate unavailable: '+candidate['job_id'])
                reused.setdefault(clip['id'],[]).append(candidate)
        save(directory/'reused-candidates.json', reused)
        cache_path = directory/'uploads.json'
        cache = read(cache_path) if cache_path.exists() else {}
        ids = {}
        for asset in assets:
            code = asset['reference_code']
            media_id = cache.get(code,{}).get('id') or asset.get('media_id')
            if media_id:
                response = client.get('/v1/media/'+media_id+'/download')
                if response.status_code == 404:
                    media_id = None
                else:
                    response.raise_for_status()
                    if digest(response.content) != asset['sha256']:
                        raise ValueError('Remote reference hash mismatch: '+code)
            if not media_id:
                path = DATA/'materials'/asset['relative_path']
                with path.open('rb') as stream:
                    response = client.post('/v1/media', files={'file':(path.name,stream,'image/png')})
                response.raise_for_status()
                media = response.json()
                if media['sha256'] != asset['sha256']:
                    raise ValueError('Upload mismatch: '+code)
                media_id = media['id']
            ids[code] = media_id
            cache[code] = {'id':media_id, 'sha256':asset['sha256'], 'base_url':BASE}
            save(cache_path,cache)
        report = {'base_url':BASE, 'endpoint':manifest['api_endpoint'], 'reused':reused, 'submitted':[]}
        # 入队顺序与剧本一致；跳过已完成片段，队列执行由服务端负责。
        for clip in sorted(manifest['clips'],key=lambda c:c['order']):
            if clip['existing_candidates']:
                continue
            payload = clip['request_template']['payload_without_image_ids'] | {'reference_media_ids':[ids[c] for c in clip['reference_codes']]}
            fingerprint = digest(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode())
            key = 'ep02-production-v1-'+fingerprint
            receipt_path = directory/(clip['id']+'.json')
            receipt = {'clip_id':clip['id'],'order':clip['order'],'endpoint':manifest['api_endpoint'],'base_url':BASE,'idempotency_key':key,'payload':payload,'submitted_at':datetime.now(timezone.utc).isoformat()}
            if receipt_path.exists():
                previous = read(receipt_path)
                if previous['idempotency_key'] != key:
                    raise ValueError('Saved request differs; do not overwrite batch')
                receipt = previous
            save(receipt_path,receipt)
            response = client.post(manifest['api_endpoint'], json=payload, headers={'Idempotency-Key':key})
            response.raise_for_status()
            job_id = response.json()['id']
            # POST 成功后立即保存编号，再回读；即使后续 GET 超时也能追溯。
            receipt.update(job_id=job_id,http_status=response.status_code)
            save(receipt_path,receipt)
            response = client.get('/v1/jobs/'+job_id)
            response.raise_for_status()
            job = response.json()
            for field in ('prompt','reference_media_ids','width','height','steps','duration_seconds'):
                if job['request'][field] != payload[field]:
                    raise ValueError('Server request mismatch: '+field)
            receipt.update(status=job['status'],queue_reason=job.get('waiting_reason') or job.get('queue_reason'))
            save(receipt_path,receipt)
            report['submitted'].append({'clip_id':clip['id'],'job_id':job_id,'status':job['status'],'queue_reason':job.get('waiting_reason') or job.get('queue_reason')})
            save(directory/'report.json',report)
            print(json.dumps(report['submitted'][-1],ensure_ascii=False),flush=True)
        report['completed_submission_at'] = datetime.now(timezone.utc).isoformat()
        save(directory/'report.json',report)
        print(json.dumps({'submitted':len(report['submitted']),'reused_clips':len(reused),'report':str(directory/'report.json')},ensure_ascii=False),flush=True)

if __name__ == '__main__':
    main()
