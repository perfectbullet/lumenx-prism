"""SAM2.1 automatic control subprocess, based on ID-V2V sam2_preprocess.py.

Area selection is NOT semantic person detection; preview must be inspected. Executed only by Prism's durable video worker.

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


def cleanup(mask):
    """ID-V2V Secret Panda recipe: fill holes, close 10px, bridge 15px, fill."""
    import numpy as np
    from scipy import ndimage
    result=ndimage.binary_fill_holes(mask)
    for size in (10,15):
        kernel=np.ones((size,size),dtype=bool)
        result=ndimage.binary_erosion(ndimage.binary_dilation(result,structure=kernel),structure=kernel)
    return ndimage.binary_fill_holes(result)


def select_masks(candidates,shape,req):
    """Match the example's area filter, top-N, per-region and union cleanup.

    Candidates are generic regions. Their IDs are frame-local, not identities.
    """
    import numpy as np
    area=shape[0]*shape[1];kept=[]
    for item in candidates:
        mask=np.asarray(item['segmentation'],dtype=bool)
        if mask.shape!=tuple(shape):raise ValueError('automatic_mask_shape_invalid')
        pixels=int(mask.sum())
        if req['min_area_ratio']<=pixels/area<=req['max_area_ratio']:kept.append((pixels,mask))
    kept.sort(key=lambda item:item[0],reverse=True)
    union=np.zeros(shape,dtype=bool);selected=[]
    for pixels,mask in kept[:req['top_n']]:
        union |= cleanup(mask);selected.append({'area':pixels,'area_ratio':pixels/area})
    return cleanup(union),selected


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
        from sam2.build_sam import build_sam2
        from sam2.automatic_mask_generator import SAM2AutomaticMaskGenerator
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
        generator=SAM2AutomaticMaskGenerator(build_sam2(req['sam_config'],str(checkpoint)))
        coverage=[];selections=[]
        with torch.inference_mode(),torch.autocast('cuda',dtype=torch.bfloat16):
            for i,path in enumerate(paths):
                rgb=np.array(Image.open(path).convert('RGB'))
                # Segment the actual image, excluding artificial letterbox padding.
                crop=rgb[g['top']:g['top']+g['resized_height'],g['left']:g['left']+g['resized_width']]
                mask,selected=select_masks(generator.generate(crop),crop.shape[:2],req)
                ratio=float(mask.mean())
                if ratio<.0005 or ratio>.995:raise ValueError(f'abnormal_mask_frame_{i}')
                full=np.zeros((g['height'],g['width']),dtype=bool)
                full[g['top']:g['top']+g['resized_height'],g['left']:g['left']+g['resized_width']]=mask
                coverage.append({'frame':i,'coverage':ratio})
                selections.append({'frame':i,'regions':selected})
                Image.fromarray(np.where(full[:,:,None],rgb,128).astype(np.uint8)).save(control/f'{i:06d}.png')
        if len(coverage)!=count or len(list(control.glob('*.png')))!=count:raise ValueError('tracking_incomplete')
        for directory,name in ((frames,'normalized.mp4'),(control,'control.mp4')):
            command(['ffmpeg','-nostdin','-v','error','-y','-framerate',str(fps),'-i',str(directory/'%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(folder/name)])
        manifest={'schema_version':1,'source_sha256':req['source_sha256'],'fingerprint':req['fingerprint'],'geometry':g,
                  'source_timestamps':times,'source_fps':video['avg_frame_rate'],'fps':f'{fps}/1','frame_count':count,'duration_seconds':count/fps,
                  'width':g['width'],'height':g['height'],'has_audio':any(s['codec_type']=='audio' for s in probe['streams']),
                  'timeline':'Explicit CFR conversion using fps filter; source timestamps retained; no playback speed reinterpretation',
                  'boxes':[],'control_mode':'sam2_auto','selection':{'algorithm':'sam2.1-automatic-area-topn-cleanup-v1','semantic_person_detection':False,'min_area_ratio':req['min_area_ratio'],'max_area_ratio':req['max_area_ratio'],'top_n':req['top_n'],'frames':selections},'coverage':coverage,'sam_checkpoint_sha256':req['sam_checkpoint_sha256'],
                  'files':{str(p.relative_to(folder)):sha(p) for p in [*paths,*sorted(control.glob('*.png')),folder/'normalized.mp4',folder/'control.mp4']}}
        atomic(folder/'manifest.json',manifest)
        status.update(state='completed',finished_at=time.time(),manifest_sha256=sha(folder/'manifest.json'));atomic(receipt,status)
    except Exception as exc:
        status.update(state='failed',finished_at=time.time(),error=f'{type(exc).__name__}: {exc}'[:1200]);atomic(receipt,status)
        raise

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--folder',type=Path,required=True);run(parser.parse_args().folder.resolve())
