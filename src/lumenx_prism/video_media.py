"""Local video artifacts and preview assembly; never inference on this host."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from fractions import Fraction
from uuid import uuid4,uuid5,NAMESPACE_URL
from .jobs import utcnow
from .model_configs import ConfigError

MAX_VIDEO_BYTES=256*1024*1024

def probe(path,max_duration=180,*,include_frame_count=False):
    try:
        out=subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],
            capture_output=True,timeout=30,check=True)
        data=json.loads(out.stdout);video=next(s for s in data['streams'] if s['codec_type']=='video')
        audio=[s for s in data['streams'] if s['codec_type']=='audio']
        duration=float(data['format']['duration'])
        if not 0<duration<=max_duration or video['width']*video['height']>4096*4096: raise ValueError()
        frame_count=video.get('nb_frames','')
        return {'width':video['width'],'height':video['height'],'duration_seconds':duration,
                **({'frame_count':int(frame_count)} if include_frame_count and frame_count.isdecimal() else {}),
                'fps':video.get('avg_frame_rate'),'has_audio':bool(audio),'audio_channels':audio[0].get('channels') if audio else None}
    except (ValueError,KeyError,StopIteration,subprocess.SubprocessError):
        raise ConfigError('video_file_invalid',422) from None

def put_video(media,content,job_id,key='video',*,expected=None):
    if not content or len(content)>(1024*1024*1024 if key=='assembly' else MAX_VIDEO_BYTES): raise ConfigError('video_size_invalid',413)
    media.root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(media.root).free<len(content)*2+100*1024*1024: raise ConfigError('media_disk_full',503)
    digest=hashlib.sha256(content).hexdigest();id=str(uuid5(NAMESPACE_URL,f'prism:video:{job_id}:{key}:{digest}'))
    relative=Path('outputs')/id/'video.mp4';path=media.root/relative;path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(str(uuid4())+'.mp4')
    try:
        temp.write_bytes(content);metadata=probe(temp,max_duration=720 if key=='assembly' else 180,
                                                include_frame_count=expected is not None)
        if expected:
            width,height,fps,frames=expected
            if (metadata['width'],metadata['height'],metadata['fps'],metadata.get('frame_count'))!=(width,height,f'{fps}/1',frames):
                raise ConfigError('h3_output_spec_mismatch',502)
            if abs(metadata['duration_seconds']-frames/fps)>0.002:
                raise ConfigError('h3_output_spec_mismatch',502)
            metadata['duration_seconds']=frames/fps
        subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(temp),'-f','null','-'],check=True,capture_output=True,timeout=600 if key=='assembly' else 180)
        os.replace(temp,path)
    except subprocess.SubprocessError: raise ConfigError('video_decode_failed',502) from None
    finally: temp.unlink(missing_ok=True)
    row={'_id':id,'id':id,'kind':'video','mime_type':'video/mp4','size_bytes':len(content),'sha256':digest,
         'relative_path':str(relative),'job_id':job_id,'created_at':utcnow(),**metadata}
    media.collection.update_one({'_id':id},{'$setOnInsert':row},upsert=True)
    return {k:v for k,v in row.items() if k not in ('_id','relative_path')}|{'download_url':f'/v1/media/{id}/download'}


def retime_h3(content, native_frames, expected, root):
    """Resample the generated frames and keep any generated audio on the new timeline."""
    if not content or len(content)>MAX_VIDEO_BYTES:
        raise ConfigError('video_size_invalid',413)
    width,height,fps,frames=expected
    root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='h3-export-',dir=root) as directory:
        source=Path(directory)/'native.mp4'
        output=Path(directory)/'output.mp4'
        source.write_bytes(content)
        metadata=probe(source,include_frame_count=True)
        if (metadata.get('frame_count'),metadata['fps'])!=(native_frames,'24/1'):
            raise ConfigError('h3_native_spec_mismatch',502)
        filters=[]
        if frames==1:
            filters.append('trim=end_frame=1')
        elif frames<native_frames:
            ratio=f'({frames-1}/{native_frames-1})'
            filters.append(f"select='gt(floor((n+0.5)*{ratio}),floor((n-0.5)*{ratio}))'")
        if frames>native_frames:
            # Pad one frame before changing timestamps so the real last frame is emitted.
            filters.extend(['tpad=stop_mode=clone:stop=1',f'settb=1/{fps}',
                            f'setpts=round(N*{frames-1}/{native_frames-1})',f'fps={fps}:start_time=0',
                            f'trim=end_frame={frames}'])
        else:
            filters.extend([f'settb=1/{fps}','setpts=N'])
        filters.extend([f'scale={width}:{height}:flags=lanczos','setsar=1'])
        command=['ffmpeg','-nostdin','-v','error','-filter_threads','1','-i',str(source),
                 '-map','0:v:0','-vf',','.join(filters),'-r',str(fps),'-c:v','libx264',
                 '-preset','fast','-crf','16','-pix_fmt','yuv444p' if (width%2 or height%2) else 'yuv420p']
        if metadata['has_audio']:
            speed=Fraction(native_frames*fps,24*frames)
            audio=[]
            while speed>2:
                audio.append('atempo=2')
                speed/=2
            while speed<Fraction(1,2):
                audio.append('atempo=0.5')
                speed*=2
            audio.extend([f'atempo={float(speed):.12f}','apad',f'atrim=duration={frames/fps:.9f}'])
            command.extend(['-map','0:a:0','-af',','.join(audio),'-c:a','aac'])
        try:
            subprocess.run([*command,'-movflags','+faststart',str(output)],check=True,capture_output=True,timeout=180)
            if output.stat().st_size>MAX_VIDEO_BYTES:
                raise ConfigError('video_size_invalid',413)
            return output.read_bytes()
        except subprocess.SubprocessError:
            raise ConfigError('h3_output_resample_failed',502) from None

def assemble(media,refs,job_id):
    if not 2<=len(refs)<=36:raise ConfigError('assembly_clip_count_invalid',422)
    media.root.mkdir(parents=True,exist_ok=True)
    required=sum(r.get('size_bytes',MAX_VIDEO_BYTES) for r in refs)*4+512*1024*1024
    if shutil.disk_usage(media.root).free<required:raise ConfigError('media_disk_full',503)
    with tempfile.TemporaryDirectory(prefix='assemble-',dir=media.root) as directory:
        directory=Path(directory);clips=[]
        width=height=None
        for i,ref in enumerate(refs):
            row,path=media.get(ref['id'])
            if row['kind']!='video' or hashlib.sha256(path.read_bytes()).hexdigest()!=ref['sha256']:
                raise ConfigError('video_reference_changed',409)
            meta=probe(path)
            if not meta['has_audio']: raise ConfigError('video_audio_missing',422)
            if width is None: width,height=meta['width'],meta['height']
            output=directory/f'{i}.mp4'
            vf=f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(path),'-map','0:v:0','-map','0:a:0',
                '-vf',vf,'-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac',
                '-ar','48000','-ac','2',str(output)],check=True,capture_output=True,timeout=300)
            clips.append(output)
        listing=directory/'clips.txt';listing.write_text(''.join(f"file '{p.name}'\n" for p in clips))
        final=directory/'preview.mp4'
        subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-f','concat','-safe','1','-i',str(listing),
            '-c','copy','-movflags','+faststart',str(final)],check=True,capture_output=True,timeout=120)
        if final.stat().st_size>1024*1024*1024:raise ConfigError('video_size_invalid',413)
        return put_video(media,final.read_bytes(),job_id,'assembly')
