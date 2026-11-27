"""Pinned premerged edit graph with Remake conditioning/noise and six forwards."""
import json
from pathlib import PurePosixPath
import httpx
from .comfy_images import ComfyImages
from .comfy_videos import ComfyVideos
from .remake import Parameters,WORKFLOW
from .model_configs import ConfigError

class ComfyRemake(ComfyImages):
    def __init__(self,config):
        self.params=Parameters.model_validate(config['parameters']);self.http_timeout=config.get('_comfyui_runtime',{}).get('http_timeout_seconds',60)
        self.optional_peer_base_urls=set(config.get('_optional_peer_base_urls',[]));self.peer_api_keys=config.get('_comfyui_peer_auth',{})
        self.client=httpx.Client(base_url=config['base_url'],timeout=self.http_timeout,trust_env=False,follow_redirects=False,headers={'Authorization':'Bearer '+config['api_key']} if config.get('api_key') else {})
    download=ComfyVideos.download
    def sample_resources(self):
        from .jobs import utcnow
        data=self.json('GET','/system_stats');devices=[d for d in data.get('devices',[]) if d.get('type')=='cuda']
        if not devices:return {}
        d=devices[0];total=d.get('vram_total');free=d.get('vram_free');system=data.get('system',{})
        return {'sampled_at':utcnow(),'gpu_used_bytes':total-free if isinstance(total,int) and isinstance(free,int) else None,'gpu_total_bytes':total,
            'torch_reserved_bytes':d.get('torch_vram_total'),'device':{k:d.get(k) for k in ('name','index','type')},
            'runtime':{k:system.get(k) for k in ('comfyui_version','pytorch_version','python_version')}}
    def idle(self):
        if not super().idle():return False
        from .gpu_cache import release_cache
        required=self.params.generation_min_free_vram_mb*1024**2
        self.cache_admission=release_cache(self,required_bytes=required)
        self.memory_status={'required_bytes':required,'available_bytes':self.cache_admission.get('after',{}).get('free_bytes'),
                            'cleanup_status':self.cache_admission['status']}
        if self.cache_admission['status']!='stable_observed':raise ConfigError('remake_memory_wait',503)
        return True
    def preflight(self):
        info=self.json('GET','/object_info');g=json.loads(WORKFLOW.read_text())
        if {n['class_type'] for n in g.values()}-info.keys():raise ConfigError('comfy_nodes_missing',422)
        for node,key in [('1','unet_name'),('4','clip_name'),('5','vae_name'),('6','vae_name')]:
            schema=info[g[node]['class_type']]['input']['required'][key]
            options=schema[0] if isinstance(schema[0],list) else schema[1].get('options',[])
            if g[node]['inputs'][key] not in options:raise ConfigError('comfy_model_missing',422,{'loader':g[node]['class_type'],'file':g[node]['inputs'][key]})
        return {'node_schema_sha256':__import__('hashlib').sha256(json.dumps({k:info[k] for k in ('RemakeConditioning','RemakeNoise','RemakeKeyframeUntil')},sort_keys=True).encode()).hexdigest()}
    def upload_file(self,path,folder):
        r=self.json('POST','/upload/image',files={'image':(path.name,path.read_bytes(),'image/png' if path.suffix=='.png' else 'video/mp4')},data={'subfolder':folder,'type':'input','overwrite':'true'})
        target=PurePosixPath(r.get('subfolder',''))/r['name']
        if target!=PurePosixPath(folder)/path.name or target.is_absolute() or '..' in target.parts:raise ConfigError('comfy_upload_path_mismatch',502)
        return str(target)
    def submit(self,g,token):
        try:return super().submit(g,token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (400,422):raise ConfigError('comfy_prompt_rejected',422) from None
            raise

def graph(job,video,reference):
    g=json.loads(WORKFLOW.read_text());g['7']['inputs']['file']=video;g['9']['inputs']['image']=reference
    g['11']['inputs'].update(prompt=job['effective_prompt'],pins='0',frames=job['source_spec']['model_frames'],short_edge=480)
    g['3']['inputs']['keyframe_until']=.9;g['12']['inputs']['seed']=job['request']['seed'];g['20']['inputs']['filename_prefix']=f"prism/remake/{job['_id']}/raw"
    return g
