"""Public TeleStyle boundary. Proposed routes now have a single durable task source."""
from .api_contracts import contract
from typing import Literal
from uuid import UUID
from pathlib import Path
import tempfile
from fastapi import APIRouter, Depends, File, UploadFile, Response, Header, Query
from .api import require_service_auth, get_jobs, get_model_configs, get_media, config_operation, console_page
from .style_transfer import KIND, StyleJobs, StyleRequest, ReviewRequest, profiles, resolve, inspect_video
from .model_configs import ConfigError
from .comfy_telestyle import ComfyTeleStyle

from .task_history import HistoryFilters, list_history

router=APIRouter()

def cases(jobs=Depends(get_jobs)):return StyleJobs(jobs.collection.database)

@router.get('/tools/video-style-transfer',include_in_schema=False)
def page():return console_page('video-style-transfer.html')

@router.get('/v1/style-transfer/profiles',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/style-transfer/profiles'))
def list_profiles(response:Response,configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:profiles(configs))

@router.post('/v1/style-transfer/media',status_code=201,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/style-transfer/media'))
def upload(response:Response,kind:Literal['video','image'],file:UploadFile=File(...),media=Depends(get_media)):
    response.headers['Cache-Control']='no-store'
    content=file.file.read((128 if kind=='video' else 32)*1024**2+1)
    def operation():
        if len(content)>(128 if kind=='video' else 32)*1024**2:raise ConfigError('media_size_invalid',413)
        if kind=='image':return media.put(content)
        from .video_frames import upload_video
        with tempfile.TemporaryDirectory(prefix='style-inspect-') as tmp:
            p=Path(tmp)/'source.mp4';p.write_bytes(content);spec=inspect_video(p)
        row=upload_video(media,content,file.filename)
        media.collection.update_one({'_id':row['id']},{'$set':spec})
        return media.public(media.get(row['id'])[0])|{'frame_count':spec['frame_count']}
    return config_operation(operation)

@router.post('/v1/style-transfer/jobs',status_code=202,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/style-transfer/jobs'))
def submit(payload:StyleRequest,response:Response,idempotency_key:str=Header(...,min_length=1,max_length=200),
           jobs=Depends(cases),configs=Depends(get_model_configs),media=Depends(get_media)):
    result=config_operation(lambda:jobs.submit_style(payload,idempotency_key,configs,media))
    response.headers['Location']='/v1/style-transfer/jobs/'+result['id'];response.headers['Cache-Control']='no-store'
    return result

@router.get('/v1/style-transfer/jobs',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/style-transfer/jobs'))
def listing(response:Response,filters:HistoryFilters=Depends(),limit:int=Query(20,ge=1,le=50),offset:int=Query(0,ge=0,le=10000),jobs=Depends(cases)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:list_history(jobs,KIND,filters,limit,offset))

@router.get('/v1/style-transfer/jobs/{job_id}',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/style-transfer/jobs/{job_id}'))
def detail(job_id:UUID,response:Response,jobs=Depends(cases)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:jobs.detail(job_id))

@router.put('/v1/style-transfer/jobs/{job_id}/review',dependencies=[Depends(require_service_auth)], **contract('PUT', '/v1/style-transfer/jobs/{job_id}/review'))
def review(job_id:UUID,payload:ReviewRequest,response:Response,jobs=Depends(cases)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:jobs.review(job_id,payload))

@router.post('/v1/style-transfer/jobs/{job_id}/recover',dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/style-transfer/jobs/{job_id}/recover'))
def recover(job_id:UUID,response:Response,jobs=Depends(cases)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:jobs.recover(job_id))

@router.get('/v1/style-transfer/runtime',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/style-transfer/runtime'))
def runtime(response:Response,configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store'
    def operation():
        r=resolve(configs);group=r['parameters']['resource_group']
        circuit=configs.collection.database.ai_style_transfer_controls.find_one({'_id':group}) or {}
        return {'profile':r['parameters']['profile_id'],'resource_group':group,'circuit_open':bool(circuit.get('open')),
                'reason':circuit.get('reason'),'job_id':circuit.get('job_id')}
    return config_operation(operation)

@router.post('/v1/style-transfer/runtime/reset',dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/style-transfer/runtime/reset'))
def reset_runtime(response:Response,configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store'
    def operation():
        r=resolve(configs);group=r['parameters']['resource_group'];db=configs.collection.database
        from .image_jobs import ImageJobs
        from .jobs import utcnow
        token='maintenance:style-reset';resources=db.ai_resources
        from pymongo.errors import DuplicateKeyError
        try:resources.insert_one({'_id':group,'job_id':token,'created_at':utcnow()})
        except DuplicateKeyError:raise ConfigError('gpu_resource_busy_or_unresolved',409) from None
        adapter=ComfyTeleStyle(r)
        try:
            q=adapter.json('GET','/queue')
            if q.get('queue_running') or q.get('queue_pending'):raise ConfigError('comfy_queue_not_idle',409)
            db.ai_style_transfer_controls.update_one({'_id':group},{'$set':{'open':False}},upsert=True)
            return {'status':'reset','note':'已恢复该资源组准入；未重启服务或重跑失败任务。'}
        finally:
            adapter.close();resources.delete_one({'_id':group,'job_id':token})
    return config_operation(operation)
