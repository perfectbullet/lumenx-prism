"""Durable Remake execution, with once-only submission and recoverable encoding."""
from datetime import timedelta
import json
import logging
import subprocess
import threading
import time
from .remake import KIND,RemakeJobs,Parameters,resolve,snapshot,file_hash,parse_prompt,sound_prompt
from .remake_media import prepare,ff
from .comfy_remake import ComfyRemake,graph
from .style_transfer import put_report
from .video_media import put_video
from .jobs import utcnow
from .model_configs import ConfigError
from .execution_timing import aggregate,from_history

LOG=logging.getLogger(__name__)

class RemakeWorker:
    def __init__(self,jobs,configs,media,worker_id,lease_seconds=60,adapter_factory=ComfyRemake):
        self.jobs=RemakeJobs(jobs.collection.database);self.configs=configs;self.media=media;self.worker_id=worker_id;self.lease_seconds=lease_seconds;self.adapter_factory=adapter_factory
    def run_once(self):
        job=self.jobs.claim_production(self.worker_id,[KIND],self.lease_seconds)
        if not job:return False
        done=threading.Event();lost=threading.Event();adapter=None;yielded=False;result=None;error=None;group=job['effective_parameters']['resource_group'];ex=job.get('execution');release=not ex or ex.get('state') in ('prepared','completed','failed')
        def save(**kw):
            if lost.is_set():raise ConfigError('job_ownership_lost')
            self.jobs.update_owned(job,**kw)
        def wait_resource(reason,seconds):
            if not job.get('resource_wait_started_at'):save(resource_wait_started_at=utcnow())
            self.jobs.defer(job,reason=reason,retry_seconds=seconds,memory=getattr(adapter,'memory_status',None))
        def heartbeat():
            while not done.wait(self.lease_seconds/3):
                try:
                    if self.jobs.heartbeat(job,self.lease_seconds):continue
                except Exception:pass
                lost.set();return
        thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
        try:
            config=resolve(self.configs,job['request']['model_config_id']);params=Parameters.model_validate(config['parameters'])
            if config['revision']!=job['model_config']['revision'] or config.get('_comfyui_runtime',{}).get('revision')!=job['model_config'].get('comfyui_runtime',{}).get('revision'):raise ConfigError('model_config_changed',409)
            if snapshot()!=job['workflow_snapshot']:raise ConfigError('remake_workflow_changed',409)
            if not self.jobs.acquire(job,group):
                wait_resource('gpu_busy_or_paused',params.queue_retry_seconds);yielded=True;return True
            now=utcnow();queue=dict(job.get('queue_timing') or {})
            queue.setdefault('initial_queue_wait_ms',max(0,round((job['started_at'].replace(tzinfo=now.tzinfo)-job['created_at'].replace(tzinfo=now.tzinfo)).total_seconds()*1000)))
            if job.get('resource_wait_started_at'):
                queue['resource_wait_ms']=queue.get('resource_wait_ms',0)+max(0,round((now-job['resource_wait_started_at'].replace(tzinfo=now.tzinfo)).total_seconds()*1000))
            save(waiting_reason=None,memory_wait=None,resource_wait_started_at=None,queue_timing=queue)
            adapter=self.adapter_factory({**config,'parameters':{**config['parameters'],'generation_min_free_vram_mb':job['effective_parameters']['generation_min_free_vram_mb']}})
            try:
                sample=adapter.sample_resources();prior=job.get('resource_usage') or {}
                if isinstance(sample.get('gpu_used_bytes'),int):save(resource_usage={'samples':prior.get('samples',0)+1,'observed_gpu_used_peak_bytes':max(prior.get('observed_gpu_used_peak_bytes',0),sample['gpu_used_bytes']),'latest':sample,'scope':'整卡轮询观察值，包含其他进程与模型缓存；非进程精确峰值','ram_peak':'not_collected','process_peak':'not_collected'})
            except Exception:pass
            folder=self.media.root/'remake'/job['_id'];folder.mkdir(parents=True,exist_ok=True)
            if not ex:
                save(phase='preparing_video');manifest=prepare(job,self.media,folder);spec=manifest['source_spec'];parse_prompt(job['request']['prompt'],spec['model_frames'])
                effective=sound_prompt(job['request']['prompt'],spec['has_audio'],job['request']['audio_mode'])
                save(input_manifest_sha256=file_hash(folder/'input-manifest.json'),source_spec=spec,effective_prompt=effective,prompt_adjustments=['声音两段已按原片实际音轨和本次音轨选项对齐；其余四段保持原文'],preprocessing_timing={'duration_seconds':manifest['elapsed_seconds']},phase='waiting_for_resource')
                node_info=adapter.preflight();save(node_info=node_info)
                if not adapter.idle():wait_resource('comfy_busy',5);yielded=True;return True
                video=adapter.upload_file(folder/'padded.mp4','prism/remake/'+job['_id']);reference=adapter.upload_file(folder/'reference.png','prism/remake/'+job['_id'])
                ex={'state':'prepared','submission_id':job['_id'],'workflow':graph(job,video,reference)};save(execution=ex)
            if ex['state']=='submitting':
                pid=adapter.locate(ex['submission_id'])
                if not pid:raise ConfigError('execution_outcome_unknown',503)
                ex.update(state='submitted',prompt_id=pid);save(execution=ex)
            if ex['state']=='prepared':
                if not adapter.idle():wait_resource('comfy_busy',5);yielded=True;return True
                admission=getattr(adapter,'cache_admission',None)
                if isinstance(admission,dict):save(cache_admission=admission)
                from .comfy_control import GPUControl
                if GPUControl(self.jobs.collection.database).paused():wait_resource('gpu_paused',5);yielded=True;return True
                ex.update(state='submitting',submitted_at=utcnow());save(execution=ex,phase='submitting');release=False
                pid=adapter.submit(ex['workflow'],ex['submission_id']);ex.update(state='submitted',prompt_id=pid);save(execution=ex,phase='inference')
            if ex['state']=='submitted':
                history=adapter.history(ex['prompt_id'])
                if not history or not history.get('status',{}).get('completed') and history.get('status',{}).get('status_str')!='error':
                    stamp=ex['submitted_at'];stamp=stamp.replace(tzinfo=utcnow().tzinfo) if stamp.tzinfo is None else stamp
                    if (utcnow()-stamp).total_seconds()>params.timeout_seconds:raise ConfigError('comfy_execution_timeout',504)
                    save(phase='inference',lease_until=utcnow()+timedelta(seconds=params.poll_seconds));yielded=True;return True
                timing=from_history(history)
                if timing:
                    queue=dict(job.get('queue_timing') or {});queue['native_queue_wait_ms']=max(0,round((timing['started_at']-ex['submitted_at'].replace(tzinfo=utcnow().tzinfo)).total_seconds()*1000))
                    save(execution_timing=aggregate([{'prompt_id':ex['prompt_id'],**timing}],1),queue_timing=queue)
                if history['status'].get('status_str')!='success':
                    ex['state']='failed';save(execution=ex,error_context={'phase':'inference','prompt_id':ex['prompt_id'],'message':str(history['status'].get('messages',[]))[-3000:]});release=True;raise ConfigError('comfy_execution_failed',502)
                candidates=[]
                for values in history.get('outputs',{}).get('20',{}).values():
                    if isinstance(values,list):candidates.extend(x for x in values if isinstance(x,dict) and str(x.get('filename','')).endswith('.mp4'))
                candidates=list({(d.get('filename'),d.get('subfolder'),d.get('type')):d for d in candidates}.values())
                if len(candidates)!=1 or candidates[0].get('type')!='output' or candidates[0].get('subfolder')!='prism/remake/'+job['_id']:
                    ex['state']='failed';save(execution=ex);release=True;raise ConfigError('remake_output_invalid',502)
                ex.update(state='completed',descriptor=candidates[0]);save(execution=ex);release=True
            save(phase='downloading');raw=folder/'raw.mp4'
            if not job.get('raw_sha256'):
                content=adapter.download(ex['descriptor']);tmp=raw.with_suffix('.tmp');tmp.write_bytes(content);tmp.replace(raw);save(raw_sha256=file_hash(raw))
            elif not raw.exists() or file_hash(raw)!=job['raw_sha256']:raise ConfigError('remake_raw_checksum_mismatch',409)
            if job.get('completed_result'):result=job['completed_result']
            else:save(phase='postprocessing');result=self.encode(job,folder,save)
        except ConfigError as exc:
            error=exc.code
            if exc.details:save(error_context={'phase':job.get('phase'),'message':str(exc.details)[:1800]})
            if error=='job_ownership_lost':lost.set()
            elif error=='comfy_prompt_rejected':
                if ex:ex['state']='failed';save(execution=ex)
                release=True
            elif error=='remake_memory_wait':wait_resource('insufficient_vram',10);yielded=True
        except Exception as exc:
            if not lost.is_set():save(error_context={'phase':job.get('phase'),'message':str(exc)[:1500],'diagnostics':str(getattr(exc,'stderr',b'').decode(errors='replace') if isinstance(getattr(exc,'stderr',None),bytes) else '')[-1500:]})
            LOG.exception('Remake task failed: %s',job['_id'])
            error='execution_outcome_unknown' if (job.get('execution') or {}).get('state') in ('submitting','submitted') else 'remake_result_fetch_failed'
            release=(job.get('execution') or {}).get('state') not in ('submitting','submitted')
        finally:
            try:
                if release and not yielded and not lost.is_set():
                    from .gpu_cache import finish_cleanup
                    finish_cleanup(adapter,self.jobs,job,group)
                if not yielded and not lost.is_set():
                    if not self.jobs.finish(job,result=result,error_code=error,actual_model='viggle-remake-edit'):lost.set()
                if release and not lost.is_set():self.jobs.release(job,group)
            finally:
                done.set();thread.join()
                if adapter:adapter.close()
        return True
    def encode(self,job,folder,save):
        started=time.monotonic();s=job['source_spec'];raw=folder/'raw.mp4'
        if file_hash(folder/'input-manifest.json')!=job['input_manifest_sha256']:raise ConfigError('remake_prepared_checksum_mismatch',409)
        prepare(job,self.media,folder)
        check(raw,s['model_frames'],s['width'],s['height'],audio=None)
        _,source=self.media.get(job['request']['source_video_media_id']);generated=folder/'generated.mp4';comparison=folder/'comparison.mp4'
        audio=s['has_audio'] and job['request']['audio_mode']=='preserve_source'
        args=['-i',str(raw)]
        if audio:args+=['-i',str(source)]
        args+=['-filter_complex',f"[0:v]trim=end_frame={s['frame_count']},setpts=PTS-STARTPTS[v]",'-map','[v]']
        if audio:args+=['-map','1:a:0','-af','apad','-c:a','aac']
        args+=['-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-t',str(s['duration_seconds']),'-movflags','+faststart',str(generated)];ff(args)
        ff(['-i',str(folder/'normalized.mp4'),'-i',str(generated),'-filter_complex','[0:v][1:v]hstack=inputs=2[v]','-map','[v]','-map','1:a:0?','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-t',str(s['duration_seconds']),'-movflags','+faststart',str(comparison)])
        artifacts=[]
        for path,role,mult in [(generated,'generated_video',1),(comparison,'comparison_video',2)]:
            check(path,s['frame_count'],s['width']*mult,s['height'],audio)
            a=put_video(self.media,path.read_bytes(),job['_id'],role);a['role']=role;artifacts.append(a)
        duration=round(time.monotonic()-started,3);save(postprocessing_timing={'duration_seconds':duration})
        manifest=json.loads((folder/'input-manifest.json').read_text())
        report={'job_id':job['_id'],'technical_status':'passed','quality_status':'pending_review','request':job['request'],'effective_prompt':job['effective_prompt'],'prompt_adjustments':job.get('prompt_adjustments'),
            'source_spec':s,'frame_mapping':manifest['frame_mapping'],'tail_padding':manifest['tail_padding'],'model_audio':manifest['model_audio'],
            'parameters':job['effective_parameters'],'workflow':job['workflow_snapshot'],'actual_workflow':job['execution']['workflow'],'model_config':job['model_config'],'node_info':job.get('node_info'),
            'model_weight_hash':'not_verified; filenames frozen in workflow; existing deployment verification policy retained',
            'input_sha256':manifest['input_sha256'],'native_prompt_id':job['execution']['prompt_id'],'raw_sha256':job['raw_sha256'],'preprocessing_timing':job.get('preprocessing_timing'),
            'execution_timing':job.get('execution_timing'),'queue_timing':job.get('queue_timing'),'postprocessing_timing':{'duration_seconds':duration},'resource_usage':job.get('resource_usage'),'ram_peak':'not_collected','process_peak':'not_collected'}
        artifacts.append(put_report(self.media,report,job['_id']));result={'artifacts':artifacts,'review_required':True,'quality_status':'pending_review'};save(completed_result=result);return result

def check(path,count,width,height,audio):
    data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-of','json',str(path)],timeout=45));v=next(s for s in data['streams'] if s['codec_type']=='video')
    if (v['width'],v['height'],int(v['nb_read_frames']),v['avg_frame_rate'])!=(width,height,count,'24/1'):raise ConfigError('remake_output_spec_invalid',502)
    audios=[s for s in data['streams'] if s['codec_type']=='audio']
    if audio is not None and bool(audios)!=audio:raise ConfigError('remake_audio_spec_invalid',502)
    if audio and any(abs(float(a.get('duration',0))-count/24)>1/24 for a in audios):raise ConfigError('remake_audio_spec_invalid',502)
    ff(['-i',str(path),'-f','null','-'])
