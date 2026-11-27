import io
from uuid import uuid4

import mongomock
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lumenx_prism.api import app, get_model_configs
from lumenx_prism.video_style_plan_api import get_style_plans
from lumenx_prism.video_style_plans import (StylePlans, PlanCreate, PlanEdit, ImageGenerate,
    CandidateSelect, VideoGenerate, ResultImport, image_size)
from lumenx_prism.video_test_cases import VideoTestCases
from lumenx_prism.image_samples import ImageSamples
from lumenx_prism.media import MediaStore
from lumenx_prism.model_configs import ModelConfigs, ModelConfigInput, ConfigError


@pytest.fixture
def setup(tmp_path):
    db=mongomock.MongoClient(tz_aware=True).lumenx_prism
    media=MediaStore(db,tmp_path)
    def png(color):
        b=io.BytesIO();Image.new('RGB',(512,512),color).save(b,format='PNG');return media.put(b.getvalue())
    frame,style_image,out=png('blue'),png('red'),png('green')
    # Image-only tests need a source snapshot, not a decodable video.
    video_id=str(uuid4());path=tmp_path/'source.mp4';path.write_bytes(b'video-fixture')
    db.ai_media.insert_one(dict(_id=video_id,id=video_id,kind='video',relative_path='source.mp4',
        sha256='a'*64,width=512,height=512,mime_type='video/mp4'))
    case=VideoTestCases(db).seed('source',title='原视频',project='manual',category='restylization',suite='basic',
        source_media=media.snapshot([video_id])[0],first_frame=frame,references=[],prompts={},
        goal='风格迁移',preserve='人物构图',original_prompt='keep original')
    styles=[ImageSamples(db).seed(preset,kind='style',name=preset,source={'preset_id':preset},
        positive_prompt='sample has a castle NEVER_COPY_THIS',example_prompt='sample castle scene',
        original_media_id=style_image['id'],preview_media_id=style_image['id'])
        for preset in ['modern_cel_anime','chinese_ink_fantasy']]
    configs=ModelConfigs(db)
    config=configs.save(ModelConfigInput(name='Qwen',kind='image',provider='comfyui',protocol='custom_http',
        model='qwen-image-2.1',base_url='http://comfy.invalid',parameters={'resource_group':'gpu0','poll_seconds':.05}))
    configs.bind_image_model(config['id'])
    return StylePlans(db,media),case,styles,configs,out


def create(s,index=0):
    repo,case,styles,_,_=s
    return repo.create(case['id'],PlanCreate(style_sample_id=styles[index]['id']))


def edit(row,**extra):
    return PlanEdit(**({k:row[k] for k in ['image_prompt','negative_prompt','reference_mode','video_prompts']}|
        {'expected_revision':row['revision']}|extra))


def finish(s,row,key='first'):
    repo,_,_,configs,out=s
    job=repo.generate(row['id'],ImageGenerate(expected_revision=row['revision']),key,configs)
    repo.db.ai_jobs.update_one({'_id':job['id']},{'$set':{'status':'succeeded','result':{'artifacts':[out]}}})
    return job,out


def select(s,row,job,out):
    return s[0].select(row['id'],CandidateSelect(expected_revision=row['revision'],
        image_job_id=job['id'],media_id=out['id'],aligned=True))


def test_multiple_styles_reuse_original_without_generating_or_overwriting(setup):
    repo,case,*_=setup
    a,b=create(setup),create(setup,1)
    assert a['id']!=b['id'] and a['source_frame']==b['source_frame']
    assert repo.db.ai_jobs.count_documents({})==0
    assert len(repo.list(case['id'])['items'])==2
    assert 'NEVER_COPY_THIS' not in a['image_prompt'] and 'castle' not in a['image_prompt']
    assert 'crop' in a['image_prompt'] and a['reference_mode']=='source_only'
    changed=repo.edit(a['id'],edit(a,image_prompt='edited manually'))
    assert create(setup)['image_prompt']==changed['image_prompt']
    assert VideoTestCases(repo.db).get(case['id'])['original_prompt']=='keep original'


def test_input_progress_follows_current_style_selection_not_legacy_checks(setup):
    repo,case,*_=setup
    cases=VideoTestCases(repo.db)
    assert cases.get(case['id'])['input_status']=='needs_style'
    row=create(setup)
    assert cases.get(case['id'])['input_status']=='needs_frame'
    job,out=finish(setup,row)
    row=select(setup,row,job,out)
    selected=cases.get(case['id'])
    assert selected['input_status']=='ready' and selected['selected_plan_count']==1
    # The new workflow never automatically approves legacy human checks.
    assert not selected['review']['segment_checked']
    assert cases.list(input_status='ready')['total']==1
    assert cases.list(input_status='needs_frame')['total']==0
    repo.edit(row['id'],edit(row,image_prompt='changed style input'))
    assert cases.get(case['id'])['input_status']=='needs_frame'


def test_input_task_mapping_keeps_actual_inputs_even_after_new_frame_selection(setup):
    repo,case,_,_,out=setup
    row=create(setup)
    task_id=str(uuid4());original_frame=str(uuid4())
    repo.db.ai_jobs.insert_one({'_id':task_id,'type':'video_style_transfer','status':'succeeded',
        'quality_status':'rejected','review_notes':'嘴型不对','duration_ms':145443,
        'execution_timing':{'duration_ms':139223},
        'resource_usage':{'observed_gpu_used_peak_bytes':4845410318,'samples':47},
        'request':{'context':{'style_plan_id':row['id'],'plan_revision':'2'},
                   'source_video_media_id':case['source_media']['id'],
                   'stylized_first_frame_media_id':original_frame},
        'reference_snapshot':[{'id':original_frame,'kind':'image'}]})
    repo.collection.update_one({'_id':row['id']},{'$set':{'selected_frame':{'media':out}}})
    run=repo.get(row['id'])['video_runs'][0]
    assert run['selected_frame_media_id']==original_frame
    assert run['source_video_media_id']==case['source_media']['id']
    assert run['plan_revision']=='2' and run['execution_timing']['duration_ms']==139223
    assert run['quality_status']=='rejected' and run['review_notes']=='嘴型不对'


def test_saving_visible_prompts_preserves_retired_prompt_in_old_records(setup):
    repo,*_=setup
    row=create(setup)
    repo.collection.update_one({'_id':row['id']},{'$set':{'video_prompts.ltx':'historical text'}})
    payload=edit(row,video_prompts={'idv2v':'new prompt','remake':'new structured prompt'})
    updated=repo.edit(row['id'],payload)
    assert updated['video_prompts']['ltx']=='historical text'


def test_qwen_raw_prompt_ref_order_and_idempotent_retry_after_edit(setup):
    repo,_,styles,configs,_=setup
    row=create(setup)
    row=repo.edit(row['id'],edit(row,reference_mode='source_and_style'))
    payload=ImageGenerate(expected_revision=row['revision'],batch_size=2)
    job=repo.generate(row['id'],payload,'idempotent',configs)
    stored=repo.db.ai_jobs.find_one({'_id':job['id']})
    assert stored['effective_prompt']==row['image_prompt']
    assert stored['request']['prompt_mode']=='raw'
    assert [r['id'] for r in stored['reference_snapshot']]==[row['source_frame']['id'],styles[0]['original_media_id']]
    repo.edit(row['id'],edit(row,image_prompt='another prompt'))
    assert repo.generate(row['id'],payload,'idempotent',configs)['id']==job['id']
    with pytest.raises(ConfigError) as error:
        repo.generate(row['id'],payload.model_copy(update={'seed':99}),'idempotent',configs)
    assert error.value.status==409
    assert repo.db.ai_jobs.count_documents({})==1


def test_candidate_selection_requires_matching_successful_job_and_manual_alignment(setup):
    repo,_,_,_,out=setup
    a,b=create(setup),create(setup,1)
    job,_=finish(setup,a)
    with pytest.raises(ValidationError):CandidateSelect(expected_revision=1,image_job_id=job['id'],media_id=out['id'],aligned=False)
    with pytest.raises(ConfigError):select(setup,b,job,out)
    selected=select(setup,a,job,out)
    assert selected['selected_frame']['media']['id']==out['id']
    assert selected['revision']==2
    # Updating video-only prompts retains the selected frame.
    kept=repo.edit(a['id'],edit(selected,video_prompts={'idv2v':'changed','remake':'','ltx':''}))
    assert kept['selected_frame']
    changed=repo.edit(a['id'],edit(kept,image_prompt='different rendering'))
    assert changed['selected_frame'] is None
    assert repo.get(a['id'])['image_jobs'][0]['id']==job['id']
    with pytest.raises(ConfigError) as stale:select(setup,changed,job,out)
    assert stale.value.code=='style_candidate_inputs_changed'


def test_imported_results_capture_approved_frame_and_do_not_leak_to_other_plans(setup):
    repo,case,_,_,_=setup
    a,b=create(setup),create(setup,1)
    with pytest.raises(ConfigError):repo.generate_video(a['id'],VideoGenerate(expected_revision=1),'no-frame',None)
    job,out=finish(setup,a);a=select(setup,a,job,out)
    payload=ResultImport(expected_revision=a['revision'],model='idv2v',video_media_id=case['source_media']['id'],
        model_prompt='exact run prompt',configuration_notes='external run')
    result=repo.import_result(a['id'],payload)
    run=result['video_runs'][0]
    assert run['quality_status']=='pending_review' and run['origin']=='manual_import'
    assert run['selected_frame_snapshot']['job_id']==job['id']
    assert len(repo.import_result(a['id'],payload)['video_runs'])==1
    assert not repo.get(b['id'])['video_runs']
    with pytest.raises(ConfigError):repo.import_result(a['id'],payload.model_copy(update={'video_media_id':out['id']}))


@pytest.mark.parametrize('w,h',[(2048,2048),(4000,2250),(800,1400)])
def test_qwen_dimensions_stay_within_image_api_limits(w,h):
    width,height=image_size(w,h)
    assert width%32==height%32==0
    assert width*height<=2000000 and 256<=min(width,height)<=max(width,height)<=2048


def test_extreme_aspect_and_blank_prompts_fail_before_inference(setup):
    with pytest.raises(ConfigError):image_size(256,4000)
    with pytest.raises(ValidationError):edit(create(setup),image_prompt='   ')


def test_library_api_auth_validation_and_browsing_never_generates(setup,monkeypatch):
    repo,case,_,_,_=setup
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','test-token')
    app.dependency_overrides[get_style_plans]=lambda:repo
    app.dependency_overrides[get_model_configs]=lambda:setup[3]
    try:
        with TestClient(app) as client:
            assert client.get('/tools/video-style-library').status_code==200
            assert client.get('/v1/video-style-library').status_code==401
            client.headers['Authorization']='Bearer test-token'
            result=client.get('/v1/video-style-library')
            assert result.status_code==200 and result.headers['cache-control']=='no-store'
            assert len(result.json()['items'])==2 and len(result.json()['qwen_models'])==1
            assert 'api_key' not in str(result.json())
            row=create(setup)
            assert client.get('/v1/video-test-cases/'+case['id']+'/style-plans').json()['items'][0]['id']==row['id']
            assert client.post('/v1/video-style-plans/'+row['id']+'/images',json={'expected_revision':1}).status_code==422
            assert repo.db.ai_jobs.count_documents({})==0
    finally:app.dependency_overrides.clear()
