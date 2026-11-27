"""Fixed SAM2 subprocess entry. Executed only by Prism's durable video worker.

Its flock and atomic receipt fence worker restarts. No network or client commands.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024**2),b''):h.update(block)
    return h.hexdigest()
def atomic(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2));tmp.replace(path)
def start_ticks(pid):
    try:return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]
    except (OSError,IndexError):return None
def command(args):subprocess.run(args,check=True,timeout=600,stdin=subprocess.DEVNULL)


def run(folder):
    receipt=folder/'receipt.json';lock=open(folder/'process.lock','a+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:return
    if receipt.exists() and json.loads(receipt.read_text()).get('state') in ('completed','failed'):return
    status={'state':'running','pid':os.getpid(),'start_ticks':start_ticks(os.getpid()),'started_at':time.time()}
    atomic(receipt,status)
    try:
        import numpy as np
        import torch
        from PIL import Image
        from sam2.build_sam import build_sam2_video_predictor
        req=json.loads((folder/'input.json').read_text());source=Path(req['source_path']);checkpoint=Path(req['sam_checkpoint'])
        if sha(source)!=req['source_sha256'] or sha(checkpoint)!=req['sam_checkpoint_sha256']:raise ValueError('input_checksum_mismatch')
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_frames','-show_entries','stream=codec_type,width,height,avg_frame_rate:frame=media_type,best_effort_timestamp_time','-of','json',str(source)],timeout=60))
        video=next(v for v in probe['streams'] if v['codec_type']=='video')
        times=[float(v['best_effort_timestamp_time']) for v in probe['frames'] if v.get('media_type')=='video']
        if not times or video['width']*video['height']>4096**2 or times[-1]-times[0]>10.1:raise ValueError('source_spec_invalid')
        if any(b<=a for a,b in zip(times,times[1:])):raise ValueError('nonmonotonic_timestamps')
        g=req['geometry'];fps=req['target_fps'];frames=folder/'source_frames';tracking=folder/'tracking';control=folder/'control'
        for p in (frames,tracking,control):p.mkdir(exist_ok=True)
        vf=f"fps={fps},scale={g['resized_width']}:{g['resized_height']},pad={g['width']}:{g['height']}:{g['left']}:{g['top']}:color=black,setsar=1"
        command(['ffmpeg','-nostdin','-v','error','-y','-i',str(source),'-vf',vf,'-frames:v','241','-start_number','0',str(frames/'%06d.png')])
        paths=sorted(frames.glob('*.png'));count=len(paths)
        if not 17<=count<=240:raise ValueError('normalized_frame_count_must_be_17_to_240')
        for i,p in enumerate(paths):Image.open(p).convert('RGB').save(tracking/f'{i:06d}.jpg',quality=95)
        predictor=build_sam2_video_predictor(req['sam_config'],str(checkpoint))
        coverage=[]
        with torch.inference_mode(),torch.autocast('cuda',dtype=torch.bfloat16):
            state=predictor.init_state(video_path=str(tracking),offload_video_to_cpu=True,offload_state_to_cpu=True)
            for index,b in enumerate(req['boxes'],1):
                box=np.array([b['x1']*g['resized_width']+g['left'],b['y1']*g['resized_height']+g['top'],b['x2']*g['resized_width']+g['left'],b['y2']*g['resized_height']+g['top']],dtype=np.float32)
                predictor.add_new_points_or_box(inference_state=state,frame_idx=0,obj_id=index,box=box)
            for i,ids,logits in predictor.propagate_in_video(state):
                mask=(logits>0).cpu().numpy().reshape(len(ids),g['height'],g['width']).any(axis=0)
                # Padding is never a tracked subject.
                valid=np.zeros_like(mask);valid[g['top']:g['top']+g['resized_height'],g['left']:g['left']+g['resized_width']]=True;mask &= valid
                ratio=float(mask.sum()/(g['resized_width']*g['resized_height']))
                if ratio<.0005 or ratio>.995:raise ValueError(f'abnormal_mask_frame_{i}')
                coverage.append({'frame':int(i),'coverage':ratio})
                rgb=np.array(Image.open(paths[i]).convert('RGB'));Image.fromarray(np.where(mask[:,:,None],rgb,128).astype(np.uint8)).save(control/f'{i:06d}.png')
        if len(coverage)!=count or len(list(control.glob('*.png')))!=count:raise ValueError('tracking_incomplete')
        for directory,name in ((frames,'normalized.mp4'),(control,'control.mp4')):
            command(['ffmpeg','-nostdin','-v','error','-y','-framerate',str(fps),'-i',str(directory/'%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(folder/name)])
        manifest={'schema_version':1,'source_sha256':req['source_sha256'],'fingerprint':req['fingerprint'],'geometry':g,
                  'source_timestamps':times,'source_fps':video['avg_frame_rate'],'fps':f'{fps}/1','frame_count':count,'duration_seconds':count/fps,
                  'width':g['width'],'height':g['height'],'has_audio':any(s['codec_type']=='audio' for s in probe['streams']),
                  'timeline':'Explicit CFR conversion using fps filter; source timestamps retained; no playback speed reinterpretation',
                  'boxes':req['boxes'],'coverage':coverage,'sam_checkpoint_sha256':req['sam_checkpoint_sha256'],
                  'files':{str(p.relative_to(folder)):sha(p) for p in [*paths,*sorted(control.glob('*.png')),folder/'normalized.mp4',folder/'control.mp4']}}
        atomic(folder/'manifest.json',manifest)
        status.update(state='completed',finished_at=time.time(),manifest_sha256=sha(folder/'manifest.json'));atomic(receipt,status)
    except Exception as exc:
        status.update(state='failed',finished_at=time.time(),error=f'{type(exc).__name__}: {exc}'[:1200]);atomic(receipt,status)
        raise

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--folder',type=Path,required=True);run(parser.parse_args().folder.resolve())
