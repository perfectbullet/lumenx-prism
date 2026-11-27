"""One recoverable TeleStyle execution step per claim; never replay POST /prompt."""
from datetime import timedelta
from fractions import Fraction
import threading
import logging
import time
import json
import subprocess
import httpx
from .style_transfer import KIND, StyleJobs, StyleParameters, resolve, snapshot, graph, put_report, output_spec
from .model_configs import ConfigError
from .jobs import utcnow
from .comfy_telestyle import ComfyTeleStyle
from .video_media import put_video
from .execution_timing import from_history, aggregate

class StyleWorker:
    def __init__(self,jobs,configs,media,worker_id,lease_seconds=60,adapter_factory=ComfyTeleStyle):
        self.jobs=StyleJobs(jobs.collection.database);self.configs=configs;self.media=media
        self.worker_id=worker_id;self.lease_seconds=lease_seconds;self.adapter_factory=adapter_factory
    def run_once(self):
        job=self.jobs.claim_production(self.worker_id,[KIND],self.lease_seconds)
        if not job:return False
        done=threading.Event();lost=threading.Event();adapter=None;group=None;release=False;yielded=False;result=None;error=None
        def save(**values):
            if lost.is_set():raise ConfigError('job_ownership_lost')
            self.jobs.update_owned(job,**values)
        def heartbeat():
            while not done.wait(self.lease_seconds/3):
                try:
                    if not self.jobs.heartbeat(job,self.lease_seconds):lost.set();return
                except Exception:lost.set();return
        thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
        try:
            config=resolve(self.configs,job['request']['profile_id'])
            if config['_id']!=job['model_config']['id'] or config['revision']!=job['model_config']['revision']:
                raise ConfigError('model_config_changed',409)
            if snapshot()!=job['workflow_snapshot']:raise ConfigError('workflow_changed',409)
            params=StyleParameters.model_validate({**config['parameters'],**{k:v for k,v in job['request'].get('overrides',{}).items() if v is not None}})
            group=params.resource_group
            ex=job.get('execution')
            release=not ex or ex.get('state') in ('prepared','completed','failed')
            circuit=self.jobs.collection.database.ai_style_transfer_controls.find_one({'_id':group,'open':True})
            if circuit and not (ex and ex.get('state') in ('submitting','submitted','completed')):
                self.jobs.defer(job,reason='style_circuit_open',retry_seconds=30);yielded=True;return True
            if not self.jobs.acquire(job,group):
                self.jobs.defer(job,retry_seconds=params.queue_retry_seconds);yielded=True;return True
            adapter=self.adapter_factory({**config,'parameters':params.model_dump()})
            try:
                sample=adapter.sample_resources()
                if isinstance(sample,dict) and isinstance(sample.get('gpu_used_bytes'),int):
                    prior=job.get('resource_usage',{})
                    save(resource_usage={'samples':prior.get('samples',0)+1,
                        'observed_gpu_used_peak_bytes':max(prior.get('observed_gpu_used_peak_bytes',0),sample['gpu_used_bytes']),
                        'latest':sample,'scope':'device total, including cached models and other processes; polling observation, not exact process peak'})
            except Exception:pass
            if not ex:
                adapter.preflight()
                if not adapter.idle():
                    self.jobs.defer(job,reason='comfy_busy',retry_seconds=params.queue_retry_seconds);yielded=True;return True
                save(phase='uploading',waiting_reason=None)
                uploaded=[adapter.upload(self.media,r) for r in job['reference_snapshot']]
                ex={'state':'prepared','submission_id':job['_id'],
                    'workflow':graph(job['request'],params,uploaded,job['_id'],job['source_spec'],job.get('output_spec'))}
                save(execution=ex)
            if ex['state']=='submitting':
                pid=adapter.locate(ex['submission_id'])
                if not pid:raise ConfigError('execution_outcome_unknown',503)
                ex.update(state='submitted',prompt_id=pid);save(execution=ex)
            if ex['state']=='prepared':
                if not adapter.idle():
                    self.jobs.defer(job,reason='comfy_busy',retry_seconds=params.queue_retry_seconds);yielded=True;return True
                admission=getattr(adapter,'cache_admission',None)
                if isinstance(admission,dict):save(cache_admission=admission)
                from .comfy_control import GPUControl
                if GPUControl(self.jobs.collection.database).paused():
                    self.jobs.defer(job,reason='gpu_paused',retry_seconds=5);yielded=True;return True
                ex.update(state='submitting',submitted_at=utcnow());save(execution=ex,phase='submitting');release=False
                pid=adapter.submit(ex['workflow'],ex['submission_id'])
                ex.update(state='submitted',prompt_id=pid);save(execution=ex,phase='inference',waiting_reason=None)
                logging.getLogger(__name__).info('TELESTYLE_SUBMITTED job=%s prompt=%s',job['_id'],pid)
            if ex['state']=='submitted':
                history=adapter.history(ex['prompt_id'])
                if not history or (not history.get('status',{}).get('completed') and history.get('status',{}).get('status_str')!='error'):
                    stamp=ex['submitted_at']
                    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=utcnow().tzinfo)
                    if (utcnow()-stamp).total_seconds()>params.timeout_seconds:raise ConfigError('comfy_execution_timeout',504)
                    save(phase='inference',lease_until=utcnow()+timedelta(seconds=params.poll_seconds));yielded=True;return True
                timing=from_history(history)
                if timing:save(execution_timing=aggregate([{'prompt_id':ex['prompt_id'],**timing}],1))
                if history['status'].get('status_str')!='success':
                    native_error=next((event[1] for event in history['status'].get('messages',[]) if len(event)==2 and event[0]=='execution_error'),{})
                    save(error_context={'phase':'inference','prompt_id':ex['prompt_id'],
                        'node_id':native_error.get('node_id'),'node_type':native_error.get('node_type'),
                        'exception_type':native_error.get('exception_type'),
                        'message':str(native_error.get('exception_message',''))[:2000]})
                    release=True;ex['state']='failed';save(execution=ex)
                    oom='out of memory' in json.dumps(history).lower() or 'outofmemory' in json.dumps(history).lower()
                    if oom:
                        self.jobs.collection.database.ai_style_transfer_controls.update_one({'_id':group},{'$set':{
                            'open':True,'reason':'gpu_oom','job_id':job['_id'],'opened_at':utcnow()}},upsert=True)
                    raise ConfigError('style_gpu_oom' if oom else 'comfy_execution_failed',502)
                outputs=history.get('outputs',{}).get('5',{}).get('videos',[])
                if len(outputs)!=2 or {d.get('role') for d in outputs}!={'generated_video','comparison_video'}:
                    release=True;ex['state']='failed';save(execution=ex);raise ConfigError('comfy_output_invalid',502)
                ex.update(state='completed',descriptors=outputs);save(execution=ex);release=True
            if job.get('completed_result'):result=job['completed_result']
            else:
                save(phase='downloading');artifacts=[];spec=job['source_spec']
                target=job.get('output_spec') or output_spec(job['request'],spec)
                for descriptor in ex['descriptors']:
                    content=adapter.download(descriptor)
                    a=put_video(self.media,content,job['_id'],descriptor['role']);path=self.media.get(a['id'])[1]
                    data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-of','json',str(path)],timeout=30))
                    v=next(s for s in data['streams'] if s['codec_type']=='video')
                    width=target['width']*(1 if descriptor['role']=='generated_video' else 2)
                    if (v['width'],v['height'],int(v['nb_read_frames']),Fraction(v['avg_frame_rate']))!=(width,target['height'],spec['frame_count'],Fraction(spec['fps'])):
                        raise ConfigError('style_output_spec_invalid',502)
                    if a.get('has_audio')!=(spec['has_audio'] and job['request']['audio_mode']=='preserve_source'):
                        raise ConfigError('style_audio_spec_invalid',502)
                    for audio in [s for s in data['streams'] if s['codec_type']=='audio']:
                        if abs(float(audio.get('duration',0))-spec['duration_seconds'])>float(1/Fraction(spec['fps'])):
                            raise ConfigError('style_audio_spec_invalid',502)
                    a['role']=descriptor['role'];artifacts.append(a)
                report={'job_id':job['_id'],'technical_status':'passed','quality_status':'pending_review',
                    'source_spec':spec,'output_spec':target,'effective_parameters':job['effective_parameters'],'request':job['request'],
                    'workflow':job['workflow_snapshot'],'model_config':job['model_config'],
                    'input_sha256':[r['sha256'] for r in job['reference_snapshot']],
                    'execution_timing':job.get('execution_timing'),'prompt_id':ex['prompt_id'],
                    'model_manifest':'Danzelus/TeleStyle_comfy@058099f7c3c9bf9245662ee56414641438fd96e8',
                    'node_revision':'a82f750065d3932578ec4e81acaca0abe1b830bd',
                    'resource_usage':job.get('resource_usage',{'samples':0}),'system_memory_peak':'not_collected','preprocessing':f"aspect-preserving resize with padding to{target['width']}x{target['height']}; source CFR preserved; output trimmed to input frame count"}
                artifacts.append(put_report(self.media,report,job['_id']))
                result={'artifacts':artifacts,'review_required':True,'quality_status':'pending_review','report':report}
                save(completed_result=result)
        except ConfigError as exc:
            error=exc.code
            if error=='job_ownership_lost':lost.set()
            elif error=='comfy_prompt_rejected':release=True
            elif error=='style_memory_wait':
                self.jobs.defer(job,reason='insufficient_vram',retry_seconds=30,memory=getattr(adapter,'memory_status',None));yielded=True
        except (httpx.HTTPError,OSError,subprocess.SubprocessError,ValueError,KeyError) as exc:
            state=(job.get('execution') or {}).get('state')
            disconnected=isinstance(exc,httpx.TransportError) or (
                isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code in (502,503,504))
            # The durable 'submitting' state is saved BEFORE POST /prompt.
            # Only earlier states can retry without risking duplicate inference.
            if state in (None,'prepared') and disconnected:
                retries=job.get('pre_submit_connection_retries',0)
                if retries<3:
                    save(pre_submit_connection_retries=retries+1)
                    self.jobs.defer(job,reason='style_service_unavailable',retry_seconds=60)
                    yielded=True
                    logging.getLogger(__name__).warning(
                        'TELESTYLE_CONNECTION_RETRY job=%s retry=%s/3 delay=60s state=%s exception=%s',
                        job['_id'],retries+1,state or 'not_prepared',type(exc).__name__)
                else:
                    error='style_service_unavailable'
                    logging.getLogger(__name__).warning(
                        'TELESTYLE_CONNECTION_RETRIES_EXHAUSTED job=%s retries=3 exception=%s',
                        job['_id'],type(exc).__name__)
            else:
                error='style_result_fetch_failed' if state=='completed' else 'execution_outcome_unknown'
        except Exception:
            logging.getLogger(__name__).exception('TeleStyle task failed: %s',job['_id'])
            error='style_execution_error'
        finally:
            try:
                if group and release and not yielded and not lost.is_set():
                    from .gpu_cache import finish_cleanup
                    finish_cleanup(adapter,self.jobs,job,group)
                if not yielded and not lost.is_set():
                    for i in range(3):
                        try:
                            self.jobs.finish(job,result=result,error_code=error,actual_model='telestyle-video')
                            logging.getLogger(__name__).info('TELESTYLE_FINISHED job=%s error=%s',job['_id'],error)
                            break
                        except Exception:
                            if i==2:raise
                            done.wait(1)
                if group and release and not lost.is_set():self.jobs.release(job,group)
            finally:
                done.set();thread.join()
                if adapter:adapter.close()
        return True
