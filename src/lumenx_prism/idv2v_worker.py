"""Durable SAM receipts and checkpointed ID-V2V windows, under the GPU FIFO."""
from datetime import timedelta
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from PIL import Image
from .idv2v import IDV2VJobs, KINDS, PREPARATION, GENERATION, Parameters, SCRIPT, AUTO_SCRIPT, SAM3_SCRIPT, SAM3_RAW_SCRIPT_HASHES, SAM3_SINGLE_COUNT_SCRIPT_HASH, workflow_matches, resolve, file_hash, geometry
from .idv2v_prepare import atomic, start_ticks
from .comfy_idv2v import ComfyIDV2V, graph
from .model_configs import ConfigError
from .jobs import utcnow
from .style_transfer import put_report
from .video_media import put_video
from .execution_timing import from_history, aggregate

LOG=logging.getLogger(__name__)

def checked_manifest(folder,row):
    receipt=json.loads((folder/'receipt.json').read_text());path=folder/'manifest.json'
    if receipt.get('state')!='completed' or file_hash(path)!=receipt['manifest_sha256']:raise ConfigError('idv2v_control_manifest_invalid',409)
    manifest=json.loads(path.read_text())
    if manifest['fingerprint']!=row['preparation_fingerprint']:raise ConfigError('idv2v_control_manifest_invalid',409)
    for name,digest in manifest['files'].items():
        p=(folder/name).resolve()
        if not p.is_relative_to(folder.resolve()) or file_hash(p)!=digest:raise ConfigError('idv2v_control_checksum_mismatch',409)
    return manifest

def ffmpeg(args):subprocess.run(['ffmpeg','-nostdin','-v','error','-y',*args],stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=300)

class IDV2VWorker:
    def __init__(self,jobs,configs,media,worker_id,lease_seconds=60,adapter_factory=ComfyIDV2V):
        self.jobs=IDV2VJobs(jobs.collection.database);self.configs=configs;self.media=media;self.worker_id=worker_id
        self.lease_seconds=lease_seconds;self.adapter_factory=adapter_factory
    def folder(self,id):
        p=self.media.root/'idv2v'/str(id);p.mkdir(parents=True,exist_ok=True);return p
    def run_once(self):
        job=self.jobs.claim_production(self.worker_id,KINDS,self.lease_seconds)
        if not job:return False
        done=threading.Event();lost=threading.Event();adapter=None;group=job['effective_parameters']['resource_group'];release=False;yielded=False;result=None;error=None
        def save(**values):
            if lost.is_set():raise ConfigError('job_ownership_lost')
            self.jobs.update_owned(job,**values)
        def heartbeat():
            while not done.wait(self.lease_seconds/3):
                try:
                    if self.jobs.heartbeat(job,self.lease_seconds):continue
                except Exception:pass
                lost.set();return
        thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
        try:
            # Retain the group when an external operation is unresolved, even on config errors.
            unresolved=bool(job.get('process_intent')) if job['type']==PREPARATION else any(w['state'] in ('submitting','submitted') for w in job['windows'])
            release=not unresolved
            config=resolve(self.configs,job['request']['model_config_id'])
            if config['revision']!=job['model_config']['revision'] or config.get('_comfyui_runtime',{}).get('revision')!=job['model_config'].get('comfyui_runtime',{}).get('revision'):raise ConfigError('model_config_changed',409)
            if not workflow_matches(job['workflow_snapshot']):raise ConfigError('idv2v_workflow_changed',409)
            params=Parameters.model_validate(config['parameters'])
            if not self.jobs.acquire(job,group):
                self.jobs.defer(job,reason='gpu_busy_or_paused',retry_seconds=params.queue_retry_seconds);yielded=True;return True
            save(waiting_reason=None,memory_wait=None,memory_admission={'phase':'control' if job['type']==PREPARATION else 'generation','min_free_vram_mb':params.sam_min_free_vram_mb if job['type']==PREPARATION else params.generation_min_free_vram_mb})
            adapter=self.adapter_factory({**config,'parameters':{**config['parameters'],'min_free_vram_mb':params.sam_min_free_vram_mb if job['type']==PREPARATION else params.generation_min_free_vram_mb}})
            try:
                sample=adapter.sample_resources();prior=job.get('resource_usage') or {}
                if isinstance(sample.get('gpu_used_bytes'),int):save(resource_usage={'samples':prior.get('samples',0)+1,'observed_gpu_used_peak_bytes':max(prior.get('observed_gpu_used_peak_bytes',0),sample['gpu_used_bytes']),'latest':sample,'scope':'整卡轮询观察值；包含缓存及其他进程；非本进程精确峰值','process_peak':'not_collected','ram_peak':'not_collected'})
            except Exception:pass
            folder=self.folder(job['_id'])
            if job['type']==PREPARATION:
                result,yielded,release=self.prepare(job,folder,adapter,params,save)
            else:result,yielded,release=self.generate(job,folder,adapter,params,save)
        except ConfigError as exc:
            error=exc.code
            if error=='job_ownership_lost':lost.set()
            elif error in ('style_memory_wait','idv2v_memory_wait'):
                self.jobs.defer(job,reason='insufficient_vram',retry_seconds=10,memory=getattr(adapter,'memory_status',None));yielded=True
            elif error=='comfy_prompt_rejected':
                for w in job.get('windows',[]):
                    if w['state']=='submitting':w['state']='failed'
                save(windows=job.get('windows',[]));release=True
        except Exception:
            LOG.exception('ID-V2V operation failed job=%s',job['_id'])
            states=[w['state'] for w in job.get('windows',[])]
            error='execution_outcome_unknown' if any(s in ('submitted','submitting') for s in states) else ('idv2v_preparation_pending_receipt' if job['type']==PREPARATION and job.get('process_intent') else 'idv2v_result_fetch_failed')
            release=not (job['type']==PREPARATION and job.get('process_intent')) and not any(s in ('submitted','submitting') for s in states)
        finally:
            try:
                if release and not yielded and not lost.is_set():
                    from .gpu_cache import finish_cleanup
                    finish_cleanup(adapter,self.jobs,job,group)
                if not yielded and not lost.is_set():
                    finished=self.jobs.finish(job,result=result,error_code=error,actual_model='id-v2v')
                    if not finished:lost.set()
                if release and not lost.is_set():self.jobs.release(job,group)
            finally:
                done.set();thread.join()
                if adapter:adapter.close()
        return True
    def wait(self,job,params,save,phase):
        save(phase=phase,lease_until=utcnow()+timedelta(seconds=params.poll_seconds))
    def prepare(self,job,folder,adapter,params,save):
        intent=job.get('process_intent');receipt_path=folder/'receipt.json'
        if not intent:
            # A successful matching control is reusable across style plans and models' seed changes.
            reusable = [] if job['request'].get('sam3_prompt') is not None else self.jobs.collection.find({
                'type':PREPARATION,'status':'succeeded','control_quality_status':{'$ne':'rejected'},
                'preparation_fingerprint':job['preparation_fingerprint'],
            }).sort('created_at',-1)
            for other in reusable:
                if other['model_config']['revision']!=job['model_config']['revision']:continue
                try:manifest=checked_manifest(self.folder(other['_id']),other)
                except (ConfigError,OSError,ValueError):continue
                save(control_origin_id=other.get('control_origin_id',other['_id']),source_spec=other['source_spec'],control_diagnostics=other['control_diagnostics'],
                     control_quality_status=other.get('control_quality_status','pending_review'),control_review_notes=other.get('control_review_notes',''),
                     control_reviewed_at=other.get('control_reviewed_at'),control_review_origin_id=other.get('control_review_origin_id'))
                return {'artifacts':other['result']['artifacts'],'reused_from':other['_id']},False,True
            if not adapter.idle():self.jobs.defer(job,reason='comfy_busy',retry_seconds=5);return None,True,True
            source,path=self.media.get(job['request']['source_video_media_id'])
            if file_hash(path)!=job['reference_snapshot'][0]['sha256']:raise ConfigError('media_hash_mismatch',409)
            from .idv2v import PRESETS
            width,height=PRESETS[job['request']['preset']]
            g=geometry(source['width'],source['height'],width,height)
            payload={**job['request'],'source_path':str(path.resolve()),'source_sha256':source['sha256'],'fingerprint':job['preparation_fingerprint'],'geometry':g,
                     'sam_checkpoint':params.sam_checkpoint,'sam_checkpoint_sha256':params.sam_checkpoint_sha256,'sam_config':params.sam_config}
            if job['request'].get('control_mode')=='sam3_person':
                from .comfy_api_configs import ComfyApiConfigs
                services=ComfyApiConfigs(self.jobs.collection.database)
                service=services.get(str(params.sam3_api_config_id),require_enabled=True)
                if job.get('sam3_service_snapshot')!={'id':service['_id'],'revision':service['revision']}:raise ConfigError('sam3_service_changed',409)
                connection=services.connection(service)
                payload.update(sam3_base_url=connection['base_url'],sam3_api_key=connection.get('api_key',''),sam3_checkpoint=params.sam3_checkpoint,timeout_seconds=params.timeout_seconds,
                               sam3_mask_cleanup=job['workflow_snapshot']['sam3_script'] not in SAM3_RAW_SCRIPT_HASHES,
                               sam3_legacy_export=job['workflow_snapshot']['sam3_script']==SAM3_SINGLE_COUNT_SCRIPT_HASH)
            atomic(folder/'input.json',payload)
            (folder/'input.json').chmod(0o600)
            # Intent committed BEFORE spawn. A crash in this gap requires explicit reconciliation.
            intent={'created_at':time.time(),'state':'launching'};save(process_intent=intent,phase='control_preparation')
            try:
                with open(folder/'process.log','ab') as log:
                    script=SAM3_SCRIPT if job['request'].get('control_mode')=='sam3_person' else AUTO_SCRIPT if job['request'].get('control_mode')=='sam2_auto' else SCRIPT
                    proc=subprocess.Popen([params.sam_python,str(script.resolve()),'--folder',str(folder.resolve())],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
            except OSError:
                save(process_intent=None);self.jobs.release(job,params.resource_group)
                raise ConfigError('idv2v_sam_start_failed',503) from None
            intent.update(pid=proc.pid,start_ticks=start_ticks(proc.pid),state='launched');save(process_intent=intent)
            self.wait(job,params,save,'control_preparation');return None,True,False
        if not receipt_path.exists():
            if time.time()-intent['created_at']<45:self.wait(job,params,save,'control_starting');return None,True,False
            raise ConfigError('idv2v_preparation_pending_receipt',503)
        receipt=json.loads(receipt_path.read_text())
        if receipt['state']=='running':
            if start_ticks(receipt['pid'])!=receipt['start_ticks']:raise ConfigError('idv2v_preparation_pending_receipt',503)
            if time.time()-receipt['started_at']>params.timeout_seconds:raise ConfigError('idv2v_preparation_pending_receipt',504)
            self.wait(job,params,save,'control_preparation');return None,True,False
        if receipt['state']=='failed':
            save(process_intent=None,error_context={'message':receipt.get('error'),'phase':'control_preparation'})
            self.jobs.release(job,params.resource_group)
            raise ConfigError('idv2v_control_preparation_failed',422)
        manifest=checked_manifest(folder,job);spec={k:manifest[k] for k in ('frame_count','fps','duration_seconds','width','height','has_audio','source_fps','timeline','geometry')}
        artifacts=[]
        exports=[('normalized.mp4','normalized_source'),('control.mp4','control_preview')]
        if 'mask.mp4' in manifest['files']:
            exports.append(('mask.mp4','sam3_mask'))
        for name,role in exports:
            a=put_video(self.media,(folder/name).read_bytes(),job['_id'],role);a['role']=role;artifacts.append(a)
        first=self.media.put((folder/'source_frames/000000.png').read_bytes(),job_id=job['_id'],artifact_key='normalized_first_frame');first['role']='normalized_first_frame';artifacts.append(first)
        artifacts.append(put_report(self.media,manifest,job['_id']))
        save(source_spec=spec,control_diagnostics={'frame_count':manifest['frame_count'],'coverage_min':min(v['coverage'] for v in manifest['coverage']),'coverage_max':max(v['coverage'] for v in manifest['coverage']),'elapsed_seconds':receipt['finished_at']-receipt['started_at'],'control_mode':job['request'].get('control_mode','sam2_box'),'selection':manifest.get('selection')},control_origin_id=job['_id'],process_intent=None)
        return {'artifacts':artifacts},False,True
    def generate(self,job,folder,adapter,params,save):
        prep=self.jobs.raw(job['request']['preparation_id'],PREPARATION)
        origin=self.jobs.raw(prep.get('control_origin_id',prep['_id']),PREPARATION)
        control_folder=self.folder(origin['_id']);manifest=checked_manifest(control_folder,origin)
        if manifest['fingerprint']!=job['preparation_fingerprint']:raise ConfigError('idv2v_control_input_mismatch',409)
        ws=job['windows'];w=next((w for w in ws if w['state']!='downloaded'),None)
        if w:
            output=folder/f"window{w['index']:02d}";output.mkdir(exist_ok=True)
            if w['state']=='failed':raise ConfigError('comfy_execution_failed',502)
            if w['state']=='new':
                if prep.get('control_quality_status')=='rejected' or origin.get('control_quality_status')=='rejected':raise ConfigError('idv2v_control_rejected',409)
                adapter.preflight()
                if not adapter.idle():self.jobs.defer(job,reason='comfy_busy',retry_seconds=5);return None,True,True
                ref=folder/'reference.png'
                if not ref.exists():
                    image,ipath=self.media.get(job['request']['stylized_first_frame_media_id'])
                    if file_hash(ipath)!=job['reference_snapshot'][1]['sha256']:raise ConfigError('media_hash_mismatch',409)
                    g=manifest['geometry'];img=Image.open(ipath).convert('RGB').resize((g['resized_width'],g['resized_height']),Image.Resampling.LANCZOS)
                    canvas=Image.new('RGB',(g['width'],g['height']));canvas.paste(img,(g['left'],g['top']));canvas.save(ref)
                start=ref
                if w['index']:
                    previous=ws[w['index']-1];index=w['source_start']-previous['source_start']
                    if previous['state']!='downloaded' or not 0<=index<previous['valid_frames']:raise ConfigError('idv2v_anchor_invalid',409)
                    start=folder/f"window{previous['index']:02d}"/f'{index:06d}.png'
                    if file_hash(start)!=previous['output_hashes'][index]:raise ConfigError('idv2v_output_checksum_mismatch',409)
                sub=f"prism/idv2v/{job['_id']}/window{w['index']:02d}"
                reference=adapter.upload_png(ref,sub,'reference.png');anchor=adapter.upload_png(start,sub,'start.png')
                for i in range(w['model_frames']):
                    source_index=w['source_start']+min(i,w['valid_frames']-1)
                    adapter.upload_png(control_folder/'control'/f'{source_index:06d}.png',sub+'/control',f'{i:06d}.png')
                w.update(state='prepared',submission_id=f"{job['_id']}:window{w['index']}",workflow=graph(job,w,anchor,reference,sub+'/control'));save(windows=ws)
            if w['state']=='submitting':
                pid=adapter.locate(w['submission_id'])
                if not pid:raise ConfigError('execution_outcome_unknown',503)
                w.update(state='submitted',prompt_id=pid);save(windows=ws)
            if w['state']=='prepared':
                if not adapter.idle():self.jobs.defer(job,reason='comfy_busy',retry_seconds=5);return None,True,True
                admission=getattr(adapter,'cache_admission',None)
                if isinstance(admission,dict):save(cache_admission=admission)
                from .comfy_control import GPUControl
                if GPUControl(self.jobs.collection.database).paused():self.jobs.defer(job,reason='gpu_paused',retry_seconds=5);return None,True,True
                w.update(state='submitting',submitted_at=utcnow());save(windows=ws,phase=f"generating_window_{w['index']+1}")
                pid=adapter.submit(w['workflow'],w['submission_id']);w.update(state='submitted',prompt_id=pid);save(windows=ws)
            if w['state']=='submitted':
                history=adapter.history(w['prompt_id'])
                if not history or not history.get('status',{}).get('completed') and history.get('status',{}).get('status_str')!='error':
                    stamp=w['submitted_at'];stamp=stamp.replace(tzinfo=utcnow().tzinfo) if stamp.tzinfo is None else stamp
                    if (utcnow()-stamp).total_seconds()>params.timeout_seconds:raise ConfigError('comfy_execution_timeout',504)
                    self.wait(job,params,save,f"generating_window_{w['index']+1}");return None,True,False
                if history['status'].get('status_str')!='success':
                    w['state']='failed';save(windows=ws,error_context={'phase':'inference','prompt_id':w['prompt_id'],'messages':str(history.get('status',{}).get('messages',[]))[-3000:]})
                    self.jobs.release(job,params.resource_group);raise ConfigError('comfy_execution_failed',502)
                images=history.get('outputs',{}).get('15',{}).get('images',[])
                if len(images)!=w['model_frames']:
                    w['state']='failed';save(windows=ws);self.jobs.release(job,params.resource_group)
                    raise ConfigError('idv2v_output_count_invalid',502)
                expected_folder=f"prism/idv2v/{job['_id']}/window{w['index']:02d}"
                if any(d.get('type')!='output' or d.get('subfolder')!=expected_folder for d in images):
                    w['state']='failed';save(windows=ws);self.jobs.release(job,params.resource_group)
                    raise ConfigError('idv2v_output_location_invalid',502)
                w.update(state='completed',descriptors=images,timing=from_history(history));save(windows=ws)
            if w['state']=='completed':
                save(phase='downloading');hashes=[]
                for i,descriptor in enumerate(w['descriptors']):
                    path=output/f'{i:06d}.png'
                    if not path.exists():
                        content=adapter.download(descriptor);temporary=path.with_suffix('.tmp');temporary.write_bytes(content);temporary.replace(path)
                    with Image.open(path) as im:
                        if im.size!=(job['source_spec']['width'],job['source_spec']['height']):raise ConfigError('idv2v_output_size_invalid',502)
                    hashes.append(file_hash(path))
                w.update(state='downloaded',output_hashes=hashes);save(windows=ws)
                timings=[{'prompt_id':x['prompt_id'],**x['timing']} for x in ws if x.get('timing')]
                if timings:save(execution_timing=aggregate(timings,len(ws)))
                if any(x['state']!='downloaded' for x in ws):self.wait(job,params,save,'next_window');return None,True,True
        # Already downloaded windows are never submitted again, including after encoding failures.
        save(phase='encoding');result=self.encode(job,folder,control_folder,manifest,save)
        return result,False,True
    def encode(self,job,folder,control_folder,manifest,save):
        if job.get('completed_result'):return job['completed_result']
        postprocess_started=time.monotonic()
        sequence=folder/'sequence';sequence.mkdir(exist_ok=True);chosen={}
        for w in job['windows']:
            for i in range(w['valid_frames']):
                source=folder/f"window{w['index']:02d}"/f'{i:06d}.png'
                if file_hash(source)!=w['output_hashes'][i]:raise ConfigError('idv2v_output_checksum_mismatch',409)
                # Later overlapping windows override the overlap, matching the validated runner.
                chosen[w['source_start']+i]=source
        if sorted(chosen)!=list(range(manifest['frame_count'])):raise ConfigError('idv2v_output_coverage_invalid',502)
        for i,p in chosen.items():shutil.copyfile(p,sequence/f'{i:06d}.png')
        fps=manifest['fps'];duration=manifest['duration_seconds'];count=manifest['frame_count'];silent=folder/'silent.mp4';video=folder/'generated.mp4';comparison=folder/'comparison.mp4'
        ffmpeg(['-framerate',fps,'-i',str(sequence/'%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p',str(silent)])
        source,path=self.media.get(job['request']['source_video_media_id'])
        audio=manifest['has_audio'] and job['request']['audio_mode']=='preserve_source'
        args=['-i',str(silent)]
        if audio:args+=['-i',str(path),'-map','0:v:0','-map','1:a:0','-af','apad','-c:a','aac']
        args+=['-c:v','copy','-t',str(duration),'-movflags','+faststart',str(video)];ffmpeg(args)
        ffmpeg(['-i',str(control_folder/'normalized.mp4'),'-i',str(video),'-filter_complex','[0:v][1:v]hstack=inputs=2[v]','-map','[v]','-map','1:a:0?','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-t',str(duration),str(comparison)])
        artifacts=[]
        for path,role,mult in [(video,'generated_video',1),(comparison,'comparison_video',2)]:
            data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-of','json',str(path)],timeout=30));v=next(s for s in data['streams'] if s['codec_type']=='video')
            if (v['width'],v['height'],int(v['nb_read_frames']),v['avg_frame_rate'])!=(manifest['width']*mult,manifest['height'],count,fps):raise ConfigError('idv2v_output_spec_invalid',502)
            if any(s['codec_type']=='audio' for s in data['streams'])!=audio:raise ConfigError('idv2v_audio_spec_invalid',502)
            for a in (s for s in data['streams'] if s['codec_type']=='audio'):
                if abs(float(a.get('duration',0))-duration)>1/int(fps.split('/')[0]):raise ConfigError('idv2v_audio_spec_invalid',502)
            a=put_video(self.media,path.read_bytes(),job['_id'],role);a['role']=role;artifacts.append(a)
        report={'job_id':job['_id'],'technical_status':'passed','quality_status':'pending_review','request':job['request'],'source_spec':job['source_spec'],
                'parameters':job['effective_parameters'],'workflow':job['workflow_snapshot'],'model_config_id':job['model_config']['id'],
                'model_revision':job['model_config']['revision'],'input_sha256':[r['sha256'] for r in job['reference_snapshot']],
                'preparation_id':job['request']['preparation_id'],'control_fingerprint':job['preparation_fingerprint'],'memory_admission':job.get('memory_admission'),
                'windows':[{k:v for k,v in w.items() if k not in ('workflow','descriptors')} for w in job['windows']],
                'execution_timing':job.get('execution_timing'),'resource_usage':job.get('resource_usage'),'control_resource_usage':self.jobs.raw(job['request']['preparation_id']).get('resource_usage'),'control_preparation':self.jobs.raw(job['request']['preparation_id']).get('control_diagnostics'),'postprocess_wall_seconds':round(time.monotonic()-postprocess_started,3),
                'valid_source_frames':count,'computed_frames':sum(w['model_frames'] for w in job['windows']),'process_peak':'not_collected','ram_peak':'not_collected'}
        artifacts.append(put_report(self.media,report,job['_id']));result={'artifacts':artifacts,'review_required':True,'quality_status':'pending_review'}
        save(completed_result=result);return result
