"""Style catalog and per-fixture Qwen exploration, using existing Prism jobs."""
from .api_contracts import contract
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Response
from .api import (console_page, require_service_auth, get_jobs, get_model_configs,
                  get_media, config_operation)
from .video_style_plans import (StylePlans, style_library, PlanCreate, PlanEdit,
    ImageGenerate, CandidateSelect, VideoGenerate, ResultImport)

router=APIRouter()


def get_style_plans(jobs=Depends(get_jobs),media=Depends(get_media)):
    return StylePlans(jobs.collection.database,media)


@router.get('/tools/video-style-library',include_in_schema=False)
def page():return console_page('video-style-library.html')


@router.get('/v1/video-style-library',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/video-style-library'))
def library(response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    def operation():
        result=style_library(plans.db)
        result['qwen_models']=[{'id':r['_id'],'name':r['name']} for r in plans.db.model_comfigs.find(
            {'record_type':'model','kind':'image','provider':'comfyui','model':'qwen-image-2.1','enabled':True})]
        result['default_image_model_id']=(plans.db.model_comfigs.find_one({'_id':'bindings'}) or {}).get('image_generation_id')
        return result
    return config_operation(operation)


@router.get('/v1/video-test-cases/{case_id}/style-plans',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/video-test-cases/{case_id}/style-plans'))
def listing(case_id:UUID,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.list(case_id))


@router.post('/v1/video-test-cases/{case_id}/style-plans',status_code=201,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/video-test-cases/{case_id}/style-plans'))
def create(case_id:UUID,payload:PlanCreate,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.create(case_id,payload))


@router.get('/v1/video-style-plans/{plan_id}',dependencies=[Depends(require_service_auth)], **contract('GET', '/v1/video-style-plans/{plan_id}'))
def detail(plan_id:UUID,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.get(plan_id))


@router.put('/v1/video-style-plans/{plan_id}',dependencies=[Depends(require_service_auth)], **contract('PUT', '/v1/video-style-plans/{plan_id}'))
def edit(plan_id:UUID,payload:PlanEdit,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.edit(plan_id,payload))


@router.post('/v1/video-style-plans/{plan_id}/images',status_code=202,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/video-style-plans/{plan_id}/images'))
def generate(plan_id:UUID,payload:ImageGenerate,response:Response,
             idempotency_key:str=Header(min_length=1,max_length=128),
             plans=Depends(get_style_plans),configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store'
    row=config_operation(lambda:plans.generate(plan_id,payload,idempotency_key,configs))
    response.headers['Location']='/v1/jobs/'+row['id']
    return row


@router.put('/v1/video-style-plans/{plan_id}/selection',dependencies=[Depends(require_service_auth)], **contract('PUT', '/v1/video-style-plans/{plan_id}/selection'))
def select(plan_id:UUID,payload:CandidateSelect,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.select(plan_id,payload))


@router.post('/v1/video-style-plans/{plan_id}/video',status_code=202,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/video-style-plans/{plan_id}/video'))
def video(plan_id:UUID,payload:VideoGenerate,response:Response,
          idempotency_key:str=Header(min_length=1,max_length=128),
          plans=Depends(get_style_plans),configs=Depends(get_model_configs)):
    response.headers['Cache-Control']='no-store'
    row=config_operation(lambda:plans.generate_video(plan_id,payload,idempotency_key,configs))
    response.headers['Location']='/v1/style-transfer/jobs/'+row['id']
    return row


@router.post('/v1/video-style-plans/{plan_id}/results',status_code=201,dependencies=[Depends(require_service_auth)], **contract('POST', '/v1/video-style-plans/{plan_id}/results'))
def import_result(plan_id:UUID,payload:ResultImport,response:Response,plans=Depends(get_style_plans)):
    response.headers['Cache-Control']='no-store'
    return config_operation(lambda:plans.import_result(plan_id,payload))
