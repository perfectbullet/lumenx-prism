"""ID-V2V-specific ComfyUI transport and window graph."""
import json
from pathlib import PurePosixPath
import httpx
from .comfy_images import ComfyImages
from .comfy_telestyle import ComfyTeleStyle
from .idv2v import Parameters, WORKFLOW
from .model_configs import ConfigError

class ComfyIDV2V(ComfyImages):
    def __init__(self,config):
        self.params=Parameters.model_validate(config['parameters'])
        self.http_timeout=config.get('_comfyui_runtime',{}).get('http_timeout_seconds',60)
        self.peer_api_keys=config.get('_comfyui_peer_auth',{});self.optional_peer_base_urls=set(config.get('_optional_peer_base_urls',[]))
        self.client=httpx.Client(base_url=config['base_url'],timeout=self.http_timeout,trust_env=False,follow_redirects=False,
            headers={'Authorization':'Bearer '+config['api_key']} if config.get('api_key') else {})
    def idle(self):
        if not super().idle():return False
        from .gpu_cache import release_cache
        required=self.params.min_free_vram_mb*1024**2
        self.cache_admission=release_cache(self,required_bytes=required)
        self.memory_status={'available_bytes':self.cache_admission.get('after',{}).get('free_bytes'),'required_bytes':required,
                            'cleanup_status':self.cache_admission['status']}
        if self.cache_admission['status']!='stable_observed':
            raise ConfigError('idv2v_memory_wait',503)
        return True
    sample_resources=ComfyTeleStyle.sample_resources
    def submit(self,workflow,token):
        try:return super().submit(workflow,token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (400,422):raise ConfigError('comfy_prompt_rejected',422) from None
            raise
    def preflight(self):
        info=self.json('GET','/object_info');graph=json.loads(WORKFLOW.read_text())
        if {n['class_type'] for n in graph.values()}-info.keys():raise ConfigError('comfy_nodes_missing',422)
        for node,field in [('1','unet_name'),('2','clip_name'),('5','vae_name'),('7','clip_name')]:
            options=info[graph[node]['class_type']]['input']['required'][field][0]
            if graph[node]['inputs'][field] not in options:raise ConfigError('comfy_model_missing',422)
    def upload_png(self,path,folder,name):
        result=self.json('POST','/upload/image',files={'image':(name,path.read_bytes(),'image/png')},data={'type':'input','overwrite':'true','subfolder':folder})
        received=PurePosixPath(result.get('subfolder',''))/result['name'];expected=PurePosixPath(folder)/name
        if received!=expected or received.is_absolute() or '..' in received.parts:raise ConfigError('comfy_upload_path_mismatch',502)
        return str(received)


def graph(job,window,start,reference,folder):
    g=json.loads(WORKFLOW.read_text());p=job['effective_parameters'];s=job['source_spec'];r=job['request']
    g['3']['inputs']['text']=r['prompt'];g['4']['inputs']['text']=r['negative_prompt']
    g['6']['inputs']['image']=start
    g['16']={'class_type':'LoadImage','inputs':{'image':reference}}
    g['9']['inputs']['ref_pad_image']=['16',0]
    for node in ('9','11'):g[node]['inputs'].update(width=s['width'],height=s['height'],length=window['model_frames'])
    g['10']['inputs'].update(folder=folder,count=window['model_frames'])
    g['12']['inputs']['shift']=p['shift']
    g['13']['inputs'].update(seed=r['seed'],steps=p['steps'],cfg=p['cfg'],sampler_name='euler',scheduler='simple')
    g['15']['inputs']['filename_prefix']=f"prism/idv2v/{job['_id']}/window{window['index']:02d}/generated"
    return g
