import io
import json
import subprocess
from fractions import Fraction
from datetime import timedelta
from pathlib import Path
from uuid import uuid4,UUID
from unittest.mock import Mock
import httpx
import mongomock
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from lumenx_prism.api import app,get_jobs,get_media,get_model_configs
from lumenx_prism.jobs import Jobs,utcnow
from lumenx_prism.media import MediaStore
from lumenx_prism.model_configs import ModelConfigs,ModelConfigInput,ConfigError
from lumenx_prism.comfy_api_configs import ComfyApiConfigs,ComfyApiInput
from lumenx_prism.style_transfer import StyleJobs,StyleRequest,ReviewRequest,PROFILE,KIND,inspect_video,put_report
from lumenx_prism.style_transfer_worker import StyleWorker
from lumenx_prism.video_frames import upload_video
from lumenx_prism.comfy_control import GPUControl,ComfyControl

@pytest.fixture(scope='module', params=['24', '25', '30000/1001'])
def videos(tmp_path_factory, request):
    folder=tmp_path_factory.mktemp('style-fixtures')
    outputs={}
    for key,size,audio in [('source','480x832',True),('silent','480x832',False),('comparison','960x832',True)]:
        p=folder/(key+'.mp4')
        command=['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',f'color=c=blue:s={size}:r={request.param}']
        if audio:command+=['-f','lavfi','-i','sine=frequency=400:sample_rate=48000']
        command+=['-t',str(17/float(Fraction(request.param))),'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p']
        if audio:command+=['-c:a','aac']
        subprocess.run(command+[str(p)],check=True,capture_output=True)
        outputs[key]=p.read_bytes()
    return outputs

@pytest.fixture
def setup(tmp_path,videos):
    db=mongomock.MongoClient(tz_aware=True).lumenx_prism;cfg=ModelConfigs(db);media=MediaStore(db,tmp_path/'media');jobs=StyleJobs(db)
    service=ComfyApiConfigs(db).save(ComfyApiInput(name='TeleStyle',base_url='http://201:8188',resource_group='201-gpu0',
        min_free_vram_mb=0,memory_check_seconds=30,queue_retry_seconds=5,http_timeout_seconds=60,poll_seconds=.05,execution_timeout_seconds=60))
    config=cfg.save(ModelConfigInput(name='TeleStyle',kind='video',provider='comfyui',protocol='custom_http',model='telestyle-video',
        comfyui_api_config_id=service['id'],parameters={'profile_id':PROFILE},enabled=True))
    v=upload_video(media,videos['source'],'source.mp4');b=io.BytesIO();Image.new('RGB',(480,832),'red').save(b,format='PNG');image=media.put(b.getvalue())
    request=StyleRequest(source_video_media_id=v['id'],stylized_first_frame_media_id=image['id'],first_frame_aligned=True)
    return db,cfg,media,jobs,request,config

def adapter(videos):
    a=Mock();a.idle.return_value=True;a.upload.side_effect=['prism/source.mp4','prism/ref.png'];a.submit.return_value='native-1'
    a.history.return_value={'status':{'completed':True,'status_str':'success','messages':[
        ['execution_start',{'timestamp':1000}],['execution_success',{'timestamp':2500}]]},'outputs':{'5':{'videos':[
        {'filename':'generated.mp4','subfolder':'prism/test','type':'output','role':'generated_video'},
        {'filename':'comparison.mp4','subfolder':'prism/test','type':'output','role':'comparison_video'}]}}}
    a.download.side_effect=lambda d:videos['source'] if d['role']=='generated_video' else videos['comparison']
    return a

def enqueue(setup,key='test'):
    db,cfg,media,jobs,request,_=setup
    return jobs.submit_style(request,key,cfg,media)

def due(db,id):db.ai_jobs.update_one({'_id':id},{'$set':{'lease_until':utcnow()-timedelta(seconds=1)}})

def test_submit_idempotency_input_immutable_and_h3_binding_unchanged(setup):
    db,cfg,media,jobs,request,_=setup
    db.model_comfigs.insert_one({'_id':'bindings','video_generation_id':'h3'})
    first=enqueue(setup);assert enqueue(setup)['id']==first['id']
    assert first['effective_parameters']['steps']==12
    assert first['quality_status']=='pending_review'
    assert db.model_comfigs.find_one({'_id':'bindings'})['video_generation_id']=='h3'
    with pytest.raises(ConfigError,match='idempotency_conflict'):
        jobs.submit_style(request.model_copy(update={'seed':43}),'test',cfg,media)
    assert db.ai_jobs.count_documents({})==1


def test_missing_profile_and_bad_media_refused(setup):
    db,cfg,media,jobs,request,_=setup
    db.model_comfigs.update_many({'record_type':'model'},{'$set':{'enabled':False}})
    with pytest.raises(ConfigError,match='style_profile_not_configured'):enqueue(setup)
    db.model_comfigs.update_many({'record_type':'model'},{'$set':{'enabled':True}})
    with pytest.raises(ConfigError,match='style_input_kind_invalid'):
        jobs.submit_style(request.model_copy(update={'source_video_media_id':request.stylized_first_frame_media_id}),'other',cfg,media)
    assert db.ai_jobs.count_documents({})==0


def test_unaligned_and_unknown_parameters_rejected():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):StyleRequest(source_video_media_id=uuid4(),stylized_first_frame_media_id=uuid4(),first_frame_aligned=False)
    with pytest.raises(ValidationError):StyleRequest(source_video_media_id=uuid4(),stylized_first_frame_media_id=uuid4(),first_frame_aligned=True,overrides={'strength':.5})


def test_content_hash_change_blocks_inference(setup):
    db,cfg,media,jobs,r,_=setup
    media.get(r.source_video_media_id)[1].write_bytes(b'changed')
    with pytest.raises(ConfigError,match='media_content_changed'):enqueue(setup)


def test_output_pipeline_keeps_audio_frame_count_and_quality_pending(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    assert StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id']);assert result['status']=='succeeded';assert result['quality_status']=='pending_review'
    assert result['execution_timing']['duration_ms']==1500
    assert {x['role'] for x in result['result']['artifacts']}=={'generated_video','comparison_video','report'}
    report=result['result']['report'];assert report['source_spec']['frame_count']==17
    from fractions import Fraction
    spec=result['source_spec']
    assert Fraction(spec['fps'])==Fraction(inspect_video(media.get(r.source_video_media_id)[1])['fps'])
    assert spec['duration_seconds']==pytest.approx(17/float(Fraction(spec['fps'])))
    assert all(x['has_audio'] for x in result['result']['artifacts'] if x['kind']=='video')
    assert db.ai_resources.count_documents({})==0;a.submit.assert_called_once()
    reviewed=jobs.review(row['id'],ReviewRequest(quality_status='accepted',notes='效果很好'))
    assert reviewed['quality_status']=='accepted' and reviewed['review_notes']=='效果很好'


def test_inflight_step_recovers_without_duplicate_submission(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos);history=a.history.return_value;a.history.return_value=None
    worker=StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a)
    assert worker.run_once();assert jobs.detail(row['id'])['status']=='running'
    assert db.ai_resources.count_documents({})==1
    assert not worker.run_once()
    due(db,row['id']);a.history.return_value=history
    assert worker.run_once();assert jobs.detail(row['id'])['status']=='succeeded'
    a.submit.assert_called_once();assert a.upload.call_count==2


def test_unknown_post_outcome_keeps_fence_then_locates_native_id(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    a.submit.side_effect=httpx.ReadTimeout('timeout');a.locate.return_value='native-1'
    w=StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a);w.run_once()
    assert jobs.detail(row['id'])['status']=='failed';assert db.ai_resources.count_documents({})==1
    jobs.recover(row['id']);w.run_once()
    assert jobs.detail(row['id'])['status']=='succeeded';a.submit.assert_called_once()
    a.locate.assert_called_once()


def test_download_failure_can_resume_without_new_gpu_generation(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    a.download.side_effect=httpx.ConnectError('download unavailable')
    w=StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a);w.run_once()
    assert jobs.detail(row['id'])['error_code']=='style_result_fetch_failed'
    a.download.side_effect=lambda d:videos['source'] if d['role']=='generated_video' else videos['comparison']
    jobs.recover(row['id']);w.run_once()
    assert jobs.detail(row['id'])['status']=='succeeded';a.submit.assert_called_once();assert a.upload.call_count==2


def test_oom_trips_only_its_resource_group_and_does_not_retry(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    a.history.return_value={'status':{'completed':True,'status_str':'error','messages':[['execution_error',{'exception_message':'CUDA out of memory'}]]}}
    w=StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a);w.run_once()
    assert jobs.detail(row['id'])['error_code']=='style_gpu_oom'
    assert db.ai_style_transfer_controls.find_one({'_id':'201-gpu0'})['open']
    assert db.ai_resources.count_documents({})==0
    other=enqueue(setup,'next');w.run_once()
    assert jobs.detail(other['id'])['waiting_reason']=='style_circuit_open';a.submit.assert_called_once()


def test_terminal_cleanup_runs_while_gpu_fence_and_job_are_owned(setup,videos):
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);a=adapter(videos)
    def cleanup():
        assert db.ai_resources.find_one({'_id':'201-gpu0','job_id':row['id']})
        assert jobs.detail(row['id'])['status']=='running'
        return {'status':'stable_observed','before':{'free_bytes':1},'after':{'free_bytes':2}}
    a.cleanup.side_effect=cleanup
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['cache_cleanup']['status']=='stable_observed'
    assert db.ai_resources.count_documents({})==0


def test_memory_wait_never_submits_or_marks_failed(setup,videos):
    from lumenx_prism.model_configs import ConfigError
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);a=adapter(videos)
    a.idle.side_effect=ConfigError('style_memory_wait',503)
    a.memory_status={'available_bytes':1,'required_bytes':20000*1024**2}
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['status']=='queued'
    assert jobs.detail(row['id'])['waiting_reason']=='insufficient_vram'
    a.submit.assert_not_called();a.cleanup.assert_not_called()


def test_paused_gpu_does_not_claim_and_archive_recognizes_type(setup):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);gpu=GPUControl(db);gpu.pause()
    assert jobs.claim_production('w',[KIND],60) is None
    assert gpu.state()['queued']==1
    gpu.archive_job(row['id']);assert jobs.detail(row['id'])['status']=='cancelled'
    assert jobs.list(20,0,gpu_history=True)['items'][0]['type']==KIND


def test_instance_config_changed_refuses_old_snapshot(setup,videos):
    db,cfg,media,jobs,r,config=setup;row=enqueue(setup);a=adapter(videos)
    db.model_comfigs.update_one({'_id':config['id']},{'$inc':{'revision':1}})
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['error_code']=='model_config_changed';a.submit.assert_not_called()


def test_output_spec_errors_do_not_mark_effect_accepted(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    a.download.side_effect=lambda _:videos['comparison']
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['error_code']=='style_output_spec_invalid'
    assert jobs.detail(row['id'])['quality_status']=='pending_review'


def test_report_download_and_auth_contract(setup,monkeypatch):
    db,cfg,media,jobs,r,_=setup;monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','test-secret')
    app.dependency_overrides[get_jobs]=lambda:Jobs(db);app.dependency_overrides[get_model_configs]=lambda:cfg;app.dependency_overrides[get_media]=lambda:media
    try:
        with TestClient(app) as c:
            assert c.get('/tools/video-style-transfer').status_code==200
            assert c.get('/v1/style-transfer/profiles').status_code==401
            c.headers['Authorization']='Bearer test-secret'
            assert c.get('/v1/style-transfer/profiles').json()['items'][0]['id']==PROFILE
            payload=r.model_dump(mode='json')
            response=c.post('/v1/style-transfer/jobs',json=payload,headers={'Idempotency-Key':'api'})
            assert response.status_code==202;id=response.json()['id'];assert response.headers['Location'].endswith(id)
            assert c.get('/v1/style-transfer/jobs/'+id).headers['cache-control']=='no-store'
            assert c.get('/v1/jobs?type=video_style_transfer').json()['total']==1
            assert c.get('/v1/style-transfer/jobs').json()['total']==1
            assert c.post('/v1/style-transfer/jobs',json=payload).status_code==422
            assert c.put('/v1/style-transfer/jobs/'+id+'/review',json={'quality_status':'accepted'}).status_code==409
            report=put_report(media,{'technical_status':'passed'},id)
            assert c.get('/v1/media/'+report['id']+'/download').json()['technical_status']=='passed'
            assert c.post('/v1/style-transfer/media?kind=video',files={'file':('bad.mp4',b'bad','video/mp4')}).status_code==422
    finally:app.dependency_overrides.clear()


def test_silent_source_is_supported(setup,videos):
    db,cfg,media,jobs,r,_=setup
    v=upload_video(media,videos['silent'],'silent.mp4');req=r.model_copy(update={'source_video_media_id':UUID(v['id'])})
    row=jobs.submit_style(req,'silent',cfg,media);assert row['source_spec']['has_audio'] is False


def test_reference_is_normalized_before_entering_video_model():
    from lumenx_prism.style_transfer import WORKFLOW
    graph=json.loads(WORKFLOW.read_text())
    edge=graph['4']['inputs']['style_image']
    assert edge!=['3',0], 'Native-resolution LoadImage must not feed fixed-resolution video model directly'
    normalizer=graph[edge[0]]
    assert normalizer['class_type']=='PrismTeleStylePrepareReference'
    assert normalizer['inputs']['image']==['3',0]


def test_native_failure_details_preserved_for_user_diagnosis(setup,videos):
    db,cfg,media,jobs,r,_=setup;row=enqueue(setup);a=adapter(videos)
    a.history.return_value={'status':{'completed':False,'status_str':'error','messages':[
        ['execution_error',{'node_id':'4','node_type':'TeleStyleVideoInference','exception_type':'RuntimeError',
                            'exception_message':'The size of tensor a must match tensor b'}]]}}
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id'])
    assert result['status']=='failed' and result['error_context']['node_type']=='TeleStyleVideoInference'
    assert 'tensor a' in result['error_context']['message']


def test_output_rate_mismatch_is_rejected(setup,videos):
    db,cfg,media,jobs,r,_=setup
    row=enqueue(setup)
    db.ai_jobs.update_one({'_id':row['id']},{'$set':{'source_spec.fps':'60/1'}})
    a=adapter(videos)
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['error_code']=='style_output_spec_invalid'


def test_variable_rate_input_remains_rejected(tmp_path,monkeypatch):
    from types import SimpleNamespace
    data={'streams':[{'codec_type':'video','avg_frame_rate':'25/1','width':64,'height':64}],
          'frames':[{'media_type':'video','best_effort_timestamp_time':str(i/25+(.005 if i==8 else 0))} for i in range(17)]}
    monkeypatch.setattr('lumenx_prism.style_transfer.subprocess.run',lambda *a,**k:SimpleNamespace(stdout=json.dumps(data).encode()))
    with pytest.raises(ConfigError,match='style_video_spec_invalid'):inspect_video(tmp_path/'vfr.mp4')

@pytest.mark.parametrize('source,preset,size',[
    ((3840,2160),'auto_480',(832,480)),
    ((1920,1080),'auto_576',(1024,576)),
    ((768,1344),'auto_480',(480,832)),
    ((768,1344),'auto_576',(576,1024)),
    ((1920,1080),'legacy_portrait',(480,832)),
])
def test_resolution_presets_follow_source_orientation(source,preset,size):
    from lumenx_prism.style_transfer import output_spec
    assert output_spec({'resolution_preset':preset},{'width':source[0],'height':source[1]})=={'width':size[0],'height':size[1]}


def test_output_dimensions_are_snapshotted_and_propagated(setup):
    from lumenx_prism.style_transfer import graph,StyleParameters
    db,cfg,media,jobs,request,_=setup
    request=request.model_copy(update={'resolution_preset':'auto_576'})
    row=jobs.submit_style(request,'enhanced',cfg,media)
    assert row['output_spec']=={'width':576,'height':1024}
    g=graph(row['request'],StyleParameters.model_validate(row['effective_parameters']),['source.mp4','ref.png'],row['id'],row['source_spec'],row['output_spec'])
    for node in ('2','5','6'):
        assert g[node]['inputs']['width']==576
        assert g[node]['inputs']['height']==1024


def test_historical_task_without_resolution_stays_portrait():
    from lumenx_prism.style_transfer import output_spec
    assert output_spec({}, {'width':1920,'height':1080})=={'width':480,'height':832}


def test_enhanced_worker_validates_actual_encoded_size_and_report(setup,videos,tmp_path):
    db,cfg,media,jobs,request,_=setup
    request=request.model_copy(update={'resolution_preset':'auto_576'})
    row=jobs.submit_style(request,'enhanced-worker',cfg,media)
    source=tmp_path/'input.mp4';source.write_bytes(videos['source'])
    encoded={}
    for role,width in [('generated_video',576),('comparison_video',1152)]:
        target=tmp_path/(role+'.mp4')
        subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(source),'-vf',f'scale={width}:1024',
                        '-c:v','libx264','-preset','ultrafast','-c:a','copy',str(target)],check=True,capture_output=True)
        encoded[role]=target.read_bytes()
    a=adapter(videos);a.download.side_effect=lambda d:encoded[d['role']]
    assert StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id'])
    assert result['status']=='succeeded'
    assert result['result']['report']['output_spec']=={'width':576,'height':1024}
    assert '576x1024' in result['result']['report']['preprocessing']
    assert result['result']['artifacts'][0]['width']==576
    assert result['result']['artifacts'][1]['width']==1152


def test_enhanced_task_rejects_legacy_size_output(setup,videos):
    db,cfg,media,jobs,request,_=setup
    request=request.model_copy(update={'resolution_preset':'auto_576'})
    row=jobs.submit_style(request,'enhanced-bad-size',cfg,media)
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:adapter(videos)).run_once()
    assert jobs.detail(row['id'])['error_code']=='style_output_spec_invalid'


def retry_due(db,id):
    db.ai_jobs.update_one({'_id':id},{'$set':{'not_before':utcnow()-timedelta(seconds=1)}})


def test_pre_submit_disconnect_retries_after_60_seconds_exactly_three_times(setup,videos):
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);next_row=enqueue(setup,'next')
    a=adapter(videos);a.preflight.side_effect=httpx.ConnectError('service restarting')
    for expected in (1,2,3):
        before=utcnow()
        assert StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
        raw=db.ai_jobs.find_one({'_id':row['id']})
        assert raw['status']=='queued' and raw['error_code'] is None
        assert raw['waiting_reason']=='style_service_unavailable'
        assert raw['pre_submit_connection_retries']==expected
        assert 59<=(raw['not_before']-before).total_seconds()<=61
        assert raw['finished_at'] is None
        assert db.ai_resources.count_documents({})==0
        assert not StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
        assert jobs.detail(next_row['id'])['status']=='queued'
        retry_due(db,row['id'])
    assert StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id'])
    assert result['status']=='failed' and result['error_code']=='style_service_unavailable'
    assert db.ai_jobs.find_one({'_id':row['id']})['pre_submit_connection_retries']==3
    assert a.preflight.call_count==4
    a.submit.assert_not_called()


@pytest.mark.parametrize('stage',['preflight','upload','prepared'])
def test_pre_submit_reconnect_resumes_original_task(setup,videos,stage):
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);a=adapter(videos)
    if stage=='preflight':a.preflight.side_effect=httpx.ConnectError('restarting')
    elif stage=='upload':a.upload.side_effect=httpx.WriteError('connection lost')
    else:a.idle.side_effect=[True,httpx.ReadTimeout('restarting')]
    worker=StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a)
    worker.run_once()
    assert jobs.detail(row['id'])['status']=='queued'
    a.submit.assert_not_called()
    a.preflight.side_effect=None;a.idle.side_effect=None
    uploads_before=a.upload.call_count
    a.upload.side_effect=['prism/source.mp4','prism/ref.png']
    retry_due(db,row['id']);worker.run_once()
    assert jobs.detail(row['id'])['status']=='succeeded'
    a.submit.assert_called_once()
    if stage=='prepared':assert a.upload.call_count==uploads_before


@pytest.mark.parametrize('code,expected',[(503,'queued'),(502,'queued'),(504,'queued'),(401,'failed'),(422,'failed')])
def test_pre_submit_only_transient_http_errors_retry(setup,videos,code,expected):
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);a=adapter(videos)
    a.preflight.side_effect=httpx.HTTPStatusError('provider response',request=httpx.Request('GET','http://201/object_info'),response=httpx.Response(code))
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['status']==expected
    a.submit.assert_not_called()


def test_submitted_history_disconnect_keeps_existing_failure_behavior(setup,videos):
    db,cfg,media,jobs,_,_=setup;row=enqueue(setup);a=adapter(videos)
    a.history.side_effect=httpx.ConnectError('service restarting')
    StyleWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    raw=db.ai_jobs.find_one({'_id':row['id']})
    assert raw['status']=='failed' and raw['error_code']=='execution_outcome_unknown'
    assert raw['execution']['state']=='submitted'
    assert 'pre_submit_connection_retries' not in raw
    assert db.ai_resources.count_documents({})==1
    a.submit.assert_called_once()
