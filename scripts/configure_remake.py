"""Register Remake edit on the existing231 service without changing default bindings."""
import argparse,json
from pathlib import Path
import httpx
from dotenv import dotenv_values

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--api-url',default='http://127.0.0.1:17178');p.add_argument('--apply',action='store_true');a=p.parse_args()
    if not a.apply:print('Dry run: register premerged Remake edit INT8 on existing231:8188; H3 bindings stay unchanged. Use --apply.');return
    token=dotenv_values(Path(__file__).resolve().parents[1]/'.env').get('AI_SERVICE_API_KEY')
    with httpx.Client(base_url=a.api_url,trust_env=False,timeout=60,headers={'Authorization':'Bearer '+token} if token else {}) as c:
        def req(method,path,**kw):r=c.request(method,path,**kw);r.raise_for_status();return r.json()
        service=next(s for s in req('GET','/v1/comfyui-api-configs')['items'] if s['base_url'].rstrip('/')=='http://192.168.8.231:8188')
        if not service['enabled'] or service['resource_group']!='231-gpu0':raise RuntimeError('Inspect existing instance/GPU group before registering Remake')
        old=next((m for m in req('GET','/v1/model-configs',params={'limit':100})['items'] if m['model']=='viggle-remake-edit'),None)
        if old:
            if old['comfyui_api_config_id']!=service['id']:raise RuntimeError('Remake points to another instance')
            print(json.dumps({'id':old['id'],'created':False}));return
        model=req('POST','/v1/model-configs',json={'name':'Viggle Remake edit INT8 · 231','kind':'video','provider':'comfyui','protocol':'custom_http','model':'viggle-remake-edit','enabled':True,'comfyui_api_config_id':service['id'],
            'capabilities':['remake_video_generation'],'parameters':{'keyframe_until':.9,'generation_min_free_vram_mb':22000,'node_revision':'7e5be143702dd53b9154482de673b8519ed2d4d6'},
            'notes':'Single-window edit INT8, no additional LoRA; pins=0; six forwards;24fps;90..345 computed frames; original source audio restored after trim. VRAM gate is experimental, not a measured minimum.'})
        print(json.dumps({'id':model['id'],'created':True,'global_bindings_changed':False}))
if __name__=='__main__':main()
