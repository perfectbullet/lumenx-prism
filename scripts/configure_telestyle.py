"""Register the tested TeleStyle instance/profile through Prism APIs; no global binding changes."""
import argparse,json,os
from pathlib import Path
import httpx
from dotenv import dotenv_values

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--api-url',default='http://127.0.0.1:17178');parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if not args.apply:print('Use --apply to register201 GPU0 / telestyle-video-s12-baseline-v1; existing H3 bindings remain unchanged.');return
    env=dotenv_values(Path(__file__).resolve().parents[1]/'.env');token=os.getenv('AI_SERVICE_API_KEY') or env.get('AI_SERVICE_API_KEY')
    with httpx.Client(base_url=args.api_url,trust_env=False,timeout=60,headers={'Authorization':'Bearer '+token} if token else {}) as client:
        def request(method,path,**kw):
            r=client.request(method,path,**kw);r.raise_for_status();return r.json()
        services=request('GET','/v1/comfyui-api-configs')['items'];url='http://192.168.100.201:8188'
        service=next((r for r in services if r['base_url'].rstrip('/')==url),None)
        if not service:service=request('POST','/v1/comfyui-api-configs',json=dict(name='201 TeleStyle Video',base_url=url,resource_group='201-gpu0',enabled=True,peer_ids=[],optional_peer_ids=[],min_free_vram_mb=0,memory_check_seconds=30,queue_retry_seconds=5,http_timeout_seconds=60,poll_seconds=3,execution_timeout_seconds=1800,notes='Single-GPU TeleStyle service; no calibrated minimum VRAM threshold yet.'))
        if service['resource_group']!='201-gpu0':raise RuntimeError('Existing instance has a different physical GPU group; inspect it before registration')
        models=request('GET','/v1/model-configs',params={'limit':100})['items'];profile='telestyle-video-s12-baseline-v1'
        model=next((r for r in models if r['model']=='telestyle-video' and r.get('parameters',{}).get('profile_id')==profile),None)
        if not model:model=request('POST','/v1/model-configs',json=dict(name='TeleStyle Video S12 baseline',kind='video',provider='comfyui',protocol='custom_http',model='telestyle-video',comfyui_api_config_id=service['id'],enabled=True,capabilities=['video_style_transfer'],parameters={'profile_id':profile,'workflow':'telestyle-video-v1','steps':12,'cfg':1,'scheduler':'DPM++','fast_mode':True,'enable_tiling':True},notes='480x832 /24fps /17..116frames integration profile. Source video and aligned stylized first frame are required; no automatic first-frame generation.'))
        if model.get('comfyui_api_config_id')!=service['id']:raise RuntimeError('Existing profile points to a different service')
        print(json.dumps({'comfyui_api_config_id':service['id'],'model_config_id':model['id'],'profile_id':profile,'global_bindings_changed':False}))
if __name__=='__main__':main()
