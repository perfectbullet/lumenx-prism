"""Resize only still-queued jobs from this experiment; preserve IDs and pause state."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parents[2]
ROOT = PROJECT/'data/experiments/h3_skill_agent/submissions/ep02-agent-standalone-v1'

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary=path.with_suffix('.pending')
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2))
    temporary.replace(path)

def main():
    env=dotenv_values(PROJECT/'.env')
    headers={'Authorization':'Bearer '+env['AI_SERVICE_API_KEY']} if env.get('AI_SERVICE_API_KEY') else {}
    with httpx.Client(base_url='http://192.168.8.231:17178',headers=headers,timeout=30,trust_env=False) as client:
        for case in ['S14a','S01','S13b_conflict','S13b_strict']:
            receipt=json.loads((ROOT/(case+'.json')).read_text());id=receipt['job_id']
            def get():
                response=client.get('/v1/jobs/'+id);response.raise_for_status();return response.json()
            job=get()
            if job['status']!='queued':
                print(json.dumps({'case':case,'action':'skipped','status':job['status']},ensure_ascii=False),flush=True)
                continue
            if (job['request']['width'],job['request']['height'])==(768,1344):
                print(json.dumps({'case':case,'action':'already_updated'},ensure_ascii=False),flush=True)
                continue
            original_held=bool(job.get('scheduling_paused'))
            if not original_held:
                response=client.post('/v1/jobs/'+id+'/pause')
                if response.status_code==409 and get()['status']!='queued':
                    print(json.dumps({'case':case,'action':'skipped_after_worker_claim'},ensure_ascii=False),flush=True)
                    continue
                response.raise_for_status()
            job=get()
            if job['status']!='queued' or not job.get('scheduling_paused'):
                raise RuntimeError('Job is not safely held; no update submitted.')
            prompt=job['request']['prompt'].replace('9:16','approximately 9:16').replace('2K','768×1344 pixels')
            prompt=prompt.replace('summary:\n','summary:\nOutput dimensions: 768×1344 pixels; portrait, approximately 9:16.\n',1)
            payload=job['request']|{'width':768,'height':1344,'prompt':prompt}
            fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            key='agent-768x1344-'+fingerprint
            path=ROOT/'updates/768x1344'/(case+'.json')
            record={'case':case,'job_id':id,'at':datetime.now(timezone.utc).isoformat(),
                    'before_revision':job.get('input_revision',1),'before_request':job['request'],
                    'was_held':original_held,'idempotency_key':key,'payload':payload}
            save(path,record)
            endpoint='/v1/videos/h3/ref2va/jobs/'+id+'/update'
            response=client.post(endpoint,json=payload,headers={'Idempotency-Key':key,'X-Input-Revision':str(job.get('input_revision',1))})
            response.raise_for_status()
            result=get()
            assert result['id']==id and result['request']==payload and not result.get('pending_input_revision')
            assert result['request']['reference_media_ids']==job['request']['reference_media_ids']
            assert result['created_at']==job['created_at']
            if not original_held:
                response=client.post('/v1/jobs/'+id+'/resume');response.raise_for_status()
            result=get()
            record.update(after_revision=result.get('input_revision'),status=result['status'],
                          paused_after=result.get('scheduling_paused',False),verified=True)
            save(path,record)
            print(json.dumps({'case':case,'id':id,'revision':record['after_revision'],'size':'768x1344','status':record['status'],'paused':record['paused_after']},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
