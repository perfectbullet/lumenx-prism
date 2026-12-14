"""ID-V2V contracts, immutable inputs and durable control/generation records."""
import hashlib
import json
import math
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from pymongo.errors import DuplicateKeyError
from .style_transfer import Strict, ReviewRequest, put_report
from .production_jobs import ProductionJobs
from .model_configs import ConfigError, ModelConfigs
from .jobs import utcnow
from .idv2v_sam3_prepare import SAM3_MASK_TEST_MAX_SECONDS, sam3_object_limit

PREPARATION='idv2v_control_preparation'
GENERATION='idv2v_video_generation'
KINDS=[PREPARATION,GENERATION]
WORKFLOW=Path(__file__).parent/'workflows/idv2v-video-v1.json'
SCRIPT=Path(__file__).with_name('idv2v_prepare.py')
AUTO_SCRIPT=Path(__file__).with_name('idv2v_auto_prepare.py')
SAM3_SCRIPT=Path(__file__).with_name('idv2v_sam3_prepare.py')
# Both earlier SAM3 workflows emitted raw tracking masks. Preserve the
# execution contract of jobs and control artifacts created with either version.
SAM3_RAW_SCRIPT_HASHES=frozenset({
    'e0ecf52f6092e2f327cc0b55bdbba5c397590cdf1339cd894fdeb5efa67af775',
    '678512cc19d6fb4ce97f70a766e728cbf967b40e46e1e262121d2b65890af3c5',
})
SAM3_SINGLE_COUNT_SCRIPT_HASH='e1d3f13c3d5278b704e627d1d8ab1b6b0bffcd36c998dc6f69a3674c3fafc950'
LEGACY_SAM3_SCRIPT_HASHES=SAM3_RAW_SCRIPT_HASHES | {
    SAM3_SINGLE_COUNT_SCRIPT_HASH,
    'c7445ea95f6c3c9f2935571b946c0e8f36a3f15d33a93ff159c5ef3c4537be61',
}
PRESETS={'portrait':(480,832),'landscape':(832,480)}

class Parameters(Strict):
    resource_group: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.:-]+$')
    sam_python: str = Field(min_length=1)
    sam_checkpoint: str = Field(min_length=1)
    sam_checkpoint_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    sam_config: Literal['configs/sam2.1/sam2.1_hiera_b+.yaml']='configs/sam2.1/sam2.1_hiera_b+.yaml'
    sam3_api_config_id: UUID|None=None
    sam3_checkpoint: str='sam3/sam3.pt'
    sam3_checkpoint_sha256: str=''
    steps: int = Field(default=30,ge=1,le=50)
    cfg: float = Field(default=5,ge=1,le=10,allow_inf_nan=False)
    shift: float = Field(default=5,ge=1,le=10,allow_inf_nan=False)
    poll_seconds: float = Field(default=5,ge=.05,le=30,allow_inf_nan=False)
    timeout_seconds: int = Field(default=7200,ge=60,le=21600)
    queue_retry_seconds: int = Field(default=5,ge=1,le=60)
    sam_min_free_vram_mb: int = Field(default=4096,ge=0,le=200000)
    generation_min_free_vram_mb: int = Field(default=22000,ge=0,le=200000)
    memory_check_seconds: int = Field(default=30,ge=1,le=3600)
    min_free_vram_mb: int = Field(default=28000,ge=0,le=200000)
    peer_base_urls: list[str] = Field(default_factory=list)

class Box(Strict):
    x1: float=Field(ge=0,le=1,allow_inf_nan=False)
    y1: float=Field(ge=0,le=1,allow_inf_nan=False)
    x2: float=Field(ge=0,le=1,allow_inf_nan=False)
    y2: float=Field(ge=0,le=1,allow_inf_nan=False)
    @model_validator(mode='after')
    def area(self):
        if self.x2-self.x1<.005 or self.y2-self.y1<.005:raise ValueError('人物框太小或坐标倒置')
        return self

class PreparationRequest(Strict):
    model_config_id: UUID
    source_video_media_id: UUID
    preset: Literal['portrait','landscape']='portrait'
    target_fps: Literal[24,25]=24
    # Omitted mode retains the existing box-based HTTP contract.
    control_mode: Literal['sam2_box','sam2_auto','sam3_person']='sam2_box'
    boxes: list[Box]=Field(default_factory=list,max_length=8)
    min_area_ratio: float=Field(default=.005,ge=.0005,le=.5,allow_inf_nan=False)
    max_area_ratio: float=Field(default=.95,ge=.01,le=.995,allow_inf_nan=False)
    top_n: int=Field(default=5,ge=1,le=8)
    sam3_prompt: str|None=Field(default=None,max_length=160)
    name: str|None=Field(default=None,max_length=200)

    @model_validator(mode='after')
    def control_input(self):
        if self.control_mode=='sam2_box' and not self.boxes:raise ValueError('手动模式需要至少一个人物框')
        if self.control_mode in ('sam2_auto','sam3_person') and self.boxes:raise ValueError('自动模式不接受人物框，请切换为手动模式')
        if self.sam3_prompt is not None:
            self.sam3_prompt=self.sam3_prompt.strip()
            if self.control_mode!='sam3_person' or not self.sam3_prompt or any(ord(c)<32 for c in self.sam3_prompt):
                raise ValueError('请为 SAM3 输入有效的文本提示词')
            sam3_object_limit(self.sam3_prompt)
        if self.name is not None:
            self.name=self.name.strip() or None
        if self.min_area_ratio>=self.max_area_ratio:raise ValueError('最小面积比例必须小于最大面积比例')
        return self

class Overrides(Strict):
    steps: int|None=Field(default=None,ge=1,le=50)
    cfg: float|None=Field(default=None,ge=1,le=10,allow_inf_nan=False)
    shift: float|None=Field(default=None,ge=1,le=10,allow_inf_nan=False)

class Context(Strict):
    case_id: str=Field(min_length=1,max_length=120)
    style_plan_id: UUID
    plan_revision: int=Field(ge=1)

class GenerationRequest(Strict):
    name: str=Field(default='ID-V2V画风迁移',min_length=1,max_length=150)
    model_config_id: UUID
    source_video_media_id: UUID
    stylized_first_frame_media_id: UUID
    preparation_id: UUID
    prompt: str=Field(min_length=1,max_length=12000)
    negative_prompt: str=Field(default='blurry, low quality, distorted face, extra limbs, watermark, text',max_length=6000)
    seed: int=Field(default=42,ge=0,le=2**53-1)
    audio_mode: Literal['preserve_source','mute']='preserve_source'
    overrides: Overrides=Field(default_factory=Overrides)
    context: Context|None=None


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()
def file_hash(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024**2),b''):h.update(block)
    return h.hexdigest()
def versions(mode='sam2_box'):
    result={'workflow':file_hash(WORKFLOW),'preparation_script':file_hash(SCRIPT),'version':'idv2v-video-v1'}
    if mode=='sam2_auto':result.update(control_mode=mode,auto_script=file_hash(AUTO_SCRIPT))
    if mode=='sam3_person':result.update(control_mode=mode,sam3_script=file_hash(SAM3_SCRIPT))
    return result

def workflow_matches(snapshot):
    current=versions(snapshot.get('control_mode','sam2_box'))
    if snapshot==current:
        return True
    sam3_script=snapshot.get('sam3_script')
    return (snapshot.get('control_mode')=='sam3_person' and sam3_script in LEGACY_SAM3_SCRIPT_HASHES
            and snapshot=={**current,'sam3_script':sam3_script})

def request_body(request):
    body=request.model_dump(mode='json')
    if isinstance(request,PreparationRequest):
        for key in ('sam3_prompt','name'):
            if body[key] is None:
                body.pop(key)
    if isinstance(request,PreparationRequest) and request.control_mode=='sam2_box':
        # Keep old idempotency hashes, control fingerprints and queued jobs valid.
        for key in ('control_mode','min_area_ratio','max_area_ratio','top_n'):body.pop(key,None)
    return body
def mask_test_title(prompt,created_at):
    return f"{prompt} · {created_at.astimezone(ZoneInfo('Asia/Shanghai')):%Y-%m-%d %H:%M:%S}"

def windows(count):
    if not 17<=count<=240:raise ConfigError('idv2v_frame_count_out_of_range',422)
    starts=[0]
    if count>81:
        starts=[];offset=0
        while offset+81<count:starts.append(offset);offset+=80
        starts.append(count-81)
    return [{'index':i,'source_start':s,'valid_frames':min(81,count-s),
             'model_frames':1+4*math.ceil((min(81,count-s)-1)/4)} for i,s in enumerate(starts)]
def geometry(sw,sh,width,height):
    scale=min(width/sw,height/sh)
    # Even dimensions match ffmpeg's explicit resize and deterministic padding.
    rw=max(2,int(sw*scale)//2*2);rh=max(2,int(sh*scale)//2*2)
    return {'source_width':sw,'source_height':sh,'width':width,'height':height,'resized_width':rw,
            'resized_height':rh,'left':(width-rw)//2,'top':(height-rh)//2}
def map_box(box,g):return [box['x1']*g['resized_width']+g['left'],box['y1']*g['resized_height']+g['top'],box['x2']*g['resized_width']+g['left'],box['y2']*g['resized_height']+g['top']]

def resolve(configs,id):
    row=configs.runtime_config(configs.get(str(id)))
    if row.get('model')!='id-v2v' or row.get('provider')!='comfyui' or row.get('kind')!='video' or not row.get('enabled') or not row.get('comfyui_api_config_id'):
        raise ConfigError('idv2v_model_not_configured',422)
    params=Parameters.model_validate(row['parameters'])
    if params.sam3_api_config_id:
        from .comfy_api_configs import ComfyApiConfigs
        service=ComfyApiConfigs(configs.collection.database).get(str(params.sam3_api_config_id),require_enabled=True)
        if service['resource_group']!=params.resource_group:raise ConfigError('sam3_gpu_group_mismatch',422)
        url=service['base_url']
        row['parameters']['peer_base_urls']=[u for u in dict.fromkeys([*row['parameters'].get('peer_base_urls',[]),url]) if u.rstrip('/')!=row['base_url'].rstrip('/')]
        row.setdefault('_comfyui_peer_auth',{})[url]=service.get('api_key','')
    return row

def profiles(configs):
    rows=list(configs.collection.find({'record_type':'model','model':'id-v2v','enabled':True}))
    return {'items':[{'id':r['_id'],'name':r['name'],'revision':r['revision'],'presets':{k:{'width':w,'height':h} for k,(w,h) in PRESETS.items()},
            'control_modes':(['sam3_person','sam2_box'] if r['parameters'].get('sam3_api_config_id') else ['sam2_auto','sam2_box']),'min_frames':17,'max_frames':240,'sam3_mask_test_max_seconds':SAM3_MASK_TEST_MAX_SECONDS,'fps':[24,25],'parameters':{k:r['parameters'].get(k,d) for k,d in [('steps',30),('cfg',5),('shift',5)]}} for r in rows]}

class IDV2VJobs(ProductionJobs):
    def raw(self,id,kind=None):
        row=self.collection.find_one({'_id':str(id),'type':kind or {'$in':KINDS}})
        if not row:raise ConfigError('idv2v_job_not_found',404)
        return row
    def detail(self,id,kind=None):
        row=self.raw(id,kind)
        extra={k:row.get(k) for k in ('source_spec','effective_parameters','resource_usage','quality_status','review_notes','reviewed_at','preparation_fingerprint','windows','control_diagnostics','memory_admission','control_quality_status','control_review_notes','control_reviewed_at','control_review_origin_id')}
        if row['type']==PREPARATION:extra['control_quality_status']=row.get('control_quality_status','pending_review')
        # Filesystem paths and SAM interpreter settings remain server-side.
        result=self.public(row);result['model_config']={k:v for k,v in result['model_config'].items() if k!='parameters'}
        prompt=row['request'].get('sam3_prompt') if row['type']==PREPARATION else None
        if prompt and not row['request'].get('name') and (result.get('display_title') or '').startswith('ID-V2V人物控制 · '):
            result['display_title']=mask_test_title(prompt,row['created_at'])
        extra['retryable']=row['status']=='failed' and row.get('error_code') in ('execution_outcome_unknown','comfy_execution_timeout','idv2v_result_fetch_failed','idv2v_preparation_pending_receipt')
        return result|extra
    def submit_idv2v(self,request,key,configs,media,kind):
        self.ensure_indexes();body=request_body(request);snapshot=versions(body.get('control_mode','sam2_box'));rh=digest({'type':kind,'input':body})
        old=self.collection.find_one({'idempotency_key':key})
        if old:
            if old['type']!=kind or old['request_hash']!=rh:raise ConfigError('idempotency_conflict',409)
            return self.detail(old['_id'])
        config=resolve(configs,request.model_config_id);params=Parameters.model_validate(config['parameters'])
        source,path=media.get(str(request.source_video_media_id))
        if source['kind']!='video':raise ConfigError('idv2v_source_not_video',422)
        if file_hash(path)!=source['sha256']:raise ConfigError('media_hash_mismatch',409)
        refs=[media.public(source)];extra={}
        if kind==PREPARATION:
            max_seconds=SAM3_MASK_TEST_MAX_SECONDS if request.sam3_prompt is not None else 10.1
            if source.get('duration_seconds',0)>max_seconds:raise ConfigError('idv2v_source_too_long',422)
            if request.control_mode=='sam3_person':
                from .comfy_api_configs import ComfyApiConfigs
                if not params.sam3_api_config_id:raise ConfigError('sam3_service_not_configured',422)
                service=ComfyApiConfigs(self.collection.database).get(str(params.sam3_api_config_id),require_enabled=True)
                if service['resource_group']!=params.resource_group:raise ConfigError('sam3_gpu_group_mismatch',422)
                extra['sam3_service_snapshot']={'id':service['_id'],'revision':service['revision']}
            control_keys=('preset','target_fps','boxes') if request.control_mode=='sam2_box' else ('preset','target_fps','control_mode','min_area_ratio','max_area_ratio','top_n')
            fp=digest({'source':source['sha256'],'request':{k:body[k] for k in control_keys},
                       'sam_checkpoint':params.sam_checkpoint_sha256,'sam_config':params.sam_config,'script':snapshot['preparation_script'],**({'auto_script':snapshot['auto_script']} if request.control_mode=='sam2_auto' else {})})
            if request.control_mode=='sam3_person':
                fp=digest({'base':fp,'sam3_script':snapshot['sam3_script'],'service':extra['sam3_service_snapshot'],
                           'checkpoint':params.sam3_checkpoint,'sha256':params.sam3_checkpoint_sha256,
                           **({'sam3_prompt':request.sam3_prompt} if request.sam3_prompt is not None else {})})
            extra['preparation_fingerprint']=fp
        else:
            prep=self.raw(request.preparation_id,PREPARATION)
            if prep['status']!='succeeded':raise ConfigError('idv2v_control_not_ready',409)
            # Technical readiness gates execution; quality review is non-blocking.
            origin=self.raw(prep.get('control_origin_id',prep['_id']),PREPARATION)
            # Retain review records for problem localization without fabricating acceptance.
            snapshot=versions(prep['request'].get('control_mode','sam2_box'))
            if not workflow_matches(prep['workflow_snapshot']):raise ConfigError('idv2v_control_version_mismatch',409)
            if prep['request']['source_video_media_id']!=str(request.source_video_media_id) or prep['model_config']['id']!=str(request.model_config_id) or prep['model_config']['revision']!=config['revision'] or prep['reference_snapshot'][0]['sha256']!=source['sha256']:
                raise ConfigError('idv2v_control_input_mismatch',409)
            image,ipath=media.get(str(request.stylized_first_frame_media_id))
            if image['kind']!='image' or file_hash(ipath)!=image['sha256']:raise ConfigError('idv2v_reference_invalid',422)
            if abs(image['width']/image['height']-source['width']/source['height'])/(source['width']/source['height'])>.06:raise ConfigError('idv2v_reference_aspect_mismatch',422)
            refs.append(media.public(image))
            if request.context:
                from .video_style_plans import StylePlans
                # Relations are validated from immutable plan records, never client labels.
                plan=StylePlans(self.collection.database,media).raw(request.context.style_plan_id)
                selected=(plan.get('selected_frame') or {}).get('media',{})
                actual_source=plan.get('source_video',{})
                if plan.get('frame_index')!=0 or plan['case_id']!=request.context.case_id or plan['revision']!=request.context.plan_revision or selected.get('id')!=str(request.stylized_first_frame_media_id) or actual_source.get('id')!=str(request.source_video_media_id):
                    raise ConfigError('idv2v_style_plan_changed',409)
            extra.update(source_spec=prep['source_spec'],windows=[{**w,'state':'new'} for w in windows(prep['source_spec']['frame_count'])],preparation_fingerprint=prep['preparation_fingerprint'])
        created_at=utcnow()
        display_title=body.get('name')
        if not display_title:
            prompt=body.get('sam3_prompt')
            display_title=mask_test_title(prompt,created_at) if prompt else 'ID-V2V人物控制 · '+source['id'][:8]
        row=dict(_id=str(uuid4()),schema_version=1,type=kind,status='queued',phase='queued',created_at=created_at,started_at=None,finished_at=None,
                 request=body,request_hash=rh,idempotency_key=key,model_config=ModelConfigs.snapshot(config),workflow_snapshot=snapshot,
                 effective_parameters={k:v for k,v in params.model_dump().items() if k in ('resource_group','steps','cfg','shift')},
                 provider='comfyui',requested_model='id-v2v',display_title=display_title,reference_snapshot=refs,effective_prompt=body.get('prompt',''),
                 result=None,error_code=None,attempt=0,worker_id=None,lease_until=None,quality_status='pending_review',**extra)
        if kind==GENERATION:row['effective_parameters'].update(request.overrides.model_dump(exclude_none=True))
        try:self.collection.insert_one(row)
        except DuplicateKeyError:return self.submit_idv2v(request,key,configs,media,kind)
        return self.detail(row['_id'])
    def review(self,id,payload):
        self.raw(id,GENERATION)
        if self.collection.update_one({'_id':str(id),'type':GENERATION,'status':'succeeded'},{'$set':{'quality_status':payload.quality_status,'review_notes':payload.notes,'reviewed_at':utcnow()}}).matched_count!=1:raise ConfigError('idv2v_review_requires_success',409)
        return self.detail(id)
    def review_control(self,id,payload):
        row=self.raw(id,PREPARATION)
        if row['status']!='succeeded':raise ConfigError('idv2v_control_review_requires_success',409)
        # Reviews apply to aliases of the same immutable mask files, not every mask for this source.
        origin=row.get('control_origin_id',row['_id'])
        self.collection.update_many({'type':PREPARATION,'status':'succeeded',
                                     'preparation_fingerprint':row['preparation_fingerprint'],
                                     '$or':[{'_id':origin},{'control_origin_id':origin}]},
                                    {'$set':{'control_quality_status':payload.quality_status,'control_review_notes':payload.notes,
                                             'control_reviewed_at':utcnow(),'control_review_origin_id':row['_id']}})
        return self.detail(id,PREPARATION)
    def recover(self,id):
        row=self.detail(id)
        if not row['retryable']:raise ConfigError('idv2v_job_not_recoverable',409)
        self.collection.update_one({'_id':str(id),'status':'failed'},{'$set':{'status':'queued','phase':'recovering','finished_at':None,'error_code':None,'audit_synced':False,'not_before':utcnow()}})
        return self.detail(id)
