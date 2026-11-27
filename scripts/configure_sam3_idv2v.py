"""Register SAM3 service and a separate ID-V2V+SAM3 profile, preserving old jobs."""
from pathlib import Path
import json,httpx
from dotenv import dotenv_values
root=Path(__file__).resolve().parents[1];env=dotenv_values(root/'.env')
with httpx.Client(base_url='http://127.0.0.1:17178',trust_env=False,timeout=60,headers={'Authorization':'Bearer '+env['AI_SERVICE_API_KEY']} if env.get('AI_SERVICE_API_KEY') else {}) as c:
 def req(method,path,body=None):
  r=c.request(method,path,json=body);r.raise_for_status();return r.json()
 services=req('GET','/v1/comfyui-api-configs')['items']
 sam=next((s for s in services if s['base_url'].rstrip('/')=='http://192.168.8.231:8197'),None)
 if not sam:sam=req('POST','/v1/comfyui-api-configs',{'name':'231 SAM3 person','base_url':'http://192.168.8.231:8197','resource_group':'231-gpu0','min_free_vram_mb':18000,'memory_check_seconds':30,'queue_retry_seconds':5,'http_timeout_seconds':60,'poll_seconds':5,'execution_timeout_seconds':7200,'notes':'SAM3原生权重+PrismSAM3VideoTrack兼容节点；首帧自动person检测后跟踪；后续入画不自动补入。'})
 models=req('GET','/v1/model-configs?limit=100')['items']
 old=next(m for m in models if m['model']=='id-v2v' and not m['parameters'].get('sam3_api_config_id'))
 new=next((m for m in models if m['model']=='id-v2v' and m['parameters'].get('sam3_api_config_id')==sam['id']),None)
 if not new:
  params={**old['parameters'],'sam3_api_config_id':sam['id'],'sam3_checkpoint':'sam3/sam3.pt','sam3_checkpoint_sha256':'9999e2341ceef5e136daa386eecb55cb414446a00ac2b55eb2dfd2f7c3cf8c9e','sam_min_free_vram_mb':18000}
  new=req('POST','/v1/model-configs',{'name':'ID-V2V + SAM3 person · 231','kind':'video','provider':'comfyui','protocol':'custom_http','model':'id-v2v','enabled':True,'comfyui_api_config_id':old['comfyui_api_config_id'],'capabilities':['idv2v_control_preparation','idv2v_video_generation'],'parameters':params,'notes':'SAM3 person自动控制；无需人工确认后继续生成；预览及效果保持待评审。'})
 print(json.dumps({'sam3_service_id':sam['id'],'idv2v_sam3_model_id':new['id'],'old_profile_preserved':old['id']}))
