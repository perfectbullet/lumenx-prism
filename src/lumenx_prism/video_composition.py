"""CPU-only, durable composition of an ordered list of Prism-owned videos."""
from datetime import timedelta
from fractions import Fraction
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from pydantic import BaseModel, ConfigDict, Field, model_validator
from fastapi.encoders import jsonable_encoder
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from .jobs import utcnow
from .model_configs import ConfigError
from .video_split import inspect
from .video_media import probe
from .h3_reference_media import INPUT_OPTIONS

log = logging.getLogger(__name__)
MAX_BYTES = 1024**3

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

class Clip(Strict):
    media_id: UUID

class Audio(Strict):
    mode: Literal['source_track', 'clip_tracks', 'mute']
    source_video_media_id: UUID | None = None

    @model_validator(mode='after')
    def source_required(self):
        if (self.mode == 'source_track') != (self.source_video_media_id is not None):
            raise ValueError('source_video_media_id is required only for source_track')
        return self

class CompositionRequest(Strict):
    name: str = Field(default='视频合成', min_length=1, max_length=150)
    clips: list[Clip] = Field(min_length=1, max_length=36)
    audio: Audio
    context: dict[str, str] = Field(default_factory=dict, max_length=12)


def checked(media, media_id):
    info = inspect(media, media_id)
    if Fraction(info['fps']) != 24 or any(abs(t-i/24) > .0001 for i,t in enumerate(info['frame_times'])):
        raise ConfigError('composition_cfr24_required',422)
    if info['width'] % 2 or info['height'] % 2:
        raise ConfigError('composition_even_dimensions_required',422)
    return info


def preflight(media, request):
    infos = [checked(media, c.media_id) for c in request.clips]
    if len({(i['width'],i['height']) for i in infos}) != 1:
        raise ConfigError('composition_dimensions_mismatch',422)
    frames = sum(i['frame_count'] for i in infos)
    if frames/24 > 720:
        raise ConfigError('composition_duration_exceeded',422)
    source = None
    if request.audio.mode == 'source_track':
        source = inspect(media, request.audio.source_video_media_id)
        if not source['has_audio']:
            raise ConfigError('composition_source_audio_missing',422)
        if abs(source['duration_seconds']-frames/24) > 1/24 + .0001:
            raise ConfigError('composition_source_duration_mismatch',422)
        source_path=media.get(str(request.audio.source_video_media_id))[1]
        audio_data=json.loads(subprocess.check_output(['ffprobe','-v','error',*INPUT_OPTIONS,'-select_streams','a:0',
            '-show_entries','stream=start_time,duration','-of','json',str(source_path)],timeout=30))['streams'][0]
        start=float(audio_data.get('start_time',source['first_pts']))
        length=float(audio_data.get('duration',source['duration_seconds']))
        if abs(start-source['first_pts'])>1/24 or abs(start+length-source['first_pts']-frames/24)>1/24:
            raise ConfigError('composition_source_audio_timing_mismatch',422)
    return infos, source


def run(cmd):
    subprocess.run(cmd,check=True,capture_output=True,timeout=900)


def publish(media, path, job_id, role, metadata=None):
    content=path.read_bytes()
    if len(content)>MAX_BYTES:raise ConfigError('composition_output_too_large',413)
    digest=hashlib.sha256(content).hexdigest()
    id=str(uuid5(NAMESPACE_URL,f'prism:composition:{job_id}:{role}:{digest}'))
    relative=Path('outputs')/id/path.name;target=media.root/relative;target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_name(str(uuid4())+'.tmp')
    try:temporary.write_bytes(content);os.replace(temporary,target)
    finally:temporary.unlink(missing_ok=True)
    row=dict(_id=id,id=id,kind='video' if role=='composed_video' else 'document',
             mime_type='video/mp4' if role=='composed_video' else 'application/json',
             sha256=digest,size_bytes=len(content),relative_path=str(relative),job_id=job_id,
             created_at=utcnow(),**(metadata or {}))
    media.collection.update_one({'_id':id},{'$setOnInsert':row},upsert=True)
    return media.public(row)|{'role':role,'download_url':f'/v1/media/{id}/download'}


def compose(media, job, progress):
    started=time.monotonic()
    request=CompositionRequest.model_validate(job['request'])
    for ref in job['input_snapshot']:
        row,path=media.get(ref['id'])
        if hashlib.sha256(path.read_bytes()).hexdigest()!=ref['sha256']:
            raise ConfigError('media_content_changed',409)
    infos,source=preflight(media,request)
    total=sum(i['frame_count'] for i in infos);duration=total/24
    media.root.mkdir(parents=True,exist_ok=True)
    required=sum(r['size_bytes'] for r in job['input_snapshot'])*4+512*1024**2
    if shutil.disk_usage(media.root).free<required:raise ConfigError('media_disk_full',503)
    ff=['ffmpeg','-nostdin','-v','error','-y']
    encode=['-c:v','libx264','-threads','2','-preset','fast','-crf','20','-pix_fmt','yuv420p']
    with tempfile.TemporaryDirectory(prefix='composition-',dir=media.root) as folder:
        folder=Path(folder);files=[]
        for n,(clip,info) in enumerate(zip(request.clips,infos)):
            progress('encoding')
            path=media.get(str(clip.media_id))[1];out=folder/f'clip-{n}.mp4'
            cmd=ff+[*INPUT_OPTIONS,'-i',str(path)]
            if request.audio.mode=='clip_tracks':
                wav=folder/f'audio-{n}.wav';samples=info['frame_count']*2000
                if info['has_audio']:
                    af=f'asetpts=PTS-({info["first_pts"]})/TB,aresample=48000:async=1:first_pts=0,apad,atrim=end_sample={samples}'
                    run(ff+[*INPUT_OPTIONS,'-i',str(path),'-map','0:a:0','-af',af,'-c:a','pcm_s16le','-ar','48000','-ac','2',str(wav)])
                else:
                    run(ff+['-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-af',f'atrim=end_sample={samples}',
                            '-c:a','pcm_s16le','-ar','48000','-ac','2',str(wav)])
            cmd+=['-an']
            cmd+=['-map','0:v:0','-vf','setpts=PTS-STARTPTS,setsar=1','-r','24',*encode,str(out)]
            run(cmd)
            data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-select_streams','v:0','-show_entries','stream=nb_read_frames','-of','json',str(out)],timeout=60))
            if int(data['streams'][0]['nb_read_frames'])!=info['frame_count']:
                raise ConfigError('composition_frame_count_mismatch',502)
            files.append(out)
        progress('concatenating');listing=folder/'clips.txt';listing.write_text(''.join(f"file '{f.name}'\nduration {i['frame_count']/24:.9f}\n" for f,i in zip(files,infos)))
        joined=folder/'joined.mp4'
        run(ff+['-f','concat','-safe','1','-i',str(listing),'-c','copy','-movflags','+faststart',str(joined)])
        final=folder/'composed.mp4'
        if request.audio.mode=='source_track':
            progress('muxing');original=media.get(str(request.audio.source_video_media_id))[1]
            af=f'[1:a:0]asetpts=PTS-({source["first_pts"]})/TB,aresample=48000:async=1:first_pts=0,apad,atrim=duration={duration:.9f}[a]'
            run(ff+[*INPUT_OPTIONS,'-i',str(joined),*INPUT_OPTIONS,'-i',str(original),'-filter_complex',af,'-map','0:v:0','-map','[a]',
                    '-c:v','copy','-c:a','aac','-ar','48000','-ac','2','-movflags','+faststart',str(final)])
        elif request.audio.mode=='clip_tracks':
            progress('muxing');audio_listing=folder/'audio.txt'
            audio_listing.write_text(''.join(f"file 'audio-{n}.wav'\n" for n in range(len(infos))))
            run(ff+[*INPUT_OPTIONS,'-i',str(joined),'-f','concat','-safe','1','-i',str(audio_listing),
                    '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-ar','48000','-ac','2',
                    '-movflags','+faststart',str(final)])
        else:os.replace(joined,final)
        progress('checking')
        data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-of','json',str(final)],timeout=120))
        v=next(s for s in data['streams'] if s['codec_type']=='video');audios=[s for s in data['streams'] if s['codec_type']=='audio']
        if (int(v['nb_read_frames']),Fraction(v['avg_frame_rate']),v['width'],v['height'])!=(total,Fraction(24),infos[0]['width'],infos[0]['height']) or abs(float(v['duration'])-duration)>.002:
            log.error('Composition output mismatch expected_frames=%s expected_duration=%s video=%s',total,duration,v)
            raise ConfigError('composition_output_spec_invalid',502)
        if bool(audios)!=(request.audio.mode!='mute') or any(abs(float(a.get('duration',0))-duration)>1/24 or abs(float(a.get('start_time',0)))>1/24 for a in audios):
            raise ConfigError('composition_output_audio_invalid',502)
        run(ff[:-1]+[*INPUT_OPTIONS,'-i',str(final),'-f','null','-'])
        progress('publishing')
        video=publish(media,final,job['id'],'composed_video',probe(final,max_duration=720))
        report={'job_id':job['id'],'profile':'strict_concat_v1','technical_status':'passed','request':job['request'],
                'input_snapshot':job['input_snapshot'],'clips':[{'id':i['id'],'sha256':i['sha256'],'frame_count':i['frame_count']} for i in infos],
                'frame_count':total,'duration_seconds':duration,'fps':'24/1','width':v['width'],'height':v['height'],
                'audio_mode':request.audio.mode,'audio_tolerance_seconds':1/24,
                'processing_seconds':round(time.monotonic()-started,3),
                'ffmpeg_version':subprocess.check_output(['ffmpeg','-version'],text=True).splitlines()[0]}
        report_path=folder/'report.json';report_path.write_text(json.dumps(jsonable_encoder(report),ensure_ascii=False,indent=2))
        progress('publishing');artifact=publish(media,report_path,job['id'],'report')
        return {'artifacts':[video,artifact],'review_required':True}


class CompositionJobs:
    def __init__(self,media):
        self.media=media;self.collection=media.collection.database.ai_video_composition_jobs

    @staticmethod
    def public(row):return {k:v for k,v in row.items() if k not in ('_id','claim_token','lease_until','completed_result')}

    def get(self,id):
        row=self.collection.find_one({'_id':str(id)})
        if not row:raise ConfigError('composition_job_not_found',404)
        return self.public(row)

    def submit(self,request,key):
        body=request.model_dump(mode='json');digest=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
        id=str(uuid5(NAMESPACE_URL,'prism:composition-key:'+key))
        old=self.collection.find_one({'_id':id})
        if old:
            if old['fingerprint']!=digest:raise ConfigError('idempotency_conflict',409)
            return self.public(old)
        preflight(self.media,request)
        ids=[c.media_id for c in request.clips]
        if request.audio.source_video_media_id:ids.append(request.audio.source_video_media_id)
        refs=self.media.snapshot(ids)
        try:self.collection.update_one({'_id':id},{'$setOnInsert':dict(_id=id,id=id,type='video_composition',name=request.name,
            request=body,input_snapshot=refs,fingerprint=digest,status='queued',phase='queued',result=None,error_code=None,created_at=utcnow())},upsert=True)
        except DuplicateKeyError:pass
        saved=self.collection.find_one({'_id':id})
        if saved['fingerprint']!=digest:raise ConfigError('idempotency_conflict',409)
        return self.public(saved)

    def run_once(self):
        self.collection.create_index([('status',1),('created_at',1)])
        token=str(uuid4());now=utcnow()
        row=self.collection.find_one_and_update({'$or':[{'status':'queued'},{'status':'running','lease_until':{'$lte':now}}]},
            {'$set':{'status':'running','phase':'validating','claim_token':token,'lease_until':now+timedelta(seconds=60)}},
            sort=[('created_at',1),('_id',1)],return_document=ReturnDocument.AFTER)
        if not row:return False
        owner={'_id':row['_id'],'claim_token':token,'status':'running'};done=threading.Event();lost=threading.Event()
        def progress(phase):
            if lost.is_set():raise ConfigError('composition_lease_lost',409)
            r=self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},{'$set':{'phase':phase,'lease_until':utcnow()+timedelta(seconds=60)}})
            if not r.matched_count:lost.set();raise ConfigError('composition_lease_lost',409)
        def heartbeat():
            while not done.wait(15):
                try:
                    r=self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},{'$set':{'lease_until':utcnow()+timedelta(seconds=60)}})
                    if not r.matched_count:lost.set();return
                except Exception:lost.set();return
        thread=threading.Thread(target=heartbeat,daemon=True);thread.start();error=None;result=None
        log.info('VIDEO_COMPOSITION_STARTED job=%s',row['id'])
        try:
            result=row.get('completed_result') or compose(self.media,row,progress)
            progress('saving')
            self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},{'$set':{'completed_result':result}})
        except ConfigError as exc:error=exc.code
        except Exception:
            log.exception('Composition failed job=%s',row['id']);error='composition_processing_failed'
        finally:
            try:
                if not lost.is_set():
                    self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},{'$set':{'status':'failed' if error else 'succeeded',
                        'phase':'failed' if error else 'finished','result':result,'error_code':error,'finished_at':utcnow(),'lease_until':None}})
                    log.info('VIDEO_COMPOSITION_%s job=%s', 'FAILED' if error else 'COMPLETE',row['id'])
            finally:done.set();thread.join()
        return True
