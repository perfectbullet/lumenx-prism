"""CPU-only deterministic time resampling, shared canvas and padded model input."""
from bisect import bisect_left
from fractions import Fraction
import json
import math
from pathlib import Path
import shutil
import subprocess
import time
from PIL import Image
from .model_configs import ConfigError
from .remake import PRESETS,model_frames,file_hash
from .h3_reference_media import INPUT_OPTIONS


def atomic(path,value):
    tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2));tmp.replace(path)

def ff(args):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y',*args],capture_output=True,stdin=subprocess.DEVNULL,check=True,timeout=300)
def inspect(path):
    streams=json.loads(subprocess.check_output(['ffprobe','-v','error',*INPUT_OPTIONS,'-show_streams','-of','json',str(path)],timeout=60))['streams']
    vs=[s for s in streams if s['codec_type']=='video']
    if len(vs)!=1:raise ConfigError('remake_single_video_stream_required',422)
    v=vs[0]
    data=json.loads(subprocess.check_output(['ffprobe','-v','error',*INPUT_OPTIONS,'-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time,duration_time,pkt_duration_time','-of','json',str(path)],timeout=60))['frames']
    times=[float(f['best_effort_timestamp_time']) for f in data]
    if not times or len(times)>2000 or any(not math.isfinite(t) for t in times) or any(b<=a for a,b in zip(times,times[1:])):raise ConfigError('remake_source_timeline_invalid',422)
    duration=float(data[-1].get('duration_time') or data[-1].get('pkt_duration_time') or 1/float(Fraction(v['avg_frame_rate'])))
    duration=times[-1]-times[0]+duration
    if not 0<duration<=14.3751:raise ConfigError('remake_source_too_long_split_first',422)
    n=math.ceil(duration*24-1e-4);model_frames(n)
    return {'source_frame_count':len(times),'source_fps':v['avg_frame_rate'],'source_timestamps':times,'source_duration_seconds':duration,
            'source_width':v['width'],'source_height':v['height'],'has_audio':any(s['codec_type']=='audio' for s in streams),'frame_count':n,'model_frames':model_frames(n),'fps':'24/1','duration_seconds':n/24}

def mapping(times,n):
    origin=times[0];relative=[t-origin for t in times];result=[]
    for i in range(n):
        target=i/24;j=bisect_left(relative,target);candidates=[k for k in (j-1,j) if 0<=k<len(times)];idx=min(candidates,key=lambda k:(abs(relative[k]-target),k))
        result.append({'frame':i,'source_frame':idx,'source_timestamp':times[idx],'normalized_timestamp':target})
    return result

def prepare(job,media,folder):
    started=time.monotonic();manifest_path=folder/'input-manifest.json'
    if manifest_path.exists():
        manifest=json.loads(manifest_path.read_text())
        if manifest.get('input_sha256')!=[r['sha256'] for r in job['reference_snapshot']]:raise ConfigError('remake_prepared_input_changed',409)
        for name,digest in manifest['files'].items():
            p=(folder/name).resolve()
            if not p.is_relative_to(folder.resolve()) or file_hash(p)!=digest:raise ConfigError('remake_prepared_checksum_mismatch',409)
        return manifest
    source,path=media.get(job['request']['source_video_media_id']);image,ipath=media.get(job['request']['stylized_first_frame_media_id'])
    if [file_hash(path),file_hash(ipath)]!=[r['sha256'] for r in job['reference_snapshot']]:raise ConfigError('media_hash_mismatch',409)
    spec=inspect(path);width,height=PRESETS[job['request']['preset']];scale=min(width/spec['source_width'],height/spec['source_height']);rw=max(2,int(spec['source_width']*scale)//2*2);rh=max(2,int(spec['source_height']*scale)//2*2)
    g={'width':width,'height':height,'resized_width':rw,'resized_height':rh,'left':(width-rw)//2,'top':(height-rh)//2};spec.update(width=width,height=height,geometry=g)
    native=folder/'native';seq=folder/'normalized-frames';padded=folder/'padded-frames'
    for d in (native,seq,padded):
        d.mkdir(exist_ok=True)
        # Recreating an incomplete CPU stage is safe; files are not model submissions.
        for p in d.glob('*.png'):p.unlink()
    vf=f"scale={rw}:{rh},pad={width}:{height}:{g['left']}:{g['top']}:color=black,setsar=1"
    ff([*INPUT_OPTIONS,'-i',str(path),'-map','0:v:0','-vf',vf,'-vsync','0','-frames:v','2001','-start_number','0',str(native/'%06d.png')])
    if len(list(native.glob('*.png')))!=spec['source_frame_count']:raise ConfigError('remake_source_decode_count_invalid',422)
    frames=mapping(spec['source_timestamps'],spec['frame_count'])
    for row in frames:shutil.copyfile(native/f"{row['source_frame']:06d}.png",seq/f"{row['frame']:06d}.png")
    for i in range(spec['model_frames']):shutil.copyfile(seq/f"{min(i,spec['frame_count']-1):06d}.png",padded/f'{i:06d}.png')
    canvas=Image.new('RGB',(width,height));canvas.paste(Image.open(ipath).convert('RGB').resize((rw,rh),Image.Resampling.LANCZOS),(g['left'],g['top']));canvas.save(folder/'reference.png')
    for d,name,count in [(seq,'normalized.mp4',spec['frame_count']),(padded,'padded-silent.mp4',spec['model_frames'])]:
        ff(['-framerate','24','-i',str(d/'%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(folder/name)])
    duration=spec['model_frames']/24;audio=spec['has_audio'] and job['request']['audio_mode']=='preserve_source'
    args=['-i',str(folder/'padded-silent.mp4')]
    if audio:args += [*INPUT_OPTIONS,'-i',str(path),'-map','0:v:0','-map','1:a:0','-af','apad']
    else:args += ['-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-map','0:v:0','-map','1:a:0']
    ff([*args,'-c:v','copy','-c:a','aac','-t',str(duration),'-movflags','+faststart',str(folder/'padded.mp4')])
    manifest={'version':'nearest-timeline-v1','input_sha256':[r['sha256'] for r in job['reference_snapshot']],'source_spec':spec,'frame_mapping':frames,
              'tail_padding':spec['model_frames']-spec['frame_count'],'model_audio':'source_with_silent_tail' if audio else 'temporary_silence','elapsed_seconds':round(time.monotonic()-started,3),
              'files':{name:file_hash(folder/name) for name in ('reference.png','normalized.mp4','padded.mp4')}}
    atomic(manifest_path,manifest);return manifest
