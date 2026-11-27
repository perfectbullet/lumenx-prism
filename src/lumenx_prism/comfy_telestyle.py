"""TeleStyle transport shares Comfy protocol, never H3 model or memory policy."""
from pathlib import PurePosixPath
import httpx
from .comfy_images import ComfyImages
from .comfy_videos import ComfyVideos
from .style_transfer import StyleParameters, WORKFLOW
from .model_configs import ConfigError
import json

class ComfyTeleStyle(ComfyImages):
    def upload(self,media,reference):
        if reference['kind']=='image':return super().upload(media,reference)
        result=self.json('POST','/upload/image',files={'image':(reference['id']+'.mp4',media.read_verified(reference['id'],reference['sha256']),reference['mime_type'])},data={'type':'input','overwrite':'false','subfolder':'prism'})
        name=PurePosixPath(result.get('subfolder',''))/result['name']
        if name.is_absolute() or '..' in name.parts:raise ConfigError('comfy_media_invalid')
        return str(name)
    download=ComfyVideos.download
    def __init__(self,config):
        self.params=StyleParameters.model_validate(config['parameters'])
        self.http_timeout=config.get('_comfyui_runtime',{}).get('http_timeout_seconds',60)
        self.peer_api_keys={};self.optional_peer_base_urls=set()
        self.client=httpx.Client(base_url=config['base_url'],timeout=self.http_timeout,trust_env=False,follow_redirects=False,
            headers={'Authorization':'Bearer '+config['api_key']} if config.get('api_key') else {})
    def preflight(self):
        info=self.json('GET','/object_info')
        required={n['class_type'] for n in json.loads(WORKFLOW.read_text()).values()}
        if required-info.keys():raise ConfigError('comfy_nodes_missing',422)
    def idle(self):
        if not super().idle():return False
        from .gpu_cache import release_cache
        # Conservative admission policy for the current 24GB baseline, not a measured minimum.
        required=max(20000,self.params.min_free_vram_mb)*1024**2
        self.cache_admission=release_cache(self,required_bytes=required)
        self.memory_status={'available_bytes':self.cache_admission.get('after',{}).get('free_bytes'),'required_bytes':required,
                            'cleanup_status':self.cache_admission['status']}
        if self.cache_admission['status']!='stable_observed':
            raise ConfigError('style_memory_wait',503)
        return True

    def sample_resources(self):
        from .jobs import utcnow
        data=self.json('GET','/system_stats')
        devices=[d for d in data.get('devices',[]) if d.get('type')=='cuda']
        if not devices:return {}
        d=devices[0];total=d.get('vram_total');free=d.get('vram_free')
        return {'sampled_at':utcnow(),'gpu_used_bytes':total-free if isinstance(total,int) and isinstance(free,int) else None,
                'gpu_total_bytes':total,'torch_reserved_bytes':d.get('torch_vram_total')}
