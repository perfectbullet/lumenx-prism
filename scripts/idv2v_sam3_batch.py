"""Restartable, bounded HTTP coordinator; inference remains in Prism API/workers.

No automatic quality approval, inference retry or person-box invention.
Create STOP in the run directory to stop dispatching; queued jobs remain intact.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx

BATCH = 'id-v2v-sam3-20261126-v1'
TERMINAL = {'succeeded', 'failed', 'cancelled'}


def eligible(case):
    source = case.get('source_media') or {}
    duration = source.get('duration_seconds')
    if source.get('kind') != 'video':
        return '没有原视频'
    if not isinstance(duration, (float, int)) or not 0 < duration < 5:
        return '时长未知或不满足严格小于5秒'
    if case.get('suite') == 'showcase':
        return '展示素材，不作为原视频'


def prompts(style):
    vocabulary = style['edit_style_prompt']
    common = ('Restyle the source shot into ' + vocabulary + '. Match the edited first frame. '
              'Preserve the original people, person count, identities, clothing design, expressions, '
              'gaze, mouth timing, body motion, props, background layout, framing, occlusion and duration. '
              'Change only visual rendering. Do not add people, objects, text or new actions.')
    return {'idv2v': common, 'remake':
            'subject_definitions:\n<Video 1> supplies the source scene, people, movement and timing.\n'
            '<Picture 1> is the matching first frame rendered in the target style.\n\n'
            'summary:\n[video editing] ' + common + '\n\n'
            'retention_analysis:\nPreserve source content and performance. Picture 1 supplies rendering only.\n\n'
            'detailed_description:\n' + common + '\n\n'
            'overall_soundscape:\nRetain the source soundtrack if present; otherwise silence.\n\n'
            'non_diegetic_music:\nNo added music.'}


class Coordinator:
    def __init__(self, root, base):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.file = self.root / 'state.json'
        self.client = httpx.Client(base_url=base, trust_env=False, timeout=90)
        self.state = json.loads(self.file.read_text()) if self.file.exists() else None

    def api(self, method, path, body=None, key=None):
        response = self.client.request(method, path, json=body,
                                       headers={'Idempotency-Key': key} if key else {})
        response.raise_for_status()
        return response.json()

    def save(self):
        self.state['updated_at'] = datetime.now(timezone.utc).isoformat()
        tmp = self.file.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2))
        tmp.replace(self.file)
        self.write_summary()

    def write_summary(self):
        rows = self.state['rows']
        counts = Counter(r['phase'] for r in rows)
        lines = ['# 风格迁移后台批测', '', f'批次：{BATCH}',
                 '8条完整源片×2种风格；风格首帧→SAM3 person控制→ID-V2V视频。',
                 '自动选图只用于批测，不代表人工构图检查或效果通过；已有人工选择不覆盖。',
                 '不自动重跑失败推理。输入、提示词、实际任务ID均保存在同目录state.json。',
                 '', f'更新时间：{self.state.get("updated_at")}', f'组合状态：{dict(counts)}', '',
                 '## 用例筛选', '']
        lines += [f'- {r["title"]}：{r["reason"]}' for r in self.state['skipped_cases']]
        lines += ['', '## 任务明细', '', '| 用例 | 风格 | 组合状态 | 模型状态或跳过原因 |',
                  '| --- | --- | --- | --- |']
        for row in rows:
            jobs = '; '.join(f'{m}: {j.get("status", "未提交")} {j.get("id", "")} {j.get("reason", "")}'
                             for m, j in row.get('videos', {}).items())
            lines.append(f'| {row["title"]} | {row["style"]["name"]} | {row["phase"]} | {jobs or row.get("error", "")} |')
        (self.root / 'summary.md').write_text('\n'.join(lines) + '\n')

    def initialize(self):
        matrix=json.loads((self.root/'matrix.json').read_text())
        cases={c['id']:c for c in self.api('GET','/v1/video-test-cases?limit=100')['items']}
        library=self.api('GET','/v1/video-style-library')
        styles={s['id']:s for s in library['items']}
        model=next(p for p in self.api('GET','/v1/idv2v/profiles')['items'] if 'sam3_person' in p['control_modes'])
        rows=[]
        for entry in matrix['rows']:
            case=cases[entry['case_id']];source=case['source_media']
            if source['sha256']!=entry['source_sha256']:raise ValueError('Source changed since matrix preparation')
            rows.append({**entry,'title':entry['case_title'],'source':source,'style':styles[entry['style_id']],'phase':'new','videos':{}})
        self.state={'batch':BATCH,'created_at':time.time(),'models':{'idv2v':model['id']},'image_model':library['default_image_model_id'],'rows':rows,'skipped_cases':[],'status':'running'}
        self.save()

    def plan(self, row):
        return self.api('GET', '/v1/video-style-plans/' + row['plan_id'])

    def process(self, row, capacity):
        key = BATCH + ':' + row['case_id'] + ':' + row['style']['id']
        if row['phase'] == 'new':
            p = self.api('POST', '/v1/video-test-cases/' + row['case_id'] + '/style-plans',
                         {'style_sample_id': row['style']['id'], 'frame_index': 0})
            if p['source_video']['id'] != row['source']['id'] or p['frame_index'] != 0:
                raise ValueError('源视频或起始帧已变动')
            row['plan_id'] = p['id']
            row['phase'] = 'image_pending'
            self.save()
        if row['phase'] == 'image_pending':
            if capacity['images'] >= 2:
                return
            p = self.plan(row)
            if p.get('selected_frame'):
                # Never replace a user's selection. Its provenance remains in the plan.
                row['selection'] = 'reuse_existing'
                row['phase'] = 'video_pending'
                self.save()
            elif capacity['images'] < 2:
                if 'image_payload' not in row:
                    row['image_payload'] = {'expected_revision': p['revision'], 'seed': 42,
                                            'batch_size': 1, 'model_config_id': self.state['image_model']}
                    self.save()
                job = self.api('POST', '/v1/video-style-plans/' + p['id'] + '/images',
                               row['image_payload'], key + ':image')
                row['image_job_id'] = job['id']
                row['phase'] = 'image_running'
                capacity['images'] += 1
                self.save()
        if row['phase'] == 'image_running':
            p = self.plan(row)
            job = next(j for j in p['image_jobs'] if j['id'] == row['image_job_id'])
            if job['status'] == 'failed':
                row.update(phase='failed', error='首帧生成失败：' + str(job.get('error_code')))
                self.save()
                return
            if job['status'] == 'succeeded':
                if p.get('selected_frame'):
                    if p['selected_frame'].get('job_id') != job['id']:
                        row.update(phase='failed', error='运行期间用户选择了其他首帧，保留人工选择并停止本组合')
                        self.save()
                        return
                else:
                    if p['revision'] != row['image_payload']['expected_revision']:
                        raise ValueError('首帧生成期间方案已修改，停止自动选择')
                    a = next(a for a in job['artifacts'] if a['kind'] == 'image')
                    s = row['source']
                    if not a.get('width') or abs(a['width']/a['height']-s['width']/s['height'])/(s['width']/s['height']) > .06:
                        raise ValueError('生成首帧比例不符，停止本组合')
                    self.api('PUT', '/v1/video-style-plans/' + p['id'] + '/selection',
                             {'expected_revision': p['revision'], 'image_job_id': job['id'],
                              'media_id': a['id'], 'aligned': True})
                row.update(phase='video_pending', selection='batch_auto_unreviewed')
                self.save()
        if row['phase']=='video_pending':
            if capacity['videos'].get('idv2v',0)>=1:return
            p=self.plan(row);source=row['source']
            if not row.get('preparation_id'):
                payload={'model_config_id':self.state['models']['idv2v'],'source_video_media_id':source['id'],'control_mode':'sam3_person','preset':'landscape' if source['width']>source['height'] else 'portrait','target_fps':25 if source.get('fps')=='25/1' else 24}
                row['preparation_payload']=payload;self.save()
                prep=self.api('POST','/v1/idv2v/preparations',payload,BATCH+':control:'+source['id'])
                row['preparation_id']=prep['id'];self.save()
            prep=self.api('GET','/v1/idv2v/preparations/'+row['preparation_id'])
            row['control_status']=prep['status'];self.save()
            if prep['status']=='failed':row.update(phase='failed',error='SAM3 control: '+str(prep.get('error_code')));self.save();return
            if prep['status']!='succeeded':return
            if 'video_payload' not in row:
                row['video_payload']={'name':row['name'],'model_config_id':self.state['models']['idv2v'],'source_video_media_id':source['id'],'stylized_first_frame_media_id':p['selected_frame']['media']['id'],'preparation_id':row['preparation_id'],'prompt':prompts(row['style'])['idv2v'],'seed':42,'audio_mode':'preserve_source','context':{'case_id':row['case_id'],'style_plan_id':p['id'],'plan_revision':p['revision']}}
                self.save()
            job=self.api('POST','/v1/idv2v/jobs',row['video_payload'],key+':idv2v')
            row['videos']['idv2v']={'id':job['id'],'status':job['status']};row['phase']='video_running';capacity['videos']['idv2v']+=1;self.save()
        if row['phase']=='video_running':self.update_videos(row)

    def update_videos(self,row):
        for model,job in row['videos'].items():
            if job['status'] not in TERMINAL:
                actual=self.api('GET','/v1/idv2v/jobs/'+job['id'])
                job.update(status=actual['status'],error_code=actual.get('error_code'),quality_status=actual.get('quality_status'),artifacts=actual.get('result'))
        if row['videos'] and all(j['status'] in TERMINAL for j in row['videos'].values()):row['phase']='finished'

    def cycle(self):
        rows = self.state['rows']
        for row in rows:
            if row['phase'] in ('video_running', 'video_pending'):
                self.update_videos(row)
        capacity = {'images': sum(r['phase'] == 'image_running' for r in rows),
                    'videos': Counter(m for r in rows for m,j in r['videos'].items()
                                      if j.get('status') in {'queued', 'running'})}
        for row in rows:
            if (self.root / 'STOP').exists():
                self.state['status'] = 'dispatch_stopped'
                self.save()
                return False
            if row['phase'] in ('failed', 'finished'):
                continue
            try:
                self.process(row, capacity)
                row.pop('transient_error', None)
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                # Transient errors retain persisted POST body/key; failed inference never retried.
                row['transient_error'] = str(exc)[:500]
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                    row.update(phase='failed', error=exc.response.text[:500])
            except (ValueError, KeyError, StopIteration) as exc:
                row.update(phase='failed', error=str(exc))
            self.save()
        if all(r['phase'] in ('failed', 'finished') for r in rows):
            self.state['status'] = 'completed'
            self.save()
            return False
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-dir', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:17178')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--background', action='store_true')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    coordinator = Coordinator(args.run_dir, args.base_url)
    if args.resume:
        (coordinator.root / 'STOP').unlink(missing_ok=True)
        if coordinator.state is not None:
            coordinator.state['status']='running'
            coordinator.save()
    if args.background:
        pidfile = coordinator.root / 'coordinator.pid'
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), 0)
                raise SystemExit('Coordinator already running')
            except ProcessLookupError:
                pass
        with (coordinator.root / 'coordinator.log').open('a') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                                        '--run-dir', str(coordinator.root.resolve()), '--base-url', args.base_url],
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        pidfile.write_text(str(process.pid))
        print(json.dumps({'pid': process.pid, 'state': str(coordinator.file)}))
        return
    with (coordinator.root / 'coordinator.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if coordinator.state is None:
            coordinator.initialize()
        if args.prepare_only:
            print(json.dumps({'combinations': len(coordinator.state['rows']),
                              'skipped_cases': len(coordinator.state['skipped_cases'])}))
            return
        while time.time() - coordinator.state['created_at'] < 72 * 3600:
            try:
                if not coordinator.cycle():
                    return
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                (coordinator.root / 'last-error.txt').write_text(str(exc)[:1000])
            time.sleep(60)
        coordinator.state['status'] = 'dispatch_expired_after_72h'
        coordinator.save()


if __name__ == '__main__':
    main()
