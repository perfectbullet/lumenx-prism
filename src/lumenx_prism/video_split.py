"""Durable CPU video inspection, scene proposals and frame-exact clip export.

The existing text worker consumes these jobs. No model/provider or GPU is used.
All boundaries are decoded frame ordinals, with an exclusive end.
"""
from bisect import bisect_left
from datetime import timedelta
from fractions import Fraction
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Annotated, Literal
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5
import zipfile

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .h3_reference_media import INPUT_OPTIONS
from .jobs import utcnow
from .model_configs import ConfigError

MAX_SECONDS = 720
MAX_FRAMES = 20000
logger = logging.getLogger(__name__)


class VideoToolRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_media_id: UUID
    action: Literal['inspect', 'detect', 'export']
    threshold: float = Field(default=.28, gt=0, le=1, allow_inf_nan=False)
    min_segment_seconds: float = Field(default=.3, ge=0, le=30, allow_inf_nan=False)
    cuts: list[Annotated[int, Field(strict=True)]] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def ordered_cuts(self):
        if self.cuts != sorted(set(self.cuts)) or any(n <= 0 or n >= MAX_FRAMES for n in self.cuts):
            raise ValueError('cuts must be unique, increasing, positive frame numbers')
        if self.action != 'export' and self.cuts:
            raise ValueError('cuts are only used for export')
        return self


class ContextRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_media_id: UUID
    frame_index: int = Field(ge=0, le=MAX_FRAMES, strict=True)
    radius: Literal[3, 12] = 3


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_media_id: UUID
    frames: list[Annotated[int, Field(strict=True)]] = Field(min_length=1, max_length=101)


def run(command, timeout=300):
    return subprocess.run(command, capture_output=True, check=True, timeout=timeout)


def source(media, media_id):
    row, path = media.get(str(media_id))
    if row['kind'] != 'video':
        raise ConfigError('video_media_required', 422)
    return row, path


def inspect(media, media_id):
    row, path = source(media, media_id)
    cache = media.collection.database.ai_video_tool_sources
    cached = cache.find_one({'_id': row['id'], 'sha256': row['sha256'],
                             'size_bytes': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns})
    if cached:
        return cached['info']
    if path.stat().st_size > 1024**3:
        raise ConfigError('video_tool_size_exceeded', 422)
    if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
        raise ConfigError('media_content_changed', 409)
    probe = json.loads(run(['ffprobe', '-v', 'error', *INPUT_OPTIONS, '-select_streams', 'v:0',
        '-show_frames', '-show_streams', '-show_format', '-show_entries',
        'frame=best_effort_timestamp,best_effort_timestamp_time,pkt_duration,pkt_duration_time:stream=width,height,avg_frame_rate,time_base,duration:format=duration',
        '-of', 'json', str(path)], 180).stdout)
    frames, stream = probe['frames'], probe['streams'][0]
    time_base = Fraction(stream['time_base'])
    pts = [float(int(f['best_effort_timestamp'])*time_base) for f in frames]
    if not pts or len(pts) > MAX_FRAMES or any(not math.isfinite(p) for p in pts) or any(b <= a for a,b in zip(pts, pts[1:])):
        raise ConfigError('video_timestamps_invalid', 422)
    delta = float(int(frames[-1].get('pkt_duration', 0))*time_base)
    if delta <= 0:
        delta = pts[-1] - pts[-2] if len(pts) > 1 else float(stream.get('duration', probe['format']['duration']))
    times = [p - pts[0] for p in pts] + [pts[-1] - pts[0] + delta]
    if not 0 < times[-1] <= MAX_SECONDS or stream['width'] * stream['height'] > 4096**2:
        raise ConfigError('video_tool_limits_exceeded', 422)
    audio = json.loads(run(['ffprobe', '-v', 'error', *INPUT_OPTIONS, '-select_streams', 'a:0',
        '-show_entries', 'stream=index,sample_rate,channels', '-of', 'json', str(path)], 30).stdout)['streams']
    info = {'id': row['id'], 'sha256': row['sha256'], 'width': stream['width'], 'height': stream['height'],
            'fps': stream['avg_frame_rate'], 'frame_count': len(pts), 'frame_times': times,
            'time_base': str(time_base),
            'first_pts': pts[0], 'duration_seconds': times[-1], 'has_audio': bool(audio),
            'audio_sample_rate':int(audio[0]['sample_rate']) if audio else None,
            'audio_channels':int(audio[0]['channels']) if audio else None,
            'download_url': f"/v1/media/{row['id']}/download"}
    cache.replace_one({'_id': row['id']}, {'_id': row['id'], 'sha256': row['sha256'],
        'size_bytes': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns, 'info': info}, upsert=True)
    return info


def segments(info, cuts):
    if any(n <= 0 or n >= info['frame_count'] for n in cuts) or cuts != sorted(set(cuts)):
        raise ConfigError('video_cut_out_of_range', 422)
    bounds = [0, *cuts, info['frame_count']]
    return [{'index': i+1, 'start_frame': a, 'end_frame': b, 'frame_count': b-a,
             'start_seconds': info['frame_times'][a], 'end_seconds': info['frame_times'][b],
             'duration_seconds': info['frame_times'][b]-info['frame_times'][a]}
            for i,(a,b) in enumerate(zip(bounds, bounds[1:]))]


def detect(media, request, info):
    _, path = source(media, request.video_media_id)
    # showinfo reports selected frame PTS; map to original decoded ordinals using
    # the real PTS table, never an average-fps multiplication (including VFR).
    output = run(['ffmpeg', '-nostdin', '-v', 'info', *INPUT_OPTIONS, '-i', str(path),
        '-map', '0:v:0', '-an', '-vf', f"setpts=PTS-STARTPTS,select='gt(scene,{request.threshold})',showinfo",
        '-vsync', 'vfr', '-f', 'null', '-'], 300)
    times = info['frame_times']
    proposals = []
    for value in re.findall(rb'pts_time:([0-9.eE+\-]+)', output.stderr):
        stamp = float(value)
        right = bisect_left(times[:-1], stamp)
        n = min((max(0,right-1), min(info['frame_count']-1,right)), key=lambda i: abs(times[i]-stamp))
        if 0 < n < info['frame_count'] and n not in proposals:
            proposals.append(n)
    cuts, rejected = [], []
    for n in sorted(proposals):
        if times[n]-times[cuts[-1] if cuts else 0] >= request.min_segment_seconds and times[-1]-times[n] >= request.min_segment_seconds:
            cuts.append(n)
        else:
            rejected.append(n)
    if len(cuts) > 100:
        raise ConfigError('video_too_many_cuts',422)
    return {'video': info, 'cuts': cuts, 'proposed_cuts': proposals, 'filtered_cuts': rejected,
            'segments': segments(info, cuts), 'threshold': request.threshold,
            'min_segment_seconds': request.min_segment_seconds}


def context(media, request):
    # Inspection runs asynchronously first; do not decode a long video in this
    # interactive thumbnail request merely to discover its frame bounds.
    row, path = source(media, request.video_media_id)
    cached = media.collection.database.ai_video_tool_sources.find_one({'_id': row['id'], 'sha256': row['sha256'],
        'size_bytes': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns})
    if not cached:
        raise ConfigError('video_inspection_required', 409)
    info = cached['info']; n = request.frame_index
    if n >= info['frame_count']:
        raise ConfigError('frame_index_out_of_range', 422)
    a,b = max(0,n-request.radius), min(info['frame_count'],n+request.radius)
    return {'frames': thumbnails(media, row, path, info, list(range(a,b))), 'frame_index': n}


def previews(media, request):
    row, path = source(media, request.video_media_id)
    cached = media.collection.database.ai_video_tool_sources.find_one({'_id':row['id'], 'sha256':row['sha256'],
        'size_bytes':path.stat().st_size, 'mtime_ns':path.stat().st_mtime_ns})
    if not cached:
        raise ConfigError('video_inspection_required',409)
    indices = sorted(set(request.frames))
    if any(n < 0 or n >= cached['info']['frame_count'] for n in indices):
        raise ConfigError('frame_index_out_of_range',422)
    return {'frames':thumbnails(media,row,path,cached['info'],indices)}


def thumbnails(media, row, path, info, indices):
    cached, missing = {}, []
    for index in indices:
        # Reuse immutable frame thumbnails instead of decoding again on each
        # one-frame adjustment or duplicate inspection.
        image = media.collection.find_one({'video_tool_source':row['id'],
            'video_tool_source_sha256':row['sha256'], 'video_tool_frame':index})
        if image and (media.root/image['relative_path']).is_file():
            cached[index] = image
        else:
            missing.append(index)
    if not missing:
        return [{'frame_index':index,'timestamp_seconds':info['frame_times'][index],
                 'download_url':f"/v1/media/{cached[index]['id']}/download"} for index in indices]
    with tempfile.TemporaryDirectory(prefix='video-context-', dir=media.root) as tmp:
        selection = '+'.join(f'eq(n,{n})' for n in missing)
        run(['ffmpeg', '-nostdin', '-v', 'error', *INPUT_OPTIONS, '-i', str(path), '-an', '-vf',
             f"select='{selection}',scale=240:-1", '-vsync', 'vfr',
             '-frames:v', str(len(missing)), str(Path(tmp)/'%03d.png')], 120)
        files = sorted(Path(tmp).glob('*.png'))
        if len(files) != len(missing):
            raise ConfigError('frame_extraction_failed',422)
        for index, file in zip(missing, files):
            image = media.put(file.read_bytes(), job_id=row['id'], artifact_key=f'context:{index}')
            media.collection.update_one({'_id':image['id']},{'$set':{
                'video_tool_source':row['id'],'video_tool_source_sha256':row['sha256'],'video_tool_frame':index}})
            cached[index] = image
    return [{'frame_index':index,'timestamp_seconds':info['frame_times'][index],
             'download_url':f"/v1/media/{cached[index]['id']}/download"} for index in indices]


def list_videos(media, q='', origin=None, limit=20, offset=0):
    pipeline = [{'$match': {'kind': 'video'}},
        {'$lookup': {'from': 'ai_jobs', 'localField': 'job_id', 'foreignField': '_id', 'as': 'origin_job'}},
        {'$addFields': {
            'source': {'$ifNull': ['$source_type', {'$ifNull': [{'$arrayElemAt': ['$origin_job.type', 0]}, 'upload']}]},
            'title': {'$ifNull': ['$display_name', {'$ifNull': [{'$arrayElemAt': ['$origin_job.request.name', 0]},
                        {'$ifNull': ['$original_filename', '视频素材']}]}]}}}]
    if origin:
        pipeline.append({'$match': {'source': origin}})
    if q:
        pipeline.append({'$match': {'$or': [{key: {'$regex': re.escape(q), '$options': 'i'}} for key in ('title','id','job_id')]}})
    pipeline += [{'$sort': {'created_at': -1, '_id': -1}}, {'$facet': {
        'items': [{'$skip': offset}, {'$limit': limit}, {'$project': {'_id':0, 'id':1,'title':1,'source':1,
            'job_id':1,'created_at':1,'width':1,'height':1,'duration_seconds':1,'fps':1,'has_audio':1}}],
        'counts': [{'$count': 'total'}]}}]
    result = list(media.collection.aggregate(pipeline))[0]
    total = result['counts'][0]['total'] if result['counts'] else 0
    return {'items': result['items'], 'total': total, 'has_more': offset+limit < total}


def save_file(media, file, job_id, name, kind, **metadata):
    # Stable per-job paths make CPU-only recovery safe, including after a crash.
    id = str(uuid5(NAMESPACE_URL, f'prism:video-tool:{job_id}:{name}'))
    relative = Path('outputs')/id/name
    dest = media.root/relative; dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    os.replace(file, dest)
    row = {'_id':id, 'id':id, 'kind':kind, 'relative_path':str(relative), 'sha256':digest,
           'mime_type':'video/mp4' if kind=='video' else 'application/zip', 'size_bytes':dest.stat().st_size,
           'created_at':utcnow(), 'job_id':job_id, 'source_type':'video_split', **metadata}
    media.collection.replace_one({'_id':id}, row, upsert=True)
    return {k:v for k,v in row.items() if k not in ('_id','relative_path')} | {'download_url':f'/v1/media/{id}/download'}


def export(media, request, info, job_id, progress):
    from .video_media import probe
    row, path = source(media, request.video_media_id)
    clips = segments(info, request.cuts)
    if shutil.disk_usage(media.root).free < max(row['size_bytes']*6, 512*1024**2):
        raise ConfigError('media_disk_full', 503)
    if info['width'] % 2 or info['height'] % 2:
        raise ConfigError('video_even_dimensions_required', 422)
    artifacts = []
    with tempfile.TemporaryDirectory(prefix='video-split-', dir=media.root) as tmp:
        tmp = Path(tmp); archive_path = tmp/'clips.zip'
        with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_STORED) as archive:
            for clip in clips:
                progress(f"exporting_{clip['index']}_of_{len(clips)}")
                name = f"clip_{clip['index']:03d}.mp4"; output = tmp/name
                vf = f"trim=start_frame={clip['start_frame']}:end_frame={clip['end_frame']},setpts=PTS-STARTPTS"
                time_base = Fraction(info.get('time_base','1/1000000'))
                last_ticks = max(1, round((info['frame_times'][clip['end_frame']]-info['frame_times'][clip['end_frame']-1])/time_base))
                last_rate = 1 / (last_ticks*time_base)
                cmd = ['ffmpeg','-nostdin','-v','error','-copyts',*INPUT_OPTIONS,'-i',str(path),'-map','0:v:0','-vf',vf,
                       '-c:v','libx264','-preset','fast','-crf','18','-pix_fmt','yuv420p','-vsync','vfr',
                       '-bf','0','-enc_time_base',str(time_base).replace('/',':'),
                       '-video_track_timescale',str(time_base.denominator), '-r',str(last_rate)]
                if info['has_audio']:
                    start = info['first_pts']+clip['start_seconds']; end = info['first_pts']+clip['end_seconds']
                    # Silence is also needed when the selected interval contains
                    # no source audio packets at all (apad alone cannot emit it).
                    rate = info.get('audio_sample_rate') or 48000
                    channels = info.get('audio_channels') or 2
                    af = (f'anullsrc=r={rate}:cl={channels}c,atrim=duration={clip["duration_seconds"]:.9f}[silence];'
                          f'[0:a:0]atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-({start:.9f})/TB,'
                          'aresample=async=1:first_pts=0[original];'
                          '[silence][original]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[audio_out]')
                    cmd += ['-filter_complex',af,'-map','[audio_out]','-c:a','aac']
                # Both filter outputs are already finite. An output -t can
                # prematurely stop AAC encoding with sparse VFR video packets.
                cmd += ['-movflags','+faststart',str(output)]
                run(cmd, 600)
                check = json.loads(run(['ffprobe','-v','error','-count_frames',
                    '-show_entries','stream=codec_type,nb_read_frames,duration,start_time','-of','json',str(output)],120).stdout)
                video = next(s for s in check['streams'] if s['codec_type']=='video')
                if int(video['nb_read_frames']) != clip['frame_count']:
                    raise ConfigError('video_split_frame_count_mismatch', 422)
                if abs(float(video['duration'])-clip['duration_seconds']) > max(.002,float(time_base)*2):
                    raise ConfigError('video_split_duration_mismatch',422)
                if info['has_audio']:
                    audio = next((s for s in check['streams'] if s['codec_type']=='audio'),None)
                    if not audio or abs(float(audio['duration'])-clip['duration_seconds']) > .03 or abs(float(audio.get('start_time',0))) > .03:
                        raise ConfigError('video_split_audio_mismatch',422)
                run(['ffmpeg','-nostdin','-v','error','-i',str(output),'-f','null','-'],180)
                meta = probe(output, max_duration=MAX_SECONDS)
                archive.write(output, name)
                artifact = save_file(media, output, job_id, name, 'video', **meta,
                    frame_count=clip['frame_count'], source_video_media_id=row['id'], source_sha256=row['sha256'],
                    display_name=name, clip=clip)
                artifacts.append(artifact)
            manifest = {'source_video_media_id':row['id'], 'source_sha256':row['sha256'],
                        'frame_count':info['frame_count'], 'cuts':request.cuts, 'segments':clips,
                        'artifacts':artifacts, 'end_frame_exclusive':True}
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2, default=str))
        progress('saving_archive')
        bundle = save_file(media, archive_path, job_id, 'clips.zip', 'archive')
    return {'video':info, 'cuts':request.cuts, 'segments':clips, 'artifacts':artifacts, 'archive':bundle}


class VideoToolJobs:
    def __init__(self, media):
        self.media = media
        self.collection = media.collection.database.ai_video_tool_jobs

    @staticmethod
    def public(row):
        return {k:v for k,v in row.items() if k not in ('_id','claim_token','lease_until')}

    def submit(self, request, key):
        row, _ = source(self.media, request.video_media_id)
        body = request.model_dump(mode='json')
        digest = hashlib.sha256(json.dumps([body,row['sha256']],sort_keys=True).encode()).hexdigest()
        id = str(uuid5(NAMESPACE_URL, 'prism:video-tool-key:'+key))
        try:
            self.collection.update_one({'_id':id}, {'$setOnInsert': {
                '_id':id, 'id':id,'status':'queued','phase':'queued','created_at':utcnow(),
                'request':body,'source_sha256':row['sha256'],'fingerprint':digest}}, upsert=True)
        except DuplicateKeyError:
            pass  # Concurrent request with the same key; compare its fingerprint below.
        saved = self.collection.find_one({'_id':id})
        if saved['fingerprint'] != digest:
            raise ConfigError('idempotency_conflict',409)
        return self.public(saved)

    def get(self, id):
        row = self.collection.find_one({'_id':str(id)})
        if not row:
            raise ConfigError('video_tool_job_not_found',404)
        return self.public(row)

    def run_once(self):
        now = utcnow(); token = str(uuid4())
        self.collection.create_index([('status',1),('created_at',1)])
        row = self.collection.find_one_and_update({'$or':[{'status':'queued'},
            {'status':'running','lease_until':{'$lte':now}}]},
            {'$set':{'status':'running','phase':'inspecting','claim_token':token,
                     'lease_until':now+timedelta(seconds=60)}},
            sort=[('created_at',1),('_id',1)], return_document=ReturnDocument.AFTER)
        if not row:
            return False
        done, lost = threading.Event(), threading.Event()
        owner = {'_id':row['_id'],'status':'running','claim_token':token}

        def progress(phase):
            updated = self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},
                {'$set':{'phase':phase,'lease_until':utcnow()+timedelta(seconds=60)}})
            if not updated.matched_count:
                lost.set()
                raise ConfigError('video_tool_lease_lost',409)

        def heartbeat():
            while not done.wait(15):
                try:
                    update = self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}},
                        {'$set':{'lease_until':utcnow()+timedelta(seconds=60)}})
                    if not update.matched_count:
                        lost.set(); return
                except Exception:
                    lost.set(); return

        thread = threading.Thread(target=heartbeat, daemon=True); thread.start()
        result, error = None, None
        try:
            request = VideoToolRequest(**row['request'])
            original, _ = source(self.media, request.video_media_id)
            if original['sha256'] != row['source_sha256']:
                raise ConfigError('media_content_changed',409)
            info = inspect(self.media, request.video_media_id)
            if request.action == 'inspect':
                result = {'video':info}
            elif request.action == 'detect':
                progress('detecting_scenes'); result = detect(self.media,request,info)
            else:
                result = export(self.media,request,info,row['id'],progress)
        except ConfigError as exc:
            error = exc.code
        except Exception:
            logger.exception('Video tool processing failed: job=%s',row['id'])
            error = 'video_tool_processing_failed'
        finally:
            try:
                if not lost.is_set():
                    self.collection.update_one({**owner,'lease_until':{'$gt':utcnow()}}, {'$set':{
                        'status':'failed' if error else 'succeeded','phase':'failed' if error else 'finished',
                        'error_code':error,'result':result,'finished_at':utcnow(),'lease_until':None}})
            finally:
                done.set(); thread.join()
        return True
