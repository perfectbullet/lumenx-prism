"""SAM3 ComfyUI subprocess entry, preserving native prompt IDs and control artifacts. Executed only by Prism's durable video worker.

Its flock and atomic receipt fence worker restarts. No network or client commands.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


SAM3_MASK_TEST_MAX_SECONDS = 30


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



MASK_CLEANUP = {'algorithm': 'secret_panda', 'close_kernel': 10, 'bridge_distance': 15,
                'scale': 'source', 'scope': 'per_tracked_object', 'preserve_foreground': True}


def sam3_object_limit(prompt):
    # Match ComfyUI SAM3's comma-separated concepts and :N per-concept counts.
    parts = [part.strip() for part in prompt.replace('(', '').replace(')', '').split(',') if part.strip()]
    if not parts:
        raise ValueError('请输入至少一个 SAM3 分割目标')
    total = 0
    for part in parts:
        if ':' not in part:
            total += 1
            continue
        concept, count = part.rsplit(':', 1)
        if not concept.strip() or not re.fullmatch(r'[0-9]+', count.strip()) or not 1 <= int(count) <= 8:
            raise ValueError('每个 SAM3 目标的数量必须为 1～8，例如 face:2')
        total += int(count)
    if total > 8:
        raise ValueError('SAM3 跟踪最多支持 8 个目标，各类别数量之和不能超过 8')
    return total


def clean_subject_mask(mask, geometry):
    # Match ID-V2V's secret_panda.py at its native-source kernel scale. Exclude letterboxing and keep any existing edge foreground.
    import numpy as np
    from PIL import Image
    from scipy import ndimage

    top, left = geometry['top'], geometry['left']
    width, height = geometry['resized_width'], geometry['resized_height']
    region = np.s_[top:top+height, left:left+width]
    original = mask[region]
    native_size = (geometry['source_width'], geometry['source_height'])
    nearest = Image.Resampling.NEAREST
    native = np.asarray(Image.fromarray(original).resize(native_size, nearest))
    cleaned = ndimage.binary_fill_holes(native)
    for size in (MASK_CLEANUP['close_kernel'], MASK_CLEANUP['bridge_distance']):
        cleaned = ndimage.binary_closing(cleaned, structure=np.ones((size, size), dtype=bool))
    cleaned = ndimage.binary_fill_holes(cleaned)
    resized = np.asarray(Image.fromarray(cleaned).resize((width, height), nearest))
    result = np.zeros_like(mask)
    result[region] = original | resized
    return result


def remote_masks(folder,req,paths):
    import urllib.request
    import urllib.parse
    import uuid
    import numpy as np
    from PIL import Image
    base=req['sam3_base_url'].rstrip('/')
    headers={'Authorization':'Bearer '+req['sam3_api_key']} if req.get('sam3_api_key') else {}
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def call(path,data=None):
        h={**headers,**({'Content-Type':'application/json'} if data is not None else {})}
        request=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers=h)
        with opener.open(request,timeout=60) as response:return json.load(response)
    def node(kind,**inputs):return {'class_type':kind,'inputs':inputs}
    prompt=req.get('sam3_prompt','person:8')
    cleanup=req.get('sam3_mask_cleanup',False)
    if cleanup:
        if req.get('sam3_legacy_export'):
            suffix=prompt.rpartition(':')[2]
            object_limit=int(suffix) if ':' in prompt and suffix.isdecimal() else 8
        else:
            object_limit=sam3_object_limit(prompt)
        exports=[(str(22+3*index),f'object-{index}') for index in range(object_limit)]
    else:
        exports=[('10','mask')]
    state_file=folder/'sam3-execution.json'
    if state_file.exists():
        execution=json.loads(state_file.read_text())
        if not execution.get('prompt_id'):raise ValueError('sam3_submission_outcome_unknown_do_not_resubmit')
    else:
        video=folder/'sam3-input.mp4'
        command(['ffmpeg','-nostdin','-v','error','-y','-framerate',str(req['target_fps']),'-i',str(folder/'source_frames/%06d.png'),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p',str(video)])
        boundary=uuid.uuid4().hex;name='prism-sam3-'+folder.name+'.mp4'
        body=(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: video/mp4\r\n\r\n'.encode()+video.read_bytes()+f'\r\n--{boundary}--\r\n'.encode())
        request=urllib.request.Request(base+'/upload/image',data=body,headers={**headers,'Content-Type':'multipart/form-data; boundary='+boundary})
        with opener.open(request,timeout=90) as response:uploaded=json.load(response)
        filename=str(Path(uploaded.get('subfolder',''))/uploaded['name'])
        graph={'1':node('CheckpointLoaderSimple',ckpt_name=req['sam3_checkpoint']),
               '2':node('LoadVideo',file=filename),'3':node('GetVideoComponents',video=['2',0]),
               '4':node('CLIPTextEncode',clip=['1',1],text=req.get('sam3_prompt','person:8')),
               '5':node('ImageFromBatch',image=['3',0],batch_index=0,length=1),
               '6':node('SAM3_Detect',model=['1',0],image=['5',0],conditioning=['4',0],threshold=.5,refine_iterations=2,individual_masks=True),
               '7':node('PrismSAM3VideoTrack',model=['1',0],images=['3',0],initial_mask=['6',0],detection_threshold=.5,max_objects=8,detect_interval=1),
               '8':node('SAM3_TrackToMask',track_data=['7',0],object_indices=''),
               '9':node('MaskToImage',mask=['8',0]),
               '10':node('SaveImage',images=['9',0],filename_prefix='prism/sam3/'+folder.name+'/mask')}
        if cleanup:
            # Use the same video tracking pass, then export each track independently.
            for index,(save_id,name) in enumerate(exports):
                mask_id,image_id=str(20+3*index),str(21+3*index)
                graph[mask_id]=node('SAM3_TrackToMask',track_data=['7',0],object_indices=str(index))
                graph[image_id]=node('MaskToImage',mask=[mask_id,0])
                graph[save_id]=node('SaveImage',images=[image_id,0],filename_prefix=f'prism/sam3/{folder.name}/{name}')
            for node_id in ('8','9','10'):
                del graph[node_id]
        atomic(folder/'sam3-workflow.json',graph)
        execution={'submission_id':'prism-sam3-'+folder.name,'state':'submitting'};atomic(state_file,execution)
        result=call('/prompt',{'prompt':graph,'client_id':execution['submission_id'],'extra_data':{'prism_submission_id':execution['submission_id']}})
        execution.update(prompt_id=result['prompt_id'],state='submitted');atomic(state_file,execution)
    deadline=time.monotonic()+req.get('timeout_seconds',7200)
    while time.monotonic()<deadline:
        history=call('/history/'+execution['prompt_id']).get(execution['prompt_id'])
        if history and (history.get('status',{}).get('completed') or history.get('status',{}).get('status_str')=='error'):break
        time.sleep(5)
    else:raise ValueError('sam3_execution_timeout')
    atomic(folder/'sam3-history.json',history)
    if history['status'].get('status_str')!='success':raise ValueError('sam3_execution_failed_see_history')
    outputs=history.get('outputs',{})
    streams=[outputs.get(node_id,{}).get('images',[]) for node_id,_ in exports]
    if any(len(images)!=len(paths) for images in streams):raise ValueError('sam3_frame_count_mismatch')
    execution.update(state='completed');atomic(state_file,execution)

    from concurrent.futures import ThreadPoolExecutor
    from io import BytesIO

    def download(item):
        if item.get('type')!='output' or item.get('subfolder')!='prism/sam3/'+folder.name:raise ValueError('sam3_output_location_invalid')
        request=urllib.request.Request(base+'/view?'+urllib.parse.urlencode({k:item[k] for k in ('filename','subfolder','type')}),headers=headers)
        with opener.open(request,timeout=60) as response:content=response.read()
        mask=np.array(Image.open(BytesIO(content)).convert('L'))>127
        if mask.shape!=(req['geometry']['height'],req['geometry']['width']):raise ValueError('sam3_mask_size_mismatch')
        return mask

    with ThreadPoolExecutor(max_workers=min(4,len(streams))) as pool:
        for i,items in enumerate(zip(*streams)):
            yield i,list(pool.map(download,items))


def run(folder):
    receipt=folder/'receipt.json';lock=open(folder/'process.lock','a+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:return
    if receipt.exists() and json.loads(receipt.read_text()).get('state') in ('completed','failed'):return
    status={'state':'running','pid':os.getpid(),'start_ticks':start_ticks(os.getpid()),'started_at':time.time()}
    atomic(receipt,status)
    try:
        import numpy as np
        from PIL import Image
        req=json.loads((folder/'input.json').read_text());source=Path(req['source_path']);checkpoint=Path(req['sam_checkpoint'])
        if sha(source)!=req['source_sha256']:raise ValueError('input_checksum_mismatch')
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_frames','-show_entries','stream=codec_type,width,height,avg_frame_rate:frame=media_type,best_effort_timestamp_time','-of','json',str(source)],timeout=60))
        video=next(v for v in probe['streams'] if v['codec_type']=='video')
        times=[float(v['best_effort_timestamp_time']) for v in probe['frames'] if v.get('media_type')=='video']
        export_mask='sam3_prompt' in req
        fps=req['target_fps']
        max_seconds=SAM3_MASK_TEST_MAX_SECONDS if export_mask else 10.1
        max_frames=SAM3_MASK_TEST_MAX_SECONDS*fps if export_mask else 240
        if not times or video['width']*video['height']>4096**2 or times[-1]-times[0]>max_seconds:raise ValueError('source_spec_invalid')
        if any(b<=a for a,b in zip(times,times[1:])):raise ValueError('nonmonotonic_timestamps')
        g=req['geometry'];frames=folder/'source_frames';tracking=folder/'tracking';control=folder/'control'
        for p in (frames,tracking,control):p.mkdir(exist_ok=True)
        vf=f"fps={fps},scale={g['resized_width']}:{g['resized_height']},pad={g['width']}:{g['height']}:{g['left']}:{g['top']}:color=black,setsar=1"
        command(['ffmpeg','-nostdin','-v','error','-y','-i',str(source),'-vf',vf,'-frames:v',str(max_frames+1),'-start_number','0',str(frames/'%06d.png')])
        paths=sorted(frames.glob('*.png'));count=len(paths)
        if not 17<=count<=max_frames:raise ValueError(f'normalized_frame_count_must_be_17_to_{max_frames}')
        coverage=[]
        cleanup=req.get('sam3_mask_cleanup',False)
        valid=np.zeros((g['height'],g['width']),dtype=bool)
        valid[g['top']:g['top']+g['resized_height'],g['left']:g['left']+g['resized_width']]=True
        valid_area=g['resized_width']*g['resized_height']
        for i,instances in remote_masks(folder,req,paths):
            instances=[instance & valid for instance in instances]
            raw=np.logical_or.reduce(instances)
            raw_ratio=float(raw.sum()/valid_area)
            if raw_ratio<.0005 or raw_ratio>.995:raise ValueError(f'abnormal_mask_frame_{i}')
            mask=raw.copy()
            if cleanup:
                for instance in instances:
                    if instance.any():
                        mask |= clean_subject_mask(instance,g)
            ratio=float(mask.sum()/valid_area)
            coverage.append({'frame':int(i),'coverage':ratio,**({'raw_coverage':raw_ratio} if cleanup else {})})
            if export_mask:
                Image.fromarray(mask.astype(np.uint8)*255).save(tracking/f'{i:06d}.png')
            rgb=np.array(Image.open(paths[i]).convert('RGB'));Image.fromarray(np.where(mask[:,:,None],rgb,128).astype(np.uint8)).save(control/f'{i:06d}.png')
        if len(coverage)!=count or len(list(control.glob('*.png')))!=count:raise ValueError('tracking_incomplete')
        exports=[(frames,'normalized.mp4'),(control,'control.mp4')]
        if export_mask:
            exports.append((tracking,'mask.mp4'))
        for directory,name in exports:
            command(['ffmpeg','-nostdin','-v','error','-y','-framerate',str(fps),'-i',str(directory/'%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(folder/name)])
        manifest={'schema_version':1,'source_sha256':req['source_sha256'],'fingerprint':req['fingerprint'],'geometry':g,
                  'source_timestamps':times,'source_fps':video['avg_frame_rate'],'fps':f'{fps}/1','frame_count':count,'duration_seconds':count/fps,
                  'width':g['width'],'height':g['height'],'has_audio':any(s['codec_type']=='audio' for s in probe['streams']),
                  'timeline':'Explicit CFR conversion using fps filter; source timestamps retained; no playback speed reinterpretation',
                  'boxes':[],'control_mode':'sam3_person','selection':{'semantic_person_detection':True,'prompt':req.get('sam3_prompt','person:8'),'native_execution':json.loads((folder/'sam3-execution.json').read_text())},'coverage':coverage,'sam_checkpoint_sha256':req['sam_checkpoint_sha256'],
                  'files':{str(p.relative_to(folder)):sha(p) for p in [*paths,*sorted(control.glob('*.png')),*(folder/name for _,name in exports)]}}
        if cleanup:
            manifest['selection']['mask_cleanup']=MASK_CLEANUP
        atomic(folder/'manifest.json',manifest)
        status.update(state='completed',finished_at=time.time(),manifest_sha256=sha(folder/'manifest.json'));atomic(receipt,status)
    except Exception as exc:
        status.update(state='failed',finished_at=time.time(),error=f'{type(exc).__name__}: {exc}'[:1200]);atomic(receipt,status)
        raise

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--folder',type=Path,required=True);run(parser.parse_args().folder.resolve())
