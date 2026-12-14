"""Independent ID-V2V console and short, authenticated durable-task APIs."""
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Response
from .api import require_service_auth, get_jobs, get_model_configs, get_media, config_operation, console_page
from .idv2v import IDV2VJobs, PreparationRequest, GenerationRequest, ReviewRequest, PREPARATION, GENERATION, profiles

from .task_history import HistoryFilters, list_history, BulkDeleteRequest, delete_history

router=APIRouter()
def jobs_store(jobs=Depends(get_jobs)):return IDV2VJobs(jobs.collection.database)

@router.get('/tools/idv2v-video',include_in_schema=False)
def page():return console_page('idv2v-video.html')

@router.get('/tools/idv2v-mask-test',include_in_schema=False)
def mask_test_page():return console_page('idv2v-mask-test.html')


@router.get('/v1/idv2v/profiles',dependencies=[Depends(require_service_auth)])
def list_profiles(response:Response,configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:profiles(configs))

def submit_operation(payload,key,kind,jobs,configs,media,response):
    result=config_operation(lambda:jobs.submit_idv2v(payload,key,configs,media,kind))
    part='preparations' if kind==PREPARATION else 'jobs';response.headers['Location']=f'/v1/idv2v/{part}/'+result['id'];response.headers['Cache-Control']='no-store'
    return result

@router.post('/v1/idv2v/preparations',status_code=202,dependencies=[Depends(require_service_auth)])
def prepare(payload:PreparationRequest,response:Response,idempotency_key:str=Header(...,min_length=1,max_length=200),jobs=Depends(jobs_store),configs=Depends(get_model_configs),media=Depends(get_media)):
    return submit_operation(payload,idempotency_key,PREPARATION,jobs,configs,media,response)

@router.post('/v1/idv2v/jobs',status_code=202,dependencies=[Depends(require_service_auth)])
def generate(payload:GenerationRequest,response:Response,idempotency_key:str=Header(...,min_length=1,max_length=200),jobs=Depends(jobs_store),configs=Depends(get_model_configs),media=Depends(get_media)):
    return submit_operation(payload,idempotency_key,GENERATION,jobs,configs,media,response)

def listing(jobs,kind,limit,offset,source=None,case=None,plan=None,*,mask_tests_only=False):
    query={'type':kind}
    if mask_tests_only:
        query.update({'request.control_mode':'sam3_person','request.sam3_prompt':{'$type':'string'}})
    for k,v in [('request.source_video_media_id',source),('request.context.case_id',case),('request.context.style_plan_id',plan)]:
        if v:query[k]=str(v)
    return {'items':[jobs.detail(r['_id']) for r in jobs.collection.find(query).sort([('created_at',-1),('_id',-1)]).skip(offset).limit(limit)],'total':jobs.collection.count_documents(query),'limit':limit,'offset':offset}

@router.get('/v1/idv2v/preparations',dependencies=[Depends(require_service_auth)])
def preparations(response:Response,source_video_media_id:UUID|None=None,limit:int=Query(20,ge=1,le=50),offset:int=Query(0,ge=0,le=10000),mask_tests_only:bool=False,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:listing(jobs,PREPARATION,limit,offset,source_video_media_id,mask_tests_only=mask_tests_only))

@router.get('/v1/idv2v/jobs',dependencies=[Depends(require_service_auth)])
def jobs_list(response:Response,filters:HistoryFilters=Depends(),case_id:str|None=Query(None,max_length=120),style_plan_id:UUID|None=None,limit:int=Query(20,ge=1,le=50),offset:int=Query(0,ge=0,le=10000),jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:list_history(jobs,GENERATION,filters,limit,offset,{k:str(v) for k,v in [('request.context.case_id',case_id),('request.context.style_plan_id',style_plan_id)] if v}))

@router.post('/v1/idv2v/jobs/bulk-delete',dependencies=[Depends(require_service_auth)])
def bulk_delete(payload:BulkDeleteRequest,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:delete_history(jobs,GENERATION,payload))

@router.get('/v1/idv2v/preparations/{job_id}',dependencies=[Depends(require_service_auth)])
def preparation_detail(job_id:UUID,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.detail(job_id,PREPARATION))

@router.get('/v1/idv2v/jobs/{job_id}',dependencies=[Depends(require_service_auth)])
def detail(job_id:UUID,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.detail(job_id,GENERATION))

@router.put('/v1/idv2v/preparations/{job_id}/review',dependencies=[Depends(require_service_auth)])
def control_review(job_id:UUID,payload:ReviewRequest,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.review_control(job_id,payload))

@router.put('/v1/idv2v/jobs/{job_id}/review',dependencies=[Depends(require_service_auth)])
def review(job_id:UUID,payload:ReviewRequest,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.review(job_id,payload))

@router.post('/v1/idv2v/jobs/{job_id}/recover',dependencies=[Depends(require_service_auth)])
@router.post('/v1/idv2v/preparations/{job_id}/recover',dependencies=[Depends(require_service_auth)])
def recover(job_id:UUID,response:Response,jobs=Depends(jobs_store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.recover(job_id))
