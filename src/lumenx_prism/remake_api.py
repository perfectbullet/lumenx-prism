"""Independent Remake console and durable-task API."""
from uuid import UUID
from fastapi import APIRouter,Depends,Header,Query,Response
from .api import require_service_auth,get_jobs,get_model_configs,get_media,config_operation,console_page
from .remake import KIND,RemakeJobs,RemakeRequest,ReviewRequest,profiles
from .task_history import HistoryFilters, list_history
router=APIRouter()
def store(jobs=Depends(get_jobs)):return RemakeJobs(jobs.collection.database)
@router.get('/tools/remake-video',include_in_schema=False)
def page():return console_page('remake-video.html')
@router.get('/v1/remake/profiles',dependencies=[Depends(require_service_auth)])
def profile_list(response:Response,configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:profiles(configs))
@router.post('/v1/remake/jobs',status_code=202,dependencies=[Depends(require_service_auth)])
def submit(payload:RemakeRequest,response:Response,idempotency_key:str=Header(...,min_length=1,max_length=200),jobs=Depends(store),configs=Depends(get_model_configs),media=Depends(get_media)):
    result=config_operation(lambda:jobs.submit_remake(payload,idempotency_key,configs,media));response.headers['Location']='/v1/remake/jobs/'+result['id'];response.headers['Cache-Control']='no-store';return result
@router.get('/v1/remake/jobs',dependencies=[Depends(require_service_auth)])
def listing(response:Response,filters:HistoryFilters=Depends(),case_id:str|None=Query(None,max_length=120),style_plan_id:UUID|None=None,limit:int=Query(20,ge=1,le=50),offset:int=Query(0,ge=0,le=10000),jobs=Depends(store)):
    response.headers['Cache-Control']='no-store'
    scope={k:str(v) for k,v in [('request.context.case_id',case_id),('request.context.style_plan_id',style_plan_id)] if v}
    return config_operation(lambda:list_history(jobs,KIND,filters,limit,offset,scope))
@router.get('/v1/remake/jobs/{job_id}',dependencies=[Depends(require_service_auth)])
def detail(job_id:UUID,response:Response,jobs=Depends(store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.detail(job_id))
@router.put('/v1/remake/jobs/{job_id}/review',dependencies=[Depends(require_service_auth)])
def review(job_id:UUID,payload:ReviewRequest,response:Response,jobs=Depends(store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.review(job_id,payload))
@router.post('/v1/remake/jobs/{job_id}/recover',dependencies=[Depends(require_service_auth)])
def recover(job_id:UUID,response:Response,jobs=Depends(store)):
    response.headers['Cache-Control']='no-store';return config_operation(lambda:jobs.recover(job_id))
