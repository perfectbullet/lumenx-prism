"""Register ID-V2V on the existing 231 Comfy service; never change H3 bindings."""
import argparse
import json
from pathlib import Path
import httpx
from dotenv import dotenv_values


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--api-url',default='http://127.0.0.1:17178');p.add_argument('--apply',action='store_true');args=p.parse_args()
    if not args.apply:print('Dry run: reuse existing 231:8188 instance, same physical GPU group; register ID-V2V + existing SAM2.1 paths. --apply writes the model only.');return
    env=dotenv_values(Path(__file__).resolve().parents[1]/'.env');token=env.get('AI_SERVICE_API_KEY')
    with httpx.Client(base_url=args.api_url,trust_env=False,timeout=60,headers={'Authorization':'Bearer '+token} if token else {}) as c:
        def req(method,path,**kwargs):r=c.request(method,path,**kwargs);r.raise_for_status();return r.json()
        services=req('GET','/v1/comfyui-api-configs')['items'];service=next(s for s in services if s['base_url'].rstrip('/')=='http://192.168.8.231:8188')
        if service['resource_group']!='231-gpu0' or not service['enabled']:raise RuntimeError('Inspect the existing physical GPU configuration before registration')
        old=next((m for m in req('GET','/v1/model-configs',params={'limit':100})['items'] if m['model']=='id-v2v'),None)
        if old:
            if old['comfyui_api_config_id']!=service['id']:raise RuntimeError('ID-V2V points to another instance')
            print(json.dumps({'id':old['id'],'created':False}));return
        model=req('POST','/v1/model-configs',json={'name':'ID-V2V INT8 · 231','kind':'video','provider':'comfyui','protocol':'custom_http','model':'id-v2v','enabled':True,
            'comfyui_api_config_id':service['id'],'capabilities':['idv2v_control_preparation','idv2v_video_generation'],'parameters':{
            'sam_python':'/home/zenking/miniconda3/envs/idv2v/bin/python','sam_checkpoint':'/data/aigc/ID-V2V/checkpoints/VACE-Annotators/sam2/sam2.1_hiera_base_plus.pt',
            'sam_checkpoint_sha256':'a2345aede8715ab1d5d31b4a509fb160c5a4af1970f199d9054ccfb746c004c5','steps':30,'cfg':5,'shift':5},
            'notes':'普通INT8单镜头整体画风迁移；SAM2.1逐人框选；480x832 /832x480；17..240有效帧；后台81帧重叠窗口；效果待评审。'})
        print(json.dumps({'id':model['id'],'created':True,'global_bindings_changed':False}))
if __name__=='__main__':main()
