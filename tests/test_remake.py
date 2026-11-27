import io,json,subprocess
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4
import httpx,mongomock,pytest
from PIL import Image
from fastapi.testclient import TestClient
from pydantic import ValidationError
from lumenx_prism.api import app,get_jobs,get_model_configs,get_media
from lumenx_prism.remake import *
from lumenx_prism.remake_media import prepare,inspect,mapping
from lumenx_prism.remake_worker import RemakeWorker,check
from lumenx_prism.comfy_remake import ComfyRemake,graph
from lumenx_prism.comfy_api_configs import ComfyApiConfigs,ComfyApiInput
from lumenx_prism.media import MediaStore
from lumenx_prism.model_configs import ModelConfigInput
from lumenx_prism.video_frames import upload_video
from lumenx_prism.comfy_control import GPUControl,ComfyControl

@pytest.fixture(scope='module')
def clips(tmp_path_factory):
    root=tmp_path_factory.mktemp('remake');result={}
    for name,width,height,fps,count,audio in [('source',480,832,24,76,True),('raw',480,832,24,90,True),('landscape',832,480,25,81,False),('landscape_raw',832,480,24,90,True)]:
        args=['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',f'color=c=blue:s={width}x{height}:r={fps}']
        if audio:args+=['-f','lavfi','-i','sine=frequency=400:sample_rate=48000']
        path=root/(name+'.mp4');args+=['-t',str(count/fps),'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p']
        if audio:args+=['-c:a','aac']
        subprocess.run(args+[str(path)],capture_output=True,check=True);result[name]=path.read_bytes()
    return result

@pytest.fixture
def setup(tmp_path,clips):
    db=mongomock.MongoClient(tz_aware=True).lumenx_prism;cfg=ModelConfigs(db);media=MediaStore(db,tmp_path/'media');jobs=RemakeJobs(db)
    service=ComfyApiConfigs(db).save(ComfyApiInput(name='231',base_url='http://231:8188',resource_group='231-gpu0',min_free_vram_mb=0,memory_check_seconds=30,queue_retry_seconds=1,http_timeout_seconds=60,poll_seconds=.05,execution_timeout_seconds=60))
    model=cfg.save(ModelConfigInput(name='Remake',kind='video',provider='comfyui',protocol='custom_http',model='viggle-remake-edit',comfyui_api_config_id=service['id'],parameters={'generation_min_free_vram_mb':0}))
    source=upload_video(media,clips['source']);b=io.BytesIO();Image.new('RGB',(480,832),'red').save(b,format='PNG');image=media.put(b.getvalue())
    req=RemakeRequest(model_config_id=model['id'],source_video_media_id=source['id'],stylized_first_frame_media_id=image['id'])
    return db,cfg,media,jobs,req

def adapter(setup,clips,raw='raw'):
    a=Mock();a.idle.return_value=True;a.sample_resources.return_value={'gpu_used_bytes':123};a.preflight.return_value={'node_schema_sha256':'test'};a.upload_file.side_effect=lambda p,f:f+'/'+p.name;a.submit.return_value='native';a.locate.return_value='native';a.download.return_value=clips[raw]
    def history(pid):
        row=setup[0].ai_jobs.find_one({'execution.prompt_id':pid})
        return {'status':{'completed':True,'status_str':'success','messages':[['execution_start',{'timestamp':1000}],['execution_success',{'timestamp':5000}]]},'outputs':{'20':{'video':[{'filename':'raw.mp4','subfolder':'prism/remake/'+row['_id'],'type':'output'}]}}}
    a.history.side_effect=history;return a

def due(db,id):db.ai_jobs.update_one({'_id':id},{'$set':{'lease_until':utcnow()-timedelta(seconds=1),'not_before':utcnow()-timedelta(seconds=1)}})

@pytest.mark.parametrize('n,m',[(1,90),(76,90),(90,90),(91,107),(116,124),(345,345)])
def test_computed_frame_grid(n,m):assert model_frames(n)==m
@pytest.mark.parametrize('n',[0,346,1000])
def test_grid_limit(n):
    with pytest.raises(ConfigError):model_frames(n)

def test_prompt_order_references_empty_sections_and_timestamps():
    assert len(parse_prompt(DEFAULT_PROMPT,90))==6
    for text in [DEFAULT_PROMPT.replace('summary:','subject_definitions:'),DEFAULT_PROMPT.replace('<Picture 1>','<Picture 2>'),DEFAULT_PROMPT.replace('No added music.',''),DEFAULT_PROMPT.replace('One continuous','00:04.000 One continuous')]:
        with pytest.raises(ConfigError):parse_prompt(text,90)
    assert parse_prompt(DEFAULT_PROMPT.replace('One continuous','00:03.000 One continuous'),90)
    assert 'Silence.' in sound_prompt(DEFAULT_PROMPT,False,'preserve_source')

def test_submit_idempotency_and_frozen_plan(setup):
    db,cfg,media,jobs,r=setup;pid=str(uuid4());db.video_test_style_plans.insert_one({'_id':pid,'case_id':'case','revision':1,'frame_index':0,'source_video':{'id':str(r.source_video_media_id)},'selected_frame':{'media':{'id':str(r.stylized_first_frame_media_id)}}})
    r=r.model_copy(update={'context':Context(case_id='case',style_plan_id=pid,plan_revision=1)});j=jobs.submit_remake(r,'one',cfg,media)
    db.video_test_style_plans.update_one({'_id':pid},{'$set':{'revision':2}})
    assert jobs.submit_remake(r,'one',cfg,media)['id']==j['id']
    with pytest.raises(ConfigError,match='style_plan_changed'):jobs.submit_remake(r,'new',cfg,media)
    with pytest.raises(ConfigError,match='idempotency_conflict'):jobs.submit_remake(r.model_copy(update={'seed':43}),'one',cfg,media)
    assert j['input_estimate']['normalized_frames']==76 and j['input_estimate']['model_frames']==90
    assert not db.model_comfigs.find_one({'_id':'bindings'})

def test_worker_padded_input_output_trim_audio_and_review(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'one',cfg,media);a=adapter(setup,clips)
    RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once();row=jobs.detail(j['id']);assert row['status']=='succeeded',row
    assert row['source_spec']['frame_count']==76 and row['source_spec']['model_frames']==90
    assert row['execution_timing']['duration_ms']==4000 and row['quality_status']=='pending_review'
    for a in row['result']['artifacts']:
        if a['kind']=='video':assert a['has_audio']
    assert db.ai_resources.count_documents({})==0
    assert jobs.review(j['id'],ReviewRequest(quality_status='rejected',notes='嘴型待改善'))['review_notes']=='嘴型待改善'

@pytest.mark.parametrize('mode',['mute','preserve_source'])
def test_silent_landscape_25fps_becomes24fps_without_output_audio(setup,clips,mode):
    db,cfg,media,jobs,r=setup;v=upload_video(media,clips['landscape']);b=io.BytesIO();Image.new('RGB',(832,480),'red').save(b,format='PNG');image=media.put(b.getvalue())
    r=r.model_copy(update={'source_video_media_id':UUID(v['id']),'stylized_first_frame_media_id':UUID(image['id']),'preset':'landscape','audio_mode':mode});j=jobs.submit_remake(r,'landscape',cfg,media);a=adapter(setup,clips,'landscape_raw')
    RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once();row=jobs.detail(j['id']);assert row['status']=='succeeded',row
    assert row['source_spec']['frame_count']==78 and row['source_spec']['source_frame_count']==81 and row['source_spec']['fps']=='24/1'
    assert all(not a['has_audio'] for a in row['result']['artifacts'] if a['kind']=='video')
    manifest=json.loads((media.root/'remake'/j['id']/'input-manifest.json').read_text());assert manifest['model_audio']=='temporary_silence';assert len(manifest['frame_mapping'])==78

def test_unknown_submission_never_replayed_and_lock_held(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'unknown',cfg,media);a=adapter(setup,clips);a.submit.side_effect=OSError('lost response');a.locate.return_value=None
    w=RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a);w.run_once();assert jobs.detail(j['id'])['error_code']=='execution_outcome_unknown' and db.ai_resources.count_documents({})==1
    jobs.recover(j['id']);w.run_once();assert a.submit.call_count==1

def test_polling_resume_and_download_failure_does_not_regenerate(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'resume',cfg,media);a=adapter(setup,clips);history=a.history.side_effect;a.history.side_effect=None;a.history.return_value=None
    w=RemakeWorker(jobs,cfg,media,'old',adapter_factory=lambda _:a);w.run_once();assert jobs.detail(j['id'])['status']=='running';due(db,j['id'])
    a.history.side_effect=history;a.download.side_effect=OSError('download');RemakeWorker(jobs,cfg,media,'new',adapter_factory=lambda _:a).run_once();assert jobs.detail(j['id'])['error_code']=='remake_result_fetch_failed'
    jobs.recover(j['id']);a.download.side_effect=None;w.run_once();assert jobs.detail(j['id'])['status']=='succeeded' and a.submit.call_count==1

def test_workflow_sampler_and_ref_transform_are_remake_specific(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'graph',cfg,media);raw=jobs.raw(j['id']);folder=media.root/'remake'/j['id'];folder.mkdir(parents=True);manifest=prepare(raw,media,folder);raw.update(source_spec=manifest['source_spec'])
    with Image.open(folder/'reference.png') as im:assert im.size==(480,832)
    g=graph(raw,'video','reference');assert g['11']['inputs']['pins']=='0' and g['11']['inputs']['frames']==90;assert g['12']['class_type']=='RemakeNoise';assert len(g['15']['inputs']['sigmas'].split(','))==7
    assert not any('LoRA' in n['class_type'] or 'Lora' in n['class_type'] for n in g.values())
    (folder/'padded.mp4').write_bytes(b'changed')
    with pytest.raises(ConfigError,match='checksum'):prepare(raw,media,folder)

def test_gpu_pause_and_native_history_identification(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'gpu',cfg,media);GPUControl(db).pause();a=adapter(setup,clips)
    assert not RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once();a.submit.assert_not_called();GPUControl(db).resume()
    db.ai_jobs.update_one({'_id':j['id']},{'$set':{'execution':{'state':'submitted','prompt_id':'native','submission_id':j['id']}}})
    assert ComfyControl(db).identify_task([0,'native',{}, {'prism_submission_id':j['id']}],'running')['prism_job_id']==j['id']
    with pytest.raises(ConfigError):GPUControl(db).archive_job(j['id'])

def test_api_no_inference_on_get_and_extra_input_rejected(setup,monkeypatch):
    db,cfg,media,jobs,r=setup;monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false');app.dependency_overrides.update({get_jobs:lambda:jobs,get_model_configs:lambda:cfg,get_media:lambda:media})
    try:
        with TestClient(app) as c:
            assert c.get('/tools/remake-video').status_code==200 and c.get('/v1/remake/profiles').status_code==200
            assert db.ai_jobs.count_documents({})==0
            resp=c.post('/v1/remake/jobs',headers={'Idempotency-Key':'api'},json=r.model_dump(mode='json'));assert resp.status_code==202,resp.text
            assert c.post('/v1/remake/jobs',headers={'Idempotency-Key':'bad'},json={**r.model_dump(mode='json'),'steps':12}).status_code==422
            monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','secret');assert c.get('/v1/remake/profiles').status_code==401
    finally:app.dependency_overrides.clear()

def test_transport_empty_free_response_and_known_prompt_rejection(setup):
    _,cfg,_,_,r=setup;a=ComfyRemake(resolve(cfg,r.model_config_id));a.client.close()
    def respond(req):
        if req.url.path=='/queue':return httpx.Response(200,json={'queue_running':[],'queue_pending':[]})
        if req.url.path=='/system_stats':return httpx.Response(200,json={'devices':[{'type':'cuda','vram_free':32*1024**3}]})
        if req.url.path=='/prompt':return httpx.Response(400,json={'error':'invalid graph'})
        return httpx.Response(200,content=b'')
    a.client=httpx.Client(base_url='http://fake',transport=httpx.MockTransport(respond));assert a.idle()
    with pytest.raises(ConfigError,match='prompt_rejected'):a.submit({},'token')
    a.close()


def test_colleague_memory_occupancy_defers_without_inference(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'memory-wait',cfg,media);a=adapter(setup,clips)
    a.idle.side_effect=ConfigError('remake_memory_wait',503)
    a.memory_status={'available_bytes':4*1024**3,'required_bytes':22000*1024**2}
    RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    current=jobs.detail(j['id'])
    assert current['status']=='queued' and current['waiting_reason']=='insufficient_vram'
    a.submit.assert_not_called();a.cleanup.assert_not_called()


def test_prepared_job_rechecks_memory_before_submit(setup,clips):
    db,cfg,media,jobs,r=setup;j=jobs.submit_remake(r,'prepared-wait',cfg,media);a=adapter(setup,clips)
    db.ai_jobs.update_one({'_id':j['id']},{'$set':{'execution':{'state':'prepared','submission_id':j['id'],'workflow':{}}}})
    a.idle.side_effect=ConfigError('remake_memory_wait',503)
    a.memory_status={'available_bytes':1,'required_bytes':22000*1024**2}
    RemakeWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(j['id'])['status']=='queued';a.submit.assert_not_called()

def test_preflight_accepts_legacy_and_combo_loader_schemas(setup):
    _,cfg,_,_,r=setup;a=ComfyRemake(resolve(cfg,r.model_config_id));g=json.loads(WORKFLOW.read_text());info={n['class_type']:{'input':{'required':{}}} for n in g.values()}
    for node,key in [('1','unet_name'),('4','clip_name'),('5','vae_name'),('6','vae_name')]:
        info[g[node]['class_type']]['input']['required'][key]=['COMBO',{'options':[g['5']['inputs']['vae_name'],g['6']['inputs']['vae_name']]}] if node in ('5','6') else [[g[node]['inputs'][key]]]
    a.json=Mock(return_value=info);assert a.preflight()['node_schema_sha256'];a.close()

def test_resources_identify_device_and_runtime_without_exact_peak_claim(setup):
    _,cfg,_,_,r=setup;a=ComfyRemake(resolve(cfg,r.model_config_id));a.json=Mock(return_value={'devices':[{'type':'cuda','name':'test GPU','index':0,'vram_total':100,'vram_free':40}],'system':{'pytorch_version':'test-version'}})
    sample=a.sample_resources();assert sample['gpu_used_bytes']==60 and sample['device']['name']=='test GPU' and sample['runtime']['pytorch_version']=='test-version';a.close()
