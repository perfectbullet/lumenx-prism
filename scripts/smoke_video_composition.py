#!/usr/bin/env python3
"""Reuse existing S12 results to test CPU composition only; never submit inference."""
import argparse
import json
import os
from pathlib import Path
import time
import traceback
import httpx
from dotenv import load_dotenv


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ops',required=True)
    parser.add_argument('--api',default='http://127.0.0.1:17178')
    parser.add_argument('--attempt',default='v1',help='Explicit new attempt key after a confirmed CPU composition failure')
    args=parser.parse_args();root=Path(__file__).resolve().parents[1];load_dotenv(root/'.env')
    ops=Path(args.ops);ops.mkdir(parents=True,exist_ok=True);state_path=ops/'state.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {'clips':[]}
    def save():
        tmp=state_path.with_suffix('.tmp');tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2));tmp.replace(state_path)
    headers={}
    if os.getenv('AI_SERVICE_API_KEY'):headers['Authorization']='Bearer '+os.environ['AI_SERVICE_API_KEY']
    with httpx.Client(base_url=args.api,headers=headers,timeout=180) as client:
        def api(method,url,**kwargs):
            response=client.request(method,url,**kwargs);response.raise_for_status();return response.json()
        for i in range(len(state['clips'])+1,6):
            response=httpx.get('http://192.168.100.201:8188/view',params={'filename':'generated_video.mp4',
                'subfolder':f'telestyle-s12-full-v1/shot{i:02d}','type':'output'},timeout=180)
            response.raise_for_status()
            media=api('POST','/v1/video-frames/media',files={'file':(f's12-shot{i:02d}.mp4',response.content,'video/mp4')})
            assert media['frame_count']==[49,76,69,116,35][i-1]
            state['clips'].append(media['id']);save();print('COMPOSITION_INPUT_READY',i,media['id'],flush=True)
        source='8c1b8f99-df96-5148-b872-79a56212eb5f'
        body={'name':'S12已有五镜头｜独立CPU合成验收','clips':[{'media_id':i} for i in state['clips']],
              'audio':{'mode':'source_track','source_video_media_id':source},'context':{'test':'s12-composition-cpu-v1'}}
        if not state.get('job_id'):
            job=api('POST','/v1/video-compositions/jobs',json=body,headers={'Idempotency-Key':'s12-composition-cpu-'+args.attempt})
            state['job_id']=job['id'];state['request']=body;save();print('COMPOSITION_SUBMITTED',job['id'],flush=True)
        deadline=time.monotonic()+1800
        while True:
            job=api('GET','/v1/video-compositions/jobs/'+state['job_id'])
            if job['status'] in ('succeeded','failed'):break
            if time.monotonic()>deadline:raise TimeoutError('Query the existing job; do not resubmit with a new key')
            time.sleep(3)
        (ops/'result.json').write_text(json.dumps(job,ensure_ascii=False,indent=2))
        if job['status']!='succeeded':raise RuntimeError(job.get('error_code'))
        report=next(a for a in job['result']['artifacts'] if a['role']=='report')
        response=client.get('/v1/media/'+report['id']+'/download');response.raise_for_status();details=response.json()
        assert details['frame_count']==345 and details['fps']=='24/1' and details['duration_seconds']==14.375
        (ops/'report.json').write_text(json.dumps(details,ensure_ascii=False,indent=2))
        video=next(a for a in job['result']['artifacts'] if a['role']=='composed_video')
        state.update(status='succeeded',video_media_id=video['id']);save()
        print('VIDEO_COMPOSITION_S12_COMPLETE',state['job_id'],'video_media_id='+video['id'],flush=True)

if __name__=='__main__':
    try:main()
    except Exception:
        traceback.print_exc();print('VIDEO_COMPOSITION_S12_FAILED',flush=True);raise SystemExit(1)
