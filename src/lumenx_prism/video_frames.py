"""CPU-only exact frame extraction from original, Prism-owned video uploads."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from .h3_reference_media import INPUT_OPTIONS, LIMITS
from .jobs import utcnow
from .model_configs import ConfigError

MAX_SECONDS = 120

class FrameRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_media_id: UUID
    frame_index: int = Field(ge=0, le=20000, strict=True)


def upload_video(media, content, filename=None):
    if not content or len(content)>LIMITS['video']:
        raise ConfigError('media_size_invalid',413)
    media.root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(media.root).free<len(content)*2+256*1024*1024:
        raise ConfigError('media_disk_full',503)
    try:
        with tempfile.TemporaryDirectory(prefix='frame-upload-',dir=media.root) as tmp:
            source=Path(tmp)/'source';source.write_bytes(content)
            result=subprocess.run(['ffprobe','-v','error',*INPUT_OPTIONS,'-select_streams','v:0','-count_frames','-show_streams','-show_format','-of','json',str(source)],capture_output=True,check=True,timeout=120)
            probe=json.loads(result.stdout);stream=probe['streams'][0]
            duration=float(probe['format']['duration']);count=int(stream['nb_read_frames'])
            if not math.isfinite(duration) or not 0<duration<=MAX_SECONDS or not 0<count<=20000 or stream['width']*stream['height']>4096*4096:
                raise ConfigError('frame_video_limits_exceeded',422)
            fmt=probe['format']['format_name']
            if not any(name in fmt.split(',') for name in ['mov','mp4','matroska','webm']):
                raise ConfigError('frame_video_format_invalid',422)
            ext,mime=('webm','video/webm') if 'webm' in fmt else ('mp4','video/mp4')
            id=str(uuid4());relative=Path('inputs')/id/('source.'+ext)
            path=media.root/relative;path.parent.mkdir(parents=True);os.replace(source,path)
            row={'_id':id,'id':id,'kind':'video','mime_type':mime,'size_bytes':len(content),
                 'sha256':hashlib.sha256(content).hexdigest(),'relative_path':str(relative),'created_at':utcnow(),
                 'width':stream['width'],'height':stream['height'],'fps':stream['avg_frame_rate'],
                 'duration_seconds':duration,'frame_count':count,'frame_tool_original':True,
                 'original_filename':str(filename or '上传视频')[:200]}
            media.collection.insert_one(row)
            return media.public(row)|{'frame_count':count,'download_url':f'/v1/media/{id}/download'}
    except ConfigError:raise
    except (OSError,ValueError,KeyError,IndexError,subprocess.SubprocessError):
        raise ConfigError('frame_video_decode_failed',422) from None


def extract_frame(media, request):
    row,path=media.get(str(request.video_media_id))
    if row['kind']!='video':
        raise ConfigError('frame_tool_video_required',422)
    from .video_split import inspect
    count = row.get('frame_count')
    if count is None:
        count = inspect(media, row['id'])['frame_count']
    if request.frame_index>=count:
        raise ConfigError('frame_index_out_of_range',422)
    try:
        with tempfile.TemporaryDirectory(prefix='frame-extract-',dir=media.root) as tmp:
            output=Path(tmp)/'frame.png'
            # Decode by frame ordinal, never approximate seeking by average fps.
            result=subprocess.run(['ffmpeg','-nostdin','-v','info',*INPUT_OPTIONS,'-i',str(path),'-map','0:v:0','-vf',f'setpts=PTS-STARTPTS,select=eq(n\\,{request.frame_index}),showinfo','-frames:v','1',str(output)],capture_output=True,check=True,timeout=120)
            timestamp=re.search(rb'pts_time:([0-9.eE+\-]+)',result.stderr)
            if not timestamp or not output.is_file():raise ValueError('Frame unavailable')
            image=media.put(output.read_bytes())
            return image|{'video_media_id':row['id'],'frame_index':request.frame_index,
                          'timestamp_seconds':float(timestamp[1]),'download_url':f"/v1/media/{image['id']}/download"}
    except ConfigError:raise
    except (OSError,ValueError,subprocess.SubprocessError):
        raise ConfigError('frame_extraction_failed',422) from None
