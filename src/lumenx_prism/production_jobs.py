"""Additional job types sharing existing ownership, idempotency and GPU fences."""
from datetime import timedelta
import hashlib
import json
from uuid import uuid4
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from .image_jobs import ImageJobs
from .jobs import utcnow
from .model_configs import ConfigError,ModelConfigs
from .production_schemas import BoardInput,BoardContent
from .storyboards import Drafts,compile_video,planning_prompt,PROMPT_VERSION
from .comfy_videos import snapshot

class ProductionJobs(ImageJobs):
    @staticmethod
    def digest(kind,payload,*,legacy_h3_dimensions=False):
        data=payload.model_dump(mode='json')
        if data.get('engine')=='standalone':
            if data.get('output_fps') is None:data.pop('output_fps',None)
            if legacy_h3_dimensions and data['mode']=='fl2va' and data['width'] is None:
                data.update(width=1344,height=768)
        if data.get('work_context') is None:data.pop('work_context',None)
        if kind=='identity_detection' and data.get('source') is None:data.pop('source',None)
        if kind=='identity_calibration':
            for optional in ('clip','reference_media_id','reference_crop'):
                if data.get(optional) is None:data.pop(optional,None)
        if kind=='identity_calibration' and data.get('reference_frame_mode')=='auto':data.pop('reference_frame_mode',None)
        if kind=='video_assembly' and data.get('selection_mode')=='selected':data.pop('selection_mode',None)
        return hashlib.sha256(json.dumps({'type':kind,'input':data},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    def existing_for(self,kind,key,payload):
        row=self.collection.find_one({'idempotency_key':key})
        if row and (row['type']!=kind or not self.matches_digest(kind,payload,row['request_hash'],row['request'])):
            raise ConfigError('idempotency_conflict',409)
        return self.public(row) if row else None

    @classmethod
    def matches_digest(cls,kind,payload,digest,saved_request):
        return digest==cls.digest(kind,payload) or (
            saved_request.get('mode')=='fl2va' and 'output_fps' not in saved_request
            and getattr(payload,'output_fps',None) is None
            and digest==cls.digest(kind,payload,legacy_h3_dimensions=True)
        )
    def submit_new(self,kind,payload,key,configs,media):
        self.ensure_indexes();old=self.existing_for(kind,key,payload)
        if old:return old
        request=payload.model_dump(mode='json');config=None;refs=[];prompt='';workflow=None
        if kind=='identity_calibration':
            from .identity_calibration import prepare_calibration
            config, refs = prepare_calibration(self, payload, configs, media)
        elif kind=='identity_detection':
            from .identity_detection import identity_config, MAX_IDENTITY_SECONDS, IDENTITY_DURATION_TOLERANCE
            config = identity_config(configs, payload.model_config_id)
            from .identity_source import validate_identity_source
            if hasattr(payload, 'characters'):
                from types import SimpleNamespace
                from .identity_multirole import reference_metadata
                for index, character in enumerate(payload.characters):
                    validate_identity_source(self.collection.database,
                        SimpleNamespace(source=character.source, video_media_id=payload.video_media_id), media)
                    if not character.name:
                        request['characters'][index]['name'] = reference_metadata(
                            self.collection.database, character.source.original_reference_media_id
                            if character.source and character.source.original_reference_media_id else character.reference_media_id)
                refs = media.snapshot([payload.video_media_id, *[c.reference_media_id for c in payload.characters]])
                for character in payload.characters:
                    if character.source and character.source.original_reference_media_id:
                        original = media.snapshot([character.source.original_reference_media_id])[0]
                        if character.source.crop_box:
                            from .identity_calibration import ReferenceCrop, validate_reference_crop
                            validate_reference_crop(media, ReferenceCrop(
                                original_media_id=character.source.original_reference_media_id,
                                box=character.source.crop_box), refs[1 + payload.characters.index(character)])
                        if original['id'] not in [r['id'] for r in refs]:
                            refs.append(original)
            else:
                validate_identity_source(self.collection.database, payload, media)
                refs = media.snapshot([payload.video_media_id, payload.reference_media_id])
            if [ref['kind'] for ref in refs] != ['video'] + ['image'] * (len(refs)-1):
                raise ConfigError('identity_media_kind_mismatch', 422)
            if not 0 < refs[0].get('duration_seconds', 0) <= MAX_IDENTITY_SECONDS + IDENTITY_DURATION_TOLERANCE:
                raise ConfigError('identity_video_duration_invalid', 422)
            if hasattr(payload, 'characters'):
                for ref in refs:
                    media.read_verified(ref['id'], ref['sha256'])
        elif kind=='work_entities':
            from .work_assets import entities_prompt
            config=configs.resolve_entity_model();prompt=entities_prompt(payload)
        elif kind=='work_breakdown':
            from .works import breakdown_prompt
            config=configs.resolve_production_model('storyboard_generation');prompt=breakdown_prompt(payload)
        elif kind=='script_planning':
            from .script_plans import plan_prompt
            config=configs.resolve_production_model('storyboard_generation');prompt=plan_prompt(payload)
            if payload.work_context:
                from .works import Works
                context=Works(self.collection.database).validate_context(payload.work_context,payload.script)
                prompt+='\nConfirmed episode context (retain this episode only; do not split into new episodes): '+json.dumps({k:v for k,v in context.items() if k!='text'},ensure_ascii=False)
                from .work_assets import WorkAssets
                catalog=WorkAssets(self.collection.database).list(payload.work_context.work_id,payload.work_context.edition_id,[payload.work_context.episode_id])
                prompt+='\nConfirmed work asset names: '+json.dumps([{k:r[k] for k in ('name','kind','description','costume','variant_name')} for r in catalog],ensure_ascii=False)+'. Reuse exact canonical names for matching assets; flag ambiguous wardrobe versions.'
            if payload.source_entity_job_id:
                source=self.get(str(payload.source_entity_job_id))
                if source['type']!='entity_extraction' or source['status']!='succeeded': raise ConfigError('entity_source_not_ready',422)
                prompt+='\nSource entity catalog (reference data only): '+json.dumps(source.get('result'),ensure_ascii=False)
        elif kind=='image_polish':
            from .image_polish import polish_prompt
            config=configs.resolve_production_model('image_polish');prompt=polish_prompt(payload)
        elif kind=='storyboard_generation':
            config=configs.resolve_production_model('storyboard_generation')
            if payload.source_entity_job_id:
                source=self.get(str(payload.source_entity_job_id))
                if source['type']!='entity_extraction' or source['status']!='succeeded': raise ConfigError('entity_source_not_ready',422)
            refs=media.snapshot([a.media_id for a in payload.assets])
            if any(r['kind']!='image' for r in refs):raise ConfigError('image_reference_required',422)
            for r in refs:media.read_verified(r['id'],r['sha256'])
            prompt=planning_prompt(payload)
        elif kind=='video_generation' and request.get('prompt_mode')=='raw':
            config=configs.resolve_production_model(kind,payload.model_config_id)
            from .h3_standalone import references as standalone_references, resolve_size
            refs=media.snapshot(payload.reference_media_ids) if request.get('engine')!='standalone' else standalone_references(payload,media)
            if request.get('engine')!='standalone' and any(r['kind']!='image' for r in refs):raise ConfigError('image_reference_required',422)
            for r in refs:media.read_verified(r['id'],r['sha256'])
            if request.get('engine')=='standalone':request=resolve_size(request,refs)
            prompt=payload.prompt;workflow=snapshot(request)
        elif kind in ('video_generation','video_assembly'):
            draft=Drafts(self.collection.database).get(payload.draft_id)
            if draft['revision']!=payload.revision: raise ConfigError('storyboard_revision_conflict',409)
            if kind=='video_generation':
                config=configs.resolve_production_model(kind,payload.model_config_id)
                board=BoardInput.model_validate(draft['input']);shots=BoardContent.model_validate(draft['content']).shots
                shot=next((s for s in shots if s.id==payload.shot_id),None)
                if not shot: raise ConfigError('shot_not_found',404)
                ids={a.name:str(a.media_id) for a in board.assets};refmap={r['id']:r for r in draft['reference_snapshot']}
                refs=[refmap[ids[n]] for n in shot.asset_names]
                for r in refs:media.read_verified(r['id'],r['sha256'])
                request.update(board=board.model_dump(mode='json'),shot=shot.model_dump(mode='json'))
                prompt=compile_video(board,shot);workflow=snapshot()
            else:
                ids=list(payload.video_job_ids)
                if payload.selection_mode=='latest_succeeded':
                    ids=[]
                    for shot in draft['content']['shots']:
                        candidate=self.collection.find_one({'type':'video_generation','status':'succeeded',
                            'request.draft_id':str(payload.draft_id),'request.revision':payload.revision,
                            'request.shot_id':shot['id'],'result.artifacts.0':{'$exists':True}},
                            sort=[('finished_at',-1),('created_at',-1),('_id',-1)])
                        if not candidate:raise ConfigError('assembly_shots_incomplete',422)
                        ids.append(candidate['_id'])
                    request['video_job_ids']=ids
                if len(ids)!=len(draft['content']['shots']): raise ConfigError('assembly_shots_incomplete',422)
                for id,shot in zip(ids,draft['content']['shots']):
                    job=self.get(str(id));r=job['request']
                    if job['type']!='video_generation' or job['status']!='succeeded' or r['draft_id']!=str(payload.draft_id) or r['revision']!=payload.revision or r['shot_id']!=shot['id']:
                        raise ConfigError('assembly_candidate_mismatch',422)
                    if len(job['result'].get('artifacts',[]))!=1:raise ConfigError('assembly_candidate_mismatch',422)
                    refs.extend(job['result']['artifacts'])
        else: raise ConfigError('task_type_unsupported',422)
        row=dict(_id=str(uuid4()),schema_version=1,type=kind,status='queued',phase='queued',created_at=utcnow(),
            started_at=None,finished_at=None,duration_ms=None,request=request,idempotency_key=key,
            request_hash=self.digest(kind,payload),effective_prompt=prompt,prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
            prompt_version='h3-'+request['mode']+'-standalone-v1' if request.get('engine')=='standalone' else 'h3-ref2va-raw-v1' if kind=='video_generation' and request.get('prompt_mode')=='raw' else 'work-entities-v1' if kind=='work_entities' else 'work-breakdown-v1' if kind=='work_breakdown' else 'script-production-plan-v2' if kind=='script_planning' else 'asset-description-polish-v1' if kind=='image_polish' else PROMPT_VERSION,reference_snapshot=refs,workflow_snapshot=workflow,
            model_config=ModelConfigs.snapshot(config) if config else None,provider=config['provider'] if config else 'ffmpeg',
            requested_model=config['model'] if config else 'preview-assembly',result=None,error_code=None,
            attempt=0,worker_id=None,lease_until=None,execution=None)
        try:self.collection.insert_one(row)
        except DuplicateKeyError:return self.existing_for(kind,key,payload)
        return self.public(row)
    def claim_production(self,worker_id,kinds,lease_seconds):
        from .comfy_control import GPUControl,GPU_TYPES
        if GPUControl(self.collection.database).paused():kinds=[k for k in kinds if k not in GPU_TYPES]
        if not kinds:return None
        now=utcnow()
        self.collection.update_many({'type':{'$in':['storyboard_generation','image_polish','script_planning','work_breakdown','work_entities']},'status':'running','lease_until':{'$lte':now},'phase':'inference'},
            {'$set':{'status':'failed','phase':'interrupted','error_code':'execution_outcome_unknown','finished_at':now}})
        from .gpu_scheduling import eligible_heads
        scope={'$or':[{'type':{'$nin':GPU_TYPES}},{'_id':{'$in':eligible_heads(self.collection.database,now)}}]} if any(k in GPU_TYPES for k in kinds) else {}
        row=self.collection.find_one_and_update({'$and':[scope], 'type':{'$in':kinds},'scheduling_paused':{'$ne':True},'$or':[
            {'status':'queued','$or':[{'not_before':{'$exists':False}},{'not_before':{'$lte':now}}]},
            {'status':'running','lease_until':{'$lte':now}}]},
            {'$set':{'status':'running','worker_id':worker_id,'claim_token':str(uuid4()),'lease_until':now+timedelta(seconds=lease_seconds)},'$inc':{'attempt':1}},
            sort=[('created_at',1)],return_document=ReturnDocument.AFTER)
        if row and not row.get('started_at'):self.update_owned(row,started_at=now)
        return row

    def retry_video(self,id,key,configs,media,adapter_factory=None):
        from .video_retry import retry_video
        return retry_video(self,id,key,configs,media,**({'adapter_factory':adapter_factory} if adapter_factory else {}))

    def recover_video(self,id):
        row=self.collection.find_one({'_id':str(id),'type':'video_generation'})
        if not row:raise ConfigError('job_not_found',404)
        if row['status'] in ('queued','running'):return self.public(row)
        if row['status']!='failed' or (row.get('execution') or {}).get('state') not in ('submitting','submitted'):
            raise ConfigError('video_not_recoverable',409)
        self.collection.update_one({'_id':str(id),'status':'failed'},
            {'$set':{'status':'queued','phase':'recovering','error_code':None,'finished_at':None,'lease_until':None,'audit_synced':False}})
        return self.get(str(id))

    def recover_board(self,id):
        row=self.collection.find_one({'_id':str(id),'type':'storyboard_generation'})
        if not row:raise ConfigError('job_not_found',404)
        if row['status']!='failed' or not row.get('raw_model_output'):raise ConfigError('storyboard_not_recoverable',409)
        self.collection.update_one({'_id':str(id),'status':'failed'},{'$set':{'status':'queued','phase':'validating',
            'error_code':None,'finished_at':None,'lease_until':None,'audit_synced':False}})
        return self.get(str(id))
