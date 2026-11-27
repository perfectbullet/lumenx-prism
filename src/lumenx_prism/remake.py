"""Single-window Remake edit contracts; no H3 binding or sample-specific prompts."""
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Literal
from uuid import UUID,uuid4
from pydantic import Field
from pymongo.errors import DuplicateKeyError
from .style_transfer import Strict,ReviewRequest
from .production_jobs import ProductionJobs
from .model_configs import ConfigError,ModelConfigs
from .jobs import utcnow

KIND='remake_video_generation'
WORKFLOW=Path(__file__).parent/'workflows/remake-edit-v1.json'
SECTIONS=('subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music')
PRESETS={'portrait':(480,832),'landscape':(832,480)}
UPSTREAM='7e5be143702dd53b9154482de673b8519ed2d4d6'
DEFAULT_PROMPT='''subject_definitions:
<Video 1> supplies the original people, action, camera framing and timing.
<Picture 1> is the corresponding first frame painted in the target style.

summary:
[video editing] The source scene rendered in the visual style of <Picture 1>.

retention_analysis:
Preserve source identities, person count, clothing design, poses, expressions, gaze, mouth timing, motion, framing, occlusion and scene layout. Change only visual rendering.

detailed_description:
One continuous shot matching <Video 1>, with the linework, materials, shading and palette of <Picture 1>. No new people, props, text, panels or added action. Repeated tail frames are padding only.

overall_soundscape:
Retain the source soundtrack when present. Otherwise silence.

non_diegetic_music:
No added music.
'''

class Parameters(Strict):
    resource_group: str=Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.:-]+$')
    generation_min_free_vram_mb: int=Field(default=22000,ge=0,le=200000)
    min_free_vram_mb: int=Field(default=0,ge=0,le=200000)
    memory_check_seconds: int=Field(default=30,ge=1,le=3600)
    queue_retry_seconds: int=Field(default=5,ge=1,le=3600)
    poll_seconds: float=Field(default=3,ge=.05,le=30,allow_inf_nan=False)
    timeout_seconds: int=Field(default=10800,ge=30,le=21600)
    peer_base_urls: list[str]=Field(default_factory=list,max_length=8)
    keyframe_until: Literal[0.9]=.9
    node_revision: str=UPSTREAM

class Context(Strict):
    case_id: str=Field(min_length=1,max_length=120)
    style_plan_id: UUID
    plan_revision: int=Field(ge=1)

class RemakeRequest(Strict):
    name: str=Field(default='Remake画风迁移',min_length=1,max_length=150)
    model_config_id: UUID
    source_video_media_id: UUID
    stylized_first_frame_media_id: UUID
    prompt: str=Field(default=DEFAULT_PROMPT,min_length=1,max_length=18000)
    preset: Literal['portrait','landscape']='portrait'
    seed: int=Field(default=42,ge=0,le=2**53-1)
    audio_mode: Literal['preserve_source','mute']='preserve_source'
    context: Context|None=None


def file_hash(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024**2),b''):h.update(b)
    return h.hexdigest()
def snapshot():
    return {'version':'remake-edit-v1','sha256':file_hash(WORKFLOW),'preprocessing_version':'nearest-timeline-v1','preprocessing_sha256':file_hash(Path(__file__).with_name('remake_media.py')),'upstream_revision':UPSTREAM}
def model_frames(n):
    if not 1<=n<=345:raise ConfigError('remake_frame_count_out_of_range',422)
    m=5+17*max(5,math.ceil((n-5)/17))
    if m>345:raise ConfigError('remake_window_too_long_split_first',422)
    return m

def parse_prompt(text,frames=345):
    pattern=re.compile(r'^\s*('+ '|'.join(SECTIONS)+r')\s*:\s*',re.M|re.I)
    matches=list(pattern.finditer(text));names=[m.group(1).lower() for m in matches]
    if not matches or names!=list(SECTIONS) or text[:matches[0].start()].strip():
        raise ConfigError('remake_prompt_sections_invalid',422)
    parts={name:text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip() for i,(name,m) in enumerate(zip(names,matches))}
    if any(not p for p in parts.values()):raise ConfigError('remake_prompt_empty_section',422)
    refs=re.findall(r'<(Video|Picture)\b([^>]*)>',text,re.I)
    if any(not re.fullmatch(r'\s+1',number) for _,number in refs) or {k.lower() for k,_ in refs}!={'video','picture'}:
        raise ConfigError('remake_prompt_reference_invalid',422)
    for match in re.finditer(r'(?<![\d:])(?:(\d{1,2}):)?(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?(?![\d:])',text):
        hour,minute,second,ms=match.groups();seconds=int(hour or 0)*3600+int(minute)*60+int(second)+float('0.'+(ms or '0'))
        if int(second)>59 or (hour and int(minute)>59) or seconds>=frames/24:
            raise ConfigError('remake_prompt_timestamp_out_of_window',422)
    return parts

def sound_prompt(prompt,has_audio,audio_mode):
    parts=parse_prompt(prompt)
    if audio_mode=='mute' or not has_audio:
        parts['overall_soundscape']='Silence. No dialogue, sound effects or music. The temporary model audio track is silent.'
        parts['non_diegetic_music']='No music.'
    else:
        parts['overall_soundscape']='Preserve the original source soundtrack and its timing. The repeated padded tail is silent. No added dialogue or sound effects.'
        parts['non_diegetic_music']='Preserve source music only when present; no added music.'
    return '\n\n'.join(k+':\n'+parts[k] for k in SECTIONS)+'\n'

def resolve(configs,id):
    row=configs.runtime_config(configs.get(str(id)))
    if row.get('model')!='viggle-remake-edit' or row.get('provider')!='comfyui' or row.get('kind')!='video' or not row.get('enabled') or not row.get('comfyui_api_config_id'):
        raise ConfigError('remake_model_not_configured',422)
    Parameters.model_validate(row['parameters']);return row

def profiles(configs):
    rows=list(configs.collection.find({'record_type':'model','model':'viggle-remake-edit','enabled':True}))
    return {'items':[{'id':r['_id'],'name':r['name'],'revision':r['revision'],'presets':{k:{'width':w,'height':h,'validation':'integration_profile'} for k,(w,h) in PRESETS.items()},
            'fps':24,'max_frames':345,'min_computed_frames':90,'pins':'0','keyframe_until':.9,'forwards':6,'default_prompt':DEFAULT_PROMPT,'sections':list(SECTIONS)} for r in rows]}

class RemakeJobs(ProductionJobs):
    def raw(self,id):
        r=self.collection.find_one({'_id':str(id),'type':KIND})
        if not r:raise ConfigError('remake_job_not_found',404)
        return r
    def detail(self,id):
        row=self.raw(id);result=self.public(row)
        result.update({k:row.get(k) for k in ('source_spec','input_estimate','effective_parameters','resource_usage','quality_status','review_notes','reviewed_at','preprocessing_timing','postprocessing_timing','prompt_adjustments','memory_admission','queue_timing')})
        result['execution']={k:v for k,v in (row.get('execution') or {}).items() if k in ('state','prompt_id','submission_id')}
        result['retryable']=row['status']=='failed' and row.get('error_code') in ('execution_outcome_unknown','comfy_execution_timeout','remake_result_fetch_failed')
        return result
    def submit_remake(self,request,key,configs,media):
        self.ensure_indexes();body=request.model_dump(mode='json');rh=hashlib.sha256(json.dumps({'type':KIND,'input':body},sort_keys=True).encode()).hexdigest()
        old=self.collection.find_one({'idempotency_key':key})
        if old:
            if old['type']!=KIND or old['request_hash']!=rh:raise ConfigError('idempotency_conflict',409)
            return self.detail(old['_id'])
        parse_prompt(request.prompt)
        config=resolve(configs,request.model_config_id);params=Parameters.model_validate(config['parameters'])
        refs=[];rows=[]
        for id,kind in [(request.source_video_media_id,'video'),(request.stylized_first_frame_media_id,'image')]:
            row,path=media.get(str(id))
            if row['kind']!=kind or file_hash(path)!=row['sha256']:raise ConfigError('remake_media_invalid',422)
            rows.append(row);refs.append(media.public(row))
        source,image=rows
        if not 0<source.get('duration_seconds',0)<=14.5:raise ConfigError('remake_source_too_long_split_first',422)
        if abs(image['width']/image['height']-source['width']/source['height'])/(source['width']/source['height'])>.06:raise ConfigError('remake_reference_aspect_mismatch',422)
        if request.context:
            from .video_style_plans import StylePlans
            p=StylePlans(self.collection.database,media).raw(request.context.style_plan_id)
            if p['case_id']!=request.context.case_id or p['revision']!=request.context.plan_revision or p.get('frame_index')!=0 or p['source_video']['id']!=source['id'] or (p.get('selected_frame') or {}).get('media',{}).get('id')!=image['id']:
                raise ConfigError('remake_style_plan_changed',409)
        estimated=source.get('frame_count') if source.get('fps')=='24/1' else None
        estimated=estimated or (round(source['duration_seconds']*24) if source.get('fps')=='24/1' else math.ceil(source['duration_seconds']*24-1e-3))
        estimate={'estimated':True,'source_frame_count':source.get('frame_count'),'source_fps':source.get('fps'),'normalized_frames':estimated,'model_frames':model_frames(estimated),'final_duration_seconds':estimated/24}
        parse_prompt(request.prompt,estimate['model_frames'])
        row=dict(_id=str(uuid4()),schema_version=1,type=KIND,status='queued',phase='queued',created_at=utcnow(),started_at=None,finished_at=None,duration_ms=None,
            request=body,request_hash=rh,idempotency_key=key,reference_snapshot=refs,input_estimate=estimate,effective_prompt=request.prompt,
            model_config=ModelConfigs.snapshot(config),workflow_snapshot=snapshot(),effective_parameters={'mode':'edit_int8','pins':'0','keyframe_until':params.keyframe_until,'forwards':6,'resource_group':params.resource_group,'generation_min_free_vram_mb':params.generation_min_free_vram_mb,'node_revision':params.node_revision},
            provider='comfyui',requested_model='viggle-remake-edit',display_title=request.name,result=None,error_code=None,attempt=0,worker_id=None,lease_until=None,quality_status='pending_review',execution=None)
        try:self.collection.insert_one(row)
        except DuplicateKeyError:return self.submit_remake(request,key,configs,media)
        return self.detail(row['_id'])
    def review(self,id,payload):
        self.raw(id)
        if self.collection.update_one({'_id':str(id),'type':KIND,'status':'succeeded'},{'$set':{'quality_status':payload.quality_status,'review_notes':payload.notes,'reviewed_at':utcnow()}}).matched_count!=1:raise ConfigError('remake_review_requires_success',409)
        return self.detail(id)
    def recover(self,id):
        r=self.detail(id)
        if not r['retryable']:raise ConfigError('remake_job_not_recoverable',409)
        self.collection.update_one({'_id':str(id),'status':'failed'},{'$set':{'status':'queued','phase':'recovering','error_code':None,'finished_at':None,'not_before':utcnow(),'audit_synced':False}})
        return self.detail(id)
