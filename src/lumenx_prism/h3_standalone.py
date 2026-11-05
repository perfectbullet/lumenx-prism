"""Versioned H3 Standalone inputs and deterministic native ComfyUI graphs."""
import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import UUID
from pydantic import Field,model_validator,field_validator
from .production_schemas import Strict
from .model_configs import ConfigError

MODES=('t2v','fl2va','ref2va')
FPS=24

class VideoReference(Strict):
    media_id:UUID
    use_audio:bool=False

class H3StandaloneInput(Strict):
    engine:Literal['standalone']='standalone'
    mode:Literal['t2v','fl2va','ref2va']
    prompt_mode:Literal['raw']='raw'
    name:str=Field(default='',max_length=100)
    prompt:str=Field(min_length=1,max_length=16000)
    width:int=Field(default=1344,ge=256,le=2048,strict=True)
    height:int=Field(default=768,ge=256,le=2048,strict=True)
    duration_seconds:float=Field(default=5,ge=4,le=15,allow_inf_nan=False)
    seed:int=Field(default=0,ge=0,le=2**53-1,strict=True)
    steps:int=Field(default=20,ge=1,le=50,strict=True)
    generate_audio:bool=True
    first_frame_media_id:UUID|None=None
    last_frame_media_id:UUID|None=None
    reference_media_ids:list[UUID]=Field(default_factory=list,max_length=9)
    reference_audio_media_ids:list[UUID]=Field(default_factory=list,max_length=3)
    video_references:list[VideoReference]=Field(default_factory=list,max_length=3)
    ref_image_size:Literal['match','max']='match'
    model_config_id:UUID|None=None

    @field_validator('prompt')
    @classmethod
    def not_blank(cls,value):
        if not value.strip():raise ValueError('请填写提示词')
        return value

    @model_validator(mode='after')
    def validate_mode(self):
        if self.width%32 or self.height%32 or self.width*self.height>2_000_000:
            raise ValueError('尺寸必须是32的倍数，总像素不超过2 MP')
        refs=self.reference_media_ids+self.reference_audio_media_ids+[v.media_id for v in self.video_references]
        frames=[id for id in (self.first_frame_media_id,self.last_frame_media_id) if id]
        if self.mode=='t2v' and (refs or frames):raise ValueError('T2V不接收参考素材')
        if self.mode=='fl2va' and (not self.first_frame_media_id or refs):raise ValueError('FL2VA需要首帧，尾帧可选，不接收其他参考素材')
        if self.mode=='ref2va' and (frames or not refs):raise ValueError('Ref2VA需要图片、音频或视频参考，不能指定首尾帧')
        if len(set(refs))!=len(refs):raise ValueError('参考素材不能重复')
        return self

    @property
    def input_media_ids(self):
        if self.mode=='fl2va':return [x for x in (self.first_frame_media_id,self.last_frame_media_id) if x]
        return self.reference_media_ids+[v.media_id for v in self.video_references]+self.reference_audio_media_ids


def frame_count(seconds):
    length=max(5,round(seconds*FPS))
    return length+((5-length%17)%17)


def template(mode):
    if mode not in MODES:raise ConfigError('h3_mode_invalid',422)
    return json.loads((Path(__file__).parent/'workflows'/f'h3-{mode}-standalone-v1.json').read_text())


def snapshot(request):
    mode=request['mode'];path=Path(__file__).parent/'workflows'/f'h3-{mode}-standalone-v1.json'
    return {'version':f'h3-{mode}-standalone-v1','sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def references(payload,media):
    refs=media.snapshot(payload.input_media_ids)
    images=len([x for x in (payload.first_frame_media_id,payload.last_frame_media_id) if x]) if payload.mode=='fl2va' else len(payload.reference_media_ids)
    expected=['image']*images+['video']*len(payload.video_references)+['audio']*len(payload.reference_audio_media_ids)
    if [r['kind'] for r in refs]!=expected:raise ConfigError('h3_reference_kind_mismatch',422)
    for r in refs:
        if r['kind'] in ('audio','video') and not .2<=r.get('duration_seconds',0)<=15.05:raise ConfigError('h3_reference_duration_invalid',422)
        if r['kind']=='video' and (r.get('duration_seconds',0)<2 or str(r.get('fps')) not in ('24/1','24','24.0')):raise ConfigError('h3_reference_video_requires_24fps',422)
        media.read_verified(r['id'],r['sha256'])
    for v,r in zip(payload.video_references,refs[images:]):
        if v.use_audio and not r.get('has_audio'):raise ConfigError('h3_reference_video_has_no_audio',422)
    return refs


def build(request,prompt,uploaded,job_id):
    p=H3StandaloneInput.model_validate(request);g=template(p.mode)
    if len(uploaded)!=len(p.input_media_ids):raise ConfigError('h3_reference_count_mismatch',422)
    entry=g['104']['inputs'];entry.update(prompt=prompt,width=p.width,height=p.height,length=frame_count(p.duration_seconds))
    g['15']['inputs']['noise_seed']=p.seed;g['9']['inputs']['steps']=p.steps
    g['92']['inputs']['filename_prefix']='prism/'+job_id+'/video'
    if not p.generate_audio:g['91']['inputs'].pop('audio',None)
    cursor=0
    def load(kind,filename):
        nonlocal cursor
        id=str(200+cursor*2);cursor+=1
        g[id]={'class_type':{'image':'LoadImage','video':'LoadVideo','audio':'LoadAudio'}[kind],
               'inputs':{{'image':'image','video':'file','audio':'audio'}[kind]:filename}}
        return id
    if p.mode=='fl2va':
        for key,f in zip(('first_frame','last_frame'),uploaded):entry[key]=[load('image',f),0]
    elif p.mode=='ref2va':
        entry['ref_image_size']=p.ref_image_size
        files=iter(uploaded)
        for i in range(len(p.reference_media_ids)):entry[f'ref_images.ref_image_{i}']=[load('image',next(files)),0]
        for i,ref in enumerate(p.video_references):
            id=load('video',next(files));components=str(int(id)+1)
            g[components]={'class_type':'GetVideoComponents','inputs':{'video':[id,0]}}
            entry[f'ref_videos.ref_video_{i}']=[components,0]
            if ref.use_audio:entry[f'ref_video_audios.ref_video_audio_{i}']=[components,1]
        for i in range(len(p.reference_audio_media_ids)):entry[f'ref_audios.ref_audio_{i}']=[load('audio',next(files)),0]
    return g
