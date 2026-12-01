"""Durable image work, serial candidates and recoverable ComfyUI submissions."""
from datetime import timedelta
import hashlib
import json
import threading
import time
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from .jobs import Jobs, utcnow
from .style_rules import adapt_visual_style
from .model_configs import ConfigError, ModelConfigs
from .image_schemas import ImageParameters
from .image_prompts import compile_image_prompt, PROMPT_VERSION, SKILL_REVISION
from .comfy_images import ComfyImages, build_workflow, workflow_snapshot
from .image_dimensions import fit_qwen, match_image_canvas
from .wan_images import WAN_PROVIDER, WAN_WORKFLOW, WanImages, validate_request as validate_wan_request


class ImageJobs(Jobs):
    def existing(self,key,request):
        row=self.collection.find_one({'idempotency_key':key})
        if row and (row.get('type')!='image_generation' or row['request_hash']!=self.fingerprint(request)):
            raise ConfigError('idempotency_conflict',409)
        return self.public(row) if row else None

    @staticmethod
    def fingerprint(request):
        body=request.model_dump(mode='json')
        # Preserve fingerprints for existing callers before prompt_mode was added.
        if body.get('prompt_mode') == 'asset':
            body.pop('prompt_mode',None)
        if not body['match_reference_size']:
            body.pop('match_reference_size')
        value={'type':'image_generation','request':body}
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def submit_image(self, request, key, config, media):
        self.ensure_indexes()
        existing=self.existing(key,request)
        if existing:return existing
        refs=media.snapshot(request.reference_media_ids)
        if config['provider'] == WAN_PROVIDER:
            snapshot = {**WAN_WORKFLOW, 'provider_size': validate_wan_request(request, refs)}
        else:
            try:
                request.check_qwen_size()
            except ValueError as exc:
                raise ConfigError('qwen_size_invalid', 422) from exc
            snapshot = workflow_snapshot()
        prompt,negative=compile_image_prompt(request)
        row=dict(_id=str(uuid4()), schema_version=1,type='image_generation',status='queued',phase='queued',
                 created_at=utcnow(),started_at=None,finished_at=None,duration_ms=None,
                 request=request.model_dump(mode='json'),request_hash=self.fingerprint(request),idempotency_key=key,
                 effective_prompt=prompt,negative_prompt=negative,prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                 prompt_version='raw-prompt-v1' if request.prompt_mode=='raw' else PROMPT_VERSION,
                 skill_revision=None if request.prompt_mode=='raw' else SKILL_REVISION,reference_snapshot=refs,
                 style_snapshot={'mode':'raw','effective_style':''} if request.prompt_mode=='raw' else adapt_visual_style(request.style, request.asset_type),
                 workflow_snapshot=snapshot,model_config=ModelConfigs.snapshot(config),
                 provider=config['provider'],requested_model=config['model'],result=None,error_code=None,
                 executions=[],attempt=0,worker_id=None,lease_until=None)
        try:self.collection.insert_one(row)
        except DuplicateKeyError:return self.existing(key,request)
        return self.public(row)

    def claim_image(self,worker_id,lease_seconds):
        from .comfy_control import GPUControl
        now=utcnow()
        from .gpu_scheduling import eligible_heads
        routes = [{'provider': WAN_PROVIDER}]
        if not GPUControl(self.collection.database).paused():
            routes.append({'_id': {'$in': eligible_heads(self.collection.database, now)}})
        row=self.collection.find_one_and_update({'type':'image_generation','scheduling_paused':{'$ne':True},
                '$and':[{'$or':routes},{'$or':[
            {'status':'queued','$or':[{'not_before':{'$exists':False}},{'not_before':{'$lte':now}}]},
            {'status':'running','lease_until':{'$lte':now}}]}]},
            {'$set':{'status':'running','worker_id':worker_id,'claim_token':str(uuid4()),
                     'lease_until':now+timedelta(seconds=lease_seconds)},'$inc':{'attempt':1}},
            sort=[('created_at',1)],return_document=ReturnDocument.AFTER)
        if row and not row.get('started_at'):
            self.update_owned(row,started_at=now)
        return row

    def update_owned(self,job,**values):
        if self.collection.update_one(self.ownership(job),{'$set':values}).matched_count!=1:
            raise ConfigError('job_ownership_lost')
        job.update(values)

    def acquire(self,job,group):
        from .comfy_control import GPUControl
        if GPUControl(self.collection.database).paused():return False
        resources=self.collection.database['ai_resources']
        try:
            resources.update_one({'_id':group,'job_id':job['_id']},
                {'$setOnInsert':{'job_id':job['_id'],'created_at':utcnow()}},upsert=True)
            return True
        except DuplicateKeyError:return False

    def release(self,job,group):
        self.collection.database['ai_resources'].delete_one({'_id':group,'job_id':job['_id']})

    def defer(self,job,reason='resource_busy',retry_seconds=5,memory=None):
        now=utcnow();next_check=now+timedelta(seconds=retry_seconds)
        values={'status':'queued','phase':'waiting_for_memory' if reason=='insufficient_vram' else 'waiting_for_resource',
            'waiting_reason':reason,'lease_until':None,'not_before':next_check}
        if memory:values['memory_wait']={**memory,'checked_at':now,'next_check_at':next_check,'check_interval_seconds':retry_seconds}
        self.update_owned(job,**values)


class ImageWorker:
    def __init__(self,jobs,configs,media,worker_id,lease_seconds=60,adapter_factory=ComfyImages,wan_factory=WanImages):
        self.jobs=ImageJobs(jobs.collection.database)
        self.configs,self.media,self.worker_id=configs,media,worker_id
        self.lease_seconds,self.adapter_factory=lease_seconds,adapter_factory
        self.wan_factory = wan_factory

    def run_once(self):
        job=self.jobs.claim_image(self.worker_id,self.lease_seconds)
        if not job:return False
        done,lost=threading.Event(),threading.Event()
        def heartbeat():
            while not done.wait(self.lease_seconds/3):
                try:
                    if self.jobs.heartbeat(job,self.lease_seconds):continue
                except Exception:pass
                lost.set();return
        thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
        adapter=None; group=None; release=False; result=None; error=None; deferred=False
        def save(**values):
            if lost.is_set():raise ConfigError('job_ownership_lost')
            self.jobs.update_owned(job,**values)
        try:
            config=self.configs.runtime_config(self.configs.get(job['model_config']['id']))
            self.configs.validate_image_model(config)
            if config['revision']!=job['model_config']['revision']:raise ConfigError('model_config_changed')
            if config['provider'] == WAN_PROVIDER:
                if job['workflow_snapshot'].get('id') != WAN_WORKFLOW['id']:
                    raise ConfigError('workflow_changed')
                adapter = self.wan_factory(config)
                result = self.run_wan(job, adapter, save, done, lost)
                return True
            if job['workflow_snapshot']!=workflow_snapshot():raise ConfigError('workflow_changed')
            params=ImageParameters.model_validate(config['parameters']);group=params.resource_group
            if not self.jobs.acquire(job,group):
                self.jobs.defer(job,retry_seconds=params.queue_retry_seconds);deferred=True;return True
            release=not any(e.get('state') in ('submitting','submitted') for e in job['executions'])
            adapter=self.adapter_factory(config)
            if not job['executions']:
                adapter.preflight(bool(job['reference_snapshot']))
                if not adapter.idle():
                    self.jobs.defer(job,retry_seconds=params.queue_retry_seconds);deferred=True;return True
            qwen_request = job['request']
            target = self.reference_canvas(job)
            if target:
                width, height = fit_qwen(*target)
                qwen_request = {**qwen_request, 'width': width, 'height': height}
            artifacts=[]
            for index in range(job['request']['batch_size']):
                if index < len(job['executions']):
                    execution=job['executions'][index]
                else:
                    # Persist exact reference upload order and workflow before any inference submission.
                    save(phase='uploading')
                    uploaded=[adapter.upload(self.media,ref) for ref in job['reference_snapshot']]
                    graph=build_workflow(qwen_request,job['effective_prompt'],job['negative_prompt'],params,uploaded,job['_id'],index)
                    execution={'index':index,'state':'prepared','submission_id':f"{job['_id']}:{index}",'workflow':graph}
                    save(executions=job['executions']+[execution])
                if execution['state']=='completed':
                    artifacts.extend(execution['artifacts']);continue
                if execution['state']=='submitting':
                    pid=adapter.locate(execution['submission_id'])
                    if not pid:raise ConfigError('execution_outcome_unknown')
                    execution.update(state='submitted',prompt_id=pid);save(executions=job['executions'])
                if execution['state']=='prepared':
                    execution['state']='submitting';save(executions=job['executions'],phase='submitting')
                    release=False
                    # Never auto retry POST /prompt after a timeout or response persistence failure.
                    pid=adapter.submit(execution['workflow'],execution['submission_id'])
                    execution.update(state='submitted',prompt_id=pid);save(executions=job['executions'],phase='inference')
                deadline=time.monotonic()+params.timeout_seconds
                while time.monotonic()<deadline:
                    if lost.is_set():raise ConfigError('job_ownership_lost')
                    row=adapter.history(execution['prompt_id'])
                    from .execution_timing import from_history,aggregate
                    timing=from_history(row)
                    if timing:
                        execution['timing']=timing
                        parts=[{'prompt_id':e['prompt_id'],**e['timing']} for e in job['executions'] if e.get('timing')]
                        save(executions=job['executions'],execution_timing=aggregate(parts,job['request']['batch_size']))
                    if row and row.get('status',{}).get('status_str')=='error':
                        release=True;raise ConfigError('comfy_execution_failed',502)
                    if row and row.get('status',{}).get('completed'):
                        if row['status'].get('status_str')!='success':
                            release=True;raise ConfigError('comfy_execution_failed',502)
                        break
                    done.wait(params.poll_seconds)
                else:raise ConfigError('comfy_execution_timeout')
                release=True
                save(phase='downloading')
                descriptors=row.get('outputs',{}).get('43',{}).get('images',[])
                if len(descriptors)!=1:raise ConfigError('comfy_output_invalid',502)
                outputs=[]
                for n,descriptor in enumerate(descriptors):
                    for attempt in range(3):
                        try:
                            content=adapter.download(descriptor)
                            if target:
                                content = match_image_canvas(content, *target)
                            artifact=self.media.put(content,job_id=job['_id'],artifact_key=f'{index}:{n}')
                            break
                        except Exception:
                            if attempt==2:raise
                            done.wait(1)
                    artifact.update(candidate_index=index,generation_type=job['request']['generation_type'],
                                    download_url='/v1/media/'+artifact['id']+'/download')
                    outputs.append(artifact)
                execution.update(state='completed',artifacts=outputs)
                save(executions=job['executions']);artifacts.extend(outputs)
            result = self.image_result(job, artifacts)
        except ConfigError as exc:
            error=exc.code
            if error=='job_ownership_lost':lost.set()
        except Exception:
            error='image_execution_error'
        finally:
            try:
                if not lost.is_set() and not deferred:
                    # Retry result persistence, never inference. Expired image claims resume provider IDs.
                    for attempt in range(3):
                        try:
                            if self.jobs.finish(job,result=result,error_code=error,actual_model=job['requested_model']):
                                break
                        except Exception:
                            if attempt<2:done.wait(1)
                if group and release and not lost.is_set():self.jobs.release(job,group)
                self.jobs.mirror_attempts()
            finally:
                done.set();thread.join()
                if adapter:adapter.close()
        return True


    @staticmethod
    def reference_canvas(job):
        if job['request'].get('match_reference_size'):
            first = job['reference_snapshot'][0]
            return first['width'], first['height']
        return None

    @staticmethod
    def image_result(job, artifacts):
        return {'artifacts': artifacts, 'review_required': True, 'prompt_version': job['prompt_version'],
                'character_card': job['request'].get('character_card')}

    def run_wan(self, job, adapter, save, done, lost):
        target = self.reference_canvas(job)
        artifacts = []
        for index in range(job['request']['batch_size']):
            if index < len(job['executions']):
                execution = job['executions'][index]
                if execution['state'] == 'completed':
                    artifacts.extend(execution['artifacts'])
                    continue
                if execution['state'] != 'submitted':
                    raise ConfigError('execution_outcome_unknown', 502)
            else:
                payload = adapter.prepare(job, self.media, index)
                execution = {'index': index, 'state': 'submitting'}
                save(executions=job['executions'] + [execution], phase='submitting')
                task_id = adapter.submit(payload)
                execution.update(state='submitted', task_id=task_id)
                save(executions=job['executions'], phase='inference')

            deadline = time.monotonic() + adapter.params.timeout_seconds
            while time.monotonic() < deadline:
                if lost.is_set():
                    raise ConfigError('job_ownership_lost')
                url = adapter.result_url(execution['task_id'])
                if url:
                    break
                done.wait(adapter.params.poll_seconds)
            else:
                raise ConfigError('wan_execution_timeout', 502)

            save(phase='downloading')
            for attempt in range(3):
                try:
                    content = adapter.download(url)
                    break
                except ConfigError as exc:
                    if exc.code != 'wan_download_failed' or attempt == 2:
                        raise
                    done.wait(1)
            if target:
                content = match_image_canvas(content, *target)
            artifact = self.media.put(content, job_id=job['_id'], artifact_key=f'{index}:0')
            artifact.update(candidate_index=index, generation_type='image',
                            download_url='/v1/media/' + artifact['id'] + '/download')
            execution.update(state='completed', artifacts=[artifact])
            save(executions=job['executions'])
            artifacts.append(artifact)
        return self.image_result(job, artifacts)
