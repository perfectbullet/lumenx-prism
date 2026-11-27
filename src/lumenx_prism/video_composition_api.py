"""Independent CPU composition API; no business storyboard dependency."""
from .api_contracts import contract
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Response
from .api import require_service_auth, get_media, config_operation
from .video_composition import CompositionJobs, CompositionRequest
router=APIRouter()
def get_compositions(media=Depends(get_media)):return CompositionJobs(media)

@router.post('/v1/video-compositions/jobs',status_code=202,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/video-compositions/jobs'))
def submit(payload:CompositionRequest,response:Response,idempotency_key:str=Header(...,min_length=1,max_length=200),jobs=Depends(get_compositions)):
    row=config_operation(lambda:jobs.submit(payload,idempotency_key))
    response.headers['Location']='/v1/video-compositions/jobs/'+row['id'];response.headers['Cache-Control']='no-store'
    return row

@router.get('/v1/video-compositions/jobs/{job_id}',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/video-compositions/jobs/{job_id}'))
def detail(job_id:UUID,response:Response,jobs=Depends(get_compositions)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:jobs.get(job_id))
