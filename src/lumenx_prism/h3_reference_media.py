"""Validated, local-first audio/video reference uploads; CPU transcoding only."""
import hashlib,json,os,shutil,subprocess,tempfile
from pathlib import Path
from uuid import uuid4
from .jobs import utcnow
from .model_configs import ConfigError

LIMITS={'audio':32*1024*1024,'video':128*1024*1024}
INPUT_OPTIONS=['-protocol_whitelist','file,pipe','-format_whitelist','mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,flac,ogg']

def put_reference(media,content,kind,*,video_max_seconds=None):
    if kind not in LIMITS:raise ConfigError('h3_reference_kind_invalid',422)
    if not content or len(content)>LIMITS[kind]:raise ConfigError('media_size_invalid',413)
    media.root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(media.root).free<len(content)*3+256*1024*1024:raise ConfigError('media_disk_full',503)
    duration_limit=video_max_seconds if kind=='video' and video_max_seconds is not None else 15.05
    output_limit=video_max_seconds if kind=='video' and video_max_seconds is not None else 15
    processing_timeout=max(120,round(output_limit*4))
    id=str(uuid4());ext='mp4' if kind=='video' else 'wav'
    try:
        with tempfile.TemporaryDirectory(prefix='reference-',dir=media.root) as directory:
            directory=Path(directory);source=directory/'source';source.write_bytes(content)
            data=json.loads(subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',*INPUT_OPTIONS,str(source)],capture_output=True,check=True,timeout=20).stdout)
            streams=data['streams'];video=next((s for s in streams if s.get('codec_type')=='video'),None)
            audio=next((s for s in streams if s.get('codec_type')=='audio'),None)
            duration=float(data['format']['duration'])
            if not (.2 if kind=='audio' else 2)<=duration<=duration_limit:raise ConfigError('identity_video_duration_invalid' if video_max_seconds is not None else 'h3_reference_duration_invalid',422)
            if kind=='audio' and (not audio or video and not video.get('disposition',{}).get('attached_pic')):raise ConfigError('audio_file_invalid',422)
            if kind=='video' and (not video or video['width']*video['height']>4096*4096):raise ConfigError('video_file_invalid',422)
            output=directory/('reference.'+ext)
            cmd=['ffmpeg','-nostdin','-v','error',*INPUT_OPTIONS,'-i',str(source),'-t',str(min(duration,output_limit))]
            if kind=='audio':cmd+=['-map','0:a:0','-vn','-ac','2','-ar','32000','-c:a','pcm_s16le']
            else:cmd+=['-map','0:v:0','-map','0:a:0?','-vf',"scale=w='min(1344,iw)':h='min(1344,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,fps=24",'-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-ac','2','-ar','32000','-movflags','+faststart']
            subprocess.run(cmd+[str(output)],capture_output=True,check=True,timeout=processing_timeout)
            canonical=output.read_bytes()
            if len(canonical)>LIMITS[kind]:raise ConfigError('media_size_invalid',413)
            meta=json.loads(subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(output)],capture_output=True,check=True,timeout=20).stdout)
            v=next((s for s in meta['streams'] if s['codec_type']=='video'),{})
            relative=Path('inputs')/id/('reference.'+ext);dest=media.root/relative;dest.parent.mkdir(parents=True)
            os.replace(output,dest);shutil.copyfile(source,dest.parent/'source')
            row={'_id':id,'id':id,'kind':kind,'mime_type':'video/mp4' if kind=='video' else 'audio/wav',
                 'size_bytes':len(canonical),'sha256':hashlib.sha256(canonical).hexdigest(),'source_sha256':hashlib.sha256(content).hexdigest(),
                 'relative_path':str(relative),'source_relative_path':str(relative.parent/'source'),'created_at':utcnow(),
                 'width':v.get('width',0),'height':v.get('height',0),'fps':v.get('avg_frame_rate'),
                 'duration_seconds':float(meta['format']['duration']),'has_audio':any(s['codec_type']=='audio' for s in meta['streams'])}
            media.collection.insert_one(row)
            return media.public(row)|{'download_url':'/v1/media/'+id+'/download'}
    except ConfigError:raise
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):raise ConfigError('h3_reference_decode_failed',422) from None
