"""Versioned, single-shot TeleStyle service contracts and durable jobs."""
from datetime import timedelta
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError
from .model_configs import ConfigError, ModelConfigs
from .production_jobs import ProductionJobs
from .jobs import utcnow

KIND = 'video_style_transfer'
PROFILE = 'telestyle-video-s12-baseline-v1'
WORKFLOW = Path(__file__).parent/'workflows/telestyle-video-v1.json'

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

class StyleParameters(Strict):
    workflow: Literal['telestyle-video-v1'] = 'telestyle-video-v1'
    profile_id: Literal['telestyle-video-s12-baseline-v1'] = PROFILE
    resource_group: str = Field(min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9_.:-]+$')
    steps: int = Field(default=12, ge=1, le=30)
    cfg: float = Field(default=1, ge=1, le=5, allow_inf_nan=False)
    scheduler: Literal['DPM++','FlowMatchEuler','UniPC'] = 'DPM++'
    fast_mode: bool = True
    enable_tiling: bool = True
    poll_seconds: float = Field(default=5, ge=.05, le=30, allow_inf_nan=False)
    timeout_seconds: int = Field(default=1800, ge=30, le=10800)
    queue_retry_seconds: int = Field(default=5, ge=1, le=3600)
    min_free_vram_mb: int = Field(default=0, ge=0, le=200000)
    memory_check_seconds: int = Field(default=30, ge=1, le=3600)
    peer_base_urls: list[str] = Field(default_factory=list, max_length=0)

class Overrides(Strict):
    steps: int | None = Field(default=None, ge=1, le=30)
    cfg: float | None = Field(default=None, ge=1, le=5, allow_inf_nan=False)
    scheduler: Literal['DPM++','FlowMatchEuler','UniPC'] | None = None
    fast_mode: bool | None = None
    enable_tiling: bool | None = None

RESOLUTION_PRESETS = [
    {'id':'auto_480','name':'标准 · 自动横竖屏','landscape':{'width':832,'height':480},'portrait':{'width':480,'height':832}},
    {'id':'auto_576','name':'增强 · 自动横竖屏','landscape':{'width':1024,'height':576},'portrait':{'width':576,'height':1024}},
    {'id':'legacy_portrait','name':'历史竖屏 · 480×832','landscape':{'width':480,'height':832},'portrait':{'width':480,'height':832}},
]


def output_spec(request, source):
    # Missing preset means an immutable historical task, never reinterpret it.
    preset=request.get('resolution_preset','legacy_portrait')
    row=next((p for p in RESOLUTION_PRESETS if p['id']==preset),None)
    if row is None:raise ConfigError('style_resolution_invalid',422)
    if preset=='legacy_portrait':return dict(row['portrait'])
    return dict(row['landscape' if source['width']>source['height'] else 'portrait'])


class StyleRequest(Strict):
    name: str = Field(default='TeleStyle风格迁移', min_length=1, max_length=150)
    source_video_media_id: UUID
    stylized_first_frame_media_id: UUID
    profile_id: Literal['telestyle-video-s12-baseline-v1'] = PROFILE
    seed: int = Field(default=42, ge=0, le=2**53-1)
    resolution_preset: Literal['auto_480','auto_576','legacy_portrait'] = 'auto_480'
    audio_mode: Literal['preserve_source','mute'] = 'preserve_source'
    first_frame_aligned: Literal[True]
    overrides: Overrides = Field(default_factory=Overrides)
    context: dict[str,str] = Field(default_factory=dict, max_length=12)

class ReviewRequest(Strict):
    quality_status: Literal['accepted','rejected','pending_review']
    notes: str = Field(default='', max_length=6000)


def snapshot():
    return {'version':'telestyle-video-v1','sha256':hashlib.sha256(WORKFLOW.read_bytes()).hexdigest()}


def resolve(configs, profile_id=PROFILE):
    rows=list(configs.collection.find({'record_type':'model','kind':'video','provider':'comfyui',
                                      'model':'telestyle-video','enabled':True,'parameters.profile_id':profile_id}))
    if len(rows)!=1:raise ConfigError('style_profile_not_configured' if not rows else 'style_profile_ambiguous',503)
    row=configs.runtime_config(rows[0])
    if row.get('protocol')!='custom_http' or not row.get('comfyui_api_config_id'):
        raise ConfigError('style_instance_reference_required',422)
    StyleParameters.model_validate(row['parameters'])
    return row


def profiles(configs):
    rows=list(configs.collection.find({'record_type':'model','model':'telestyle-video','enabled':True}))
    return {'items':[{'id':PROFILE,'name':'S12单镜头基线','status':'integration_validation',
        'model_config_id':r['_id'],'model_revision':r['revision'],'workflow':snapshot(),
        'width':480,'height':832,'resolution_presets':RESOLUTION_PRESETS,'default_resolution_preset':'auto_480','fps':'source','min_frames':17,'max_frames':116,
        'parameters':{k:v for k,v in r['parameters'].items() if k in ('steps','cfg','scheduler','fast_mode','enable_tiling')},
        'requires_aligned_first_frame':True,'notes':'当前接入验证档位；人工确认首帧。覆盖S12效果不代表任意素材保证。'}
        for r in rows if r.get('parameters',{}).get('profile_id')==PROFILE]}


def inspect_video(path):
    """Full frame timestamps prevent silent VFR conversion and miscounted frames."""
    try:
        raw=subprocess.run(['ffprobe','-v','error','-show_streams','-show_frames','-show_entries',
            'stream=codec_type,width,height,avg_frame_rate:frame=media_type,best_effort_timestamp_time',
            '-of','json',str(path)],capture_output=True,check=True,timeout=45)
        data=json.loads(raw.stdout);v=next(s for s in data['streams'] if s['codec_type']=='video')
        times=[float(f['best_effort_timestamp_time']) for f in data['frames'] if f.get('media_type')=='video']
        fps=Fraction(v['avg_frame_rate'])
        if fps<=0 or len(times)<17 or len(times)>116:
            raise ValueError('fps/frame count')
        if any(abs(t-times[0]-float(i/fps))>.0001 for i,t in enumerate(times)):raise ValueError('nonconstant timestamps')
        if v['width']*v['height']>4096*4096:raise ValueError('dimensions')
        return {'frame_count':len(times),'fps':f'{fps.numerator}/{fps.denominator}','width':v['width'],'height':v['height'],
                'duration_seconds':float(len(times)/fps),'has_audio':any(s['codec_type']=='audio' for s in data['streams'])}
    except (subprocess.SubprocessError,ValueError,ZeroDivisionError,KeyError,StopIteration):
        raise ConfigError('style_video_spec_invalid',422) from None


def graph(request, params, uploaded, job_id, expected, target=None):
    g=json.loads(WORKFLOW.read_text())
    target=target or output_spec(request,expected)
    for node in ('2','5','6'):g[node]['inputs'].update(target)
    g['2']['inputs'].update(video=uploaded[0],expected_frames=expected['frame_count'])
    g['3']['inputs']['image']=uploaded[1]
    g['4']['inputs'].update({k:getattr(params,k) for k in ('steps','cfg','scheduler','fast_mode','enable_tiling')},seed=request['seed'])
    g['5']['inputs'].update(source_video=uploaded[0],expected_frames=expected['frame_count'],
                          preserve_audio=request['audio_mode']=='preserve_source',filename_prefix='prism/style-transfer/'+job_id)
    return g

class StyleJobs(ProductionJobs):
    def submit_style(self, request, key, configs, media):
        self.ensure_indexes()
        old=self.collection.find_one({'idempotency_key':key})
        digest=hashlib.sha256(json.dumps({'type':KIND,'input':request.model_dump(mode='json')},sort_keys=True).encode()).hexdigest()
        if old:
            if old['type']!=KIND or old['request_hash']!=digest:raise ConfigError('idempotency_conflict',409)
            return self.detail(old['_id'])
        config=resolve(configs,request.profile_id)
        refs=media.snapshot([request.source_video_media_id,request.stylized_first_frame_media_id])
        if [r['kind'] for r in refs]!=['video','image']:raise ConfigError('style_input_kind_invalid',422)
        for r in refs:media.read_verified(r['id'],r['sha256'])
        source=inspect_video(media.get(refs[0]['id'])[1])
        image=refs[1]
        if abs(image['width']/image['height']-source['width']/source['height'])/(source['width']/source['height'])>.06:
            raise ConfigError('style_reference_aspect_mismatch',422)
        params=StyleParameters.model_validate(config['parameters']).model_copy(update=request.overrides.model_dump(exclude_none=True))
        row=dict(_id=str(uuid4()),schema_version=1,type=KIND,status='queued',phase='queued',created_at=utcnow(),
            started_at=None,finished_at=None,duration_ms=None,request=request.model_dump(mode='json'),
            request_hash=digest,idempotency_key=key,reference_snapshot=refs,source_spec=source,output_spec=output_spec(request.model_dump(),source),
            workflow_snapshot=snapshot(),model_config=ModelConfigs.snapshot(config),effective_parameters=params.model_dump(),
            provider='comfyui',requested_model='telestyle-video',effective_prompt='',result=None,error_code=None,
            execution=None,quality_status='pending_review',attempt=0,worker_id=None,lease_until=None)
        try:self.collection.insert_one(row)
        except DuplicateKeyError:return self.submit_style(request,key,configs,media)
        return self.detail(row['_id'])

    def detail(self,id):
        row=self.collection.find_one({'_id':str(id),'type':KIND})
        if not row:raise ConfigError('style_job_not_found',404)
        return self.public(row)|{'source_spec':row['source_spec'],'output_spec':row.get('output_spec') or output_spec(row['request'],row['source_spec']),'effective_parameters':row['effective_parameters'],
            'resource_usage':row.get('resource_usage'),
            'reviewed_at':row.get('reviewed_at'),'quality_status':row.get('quality_status','pending_review'),'review_notes':row.get('review_notes',''),
            'execution':{k:v for k,v in (row.get('execution') or {}).items() if k in ('state','prompt_id','submission_id')},
            'retryable':row.get('error_code') in ('style_result_fetch_failed','comfy_execution_timeout','execution_outcome_unknown')}

    def review(self,id,payload):
        self.detail(id)
        if self.collection.update_one({'_id':str(id),'type':KIND,'status':'succeeded'}, {'$set':{
            'quality_status':payload.quality_status,'review_notes':payload.notes,'reviewed_at':utcnow()}}).matched_count!=1:
            raise ConfigError('style_review_requires_success',409)
        return self.detail(id)

    def recover(self,id):
        row=self.collection.find_one({'_id':str(id),'type':KIND})
        if not row:raise ConfigError('style_job_not_found',404)
        if row['status']=='failed' and (row.get('execution') or {}).get('state') in ('submitting','submitted','completed'):
            self.collection.update_one({'_id':str(id),'type':KIND,'status':'failed'}, {'$set':{
                'status':'queued','phase':'recovering','finished_at':None,'error_code':None,'audit_synced':False,'not_before':utcnow()}})
            return self.detail(id)
        raise ConfigError('style_job_not_recoverable',409)


def put_report(media,report,job_id):
    content=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode();digest=hashlib.sha256(content).hexdigest()
    id=str(uuid5(NAMESPACE_URL,f'prism:style-report:{job_id}:{digest}'))
    relative=Path('outputs')/id/'report.json';path=media.root/relative;path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp');temporary.write_bytes(content);temporary.replace(path)
    row=dict(_id=id,id=id,kind='document',mime_type='application/json',size_bytes=len(content),sha256=digest,
             relative_path=str(relative),job_id=job_id,created_at=utcnow())
    media.collection.update_one({'_id':id},{'$setOnInsert':row},upsert=True)
    return media.public(row)|{'download_url':f'/v1/media/{id}/download','role':'report'}
