import io
import json
import subprocess
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import mongomock
import pytest
from PIL import Image
from pydantic import ValidationError
from fastapi.testclient import TestClient
from lumenx_prism.api import app,get_jobs,get_model_configs,get_media
from lumenx_prism.idv2v import *
from lumenx_prism.idv2v_prepare import atomic
from lumenx_prism.idv2v_worker import IDV2VWorker,checked_manifest
from lumenx_prism.comfy_idv2v import graph
from lumenx_prism.comfy_api_configs import ComfyApiConfigs,ComfyApiInput
from lumenx_prism.media import MediaStore
from lumenx_prism.model_configs import ModelConfigInput
from lumenx_prism.video_frames import upload_video

@pytest.mark.parametrize('count,starts,computed',[(17,[0],[17]),(76,[0],[77]),(81,[0],[81]),(82,[0,1],[81,81]),(116,[0,35],[81,81]),(240,[0,80,159],[81,81,81])])
def test_window_coverage(count,starts,computed):
    ws=windows(count);assert [w['source_start'] for w in ws]==starts;assert [w['model_frames'] for w in ws]==computed
    assert {s for w in ws for s in range(w['source_start'],w['source_start']+w['valid_frames'])}==set(range(count))
    for a,b in zip(ws,ws[1:]):assert 0<=b['source_start']-a['source_start']<a['valid_frames']

@pytest.mark.parametrize('count',[0,16,241,1000])
def test_service_frame_boundaries(count):
    with pytest.raises(ConfigError):windows(count)

def test_letterbox_and_boxes():
    g=geometry(1920,1080,480,832);assert (g['resized_width'],g['resized_height'],g['left'],g['top'])==(480,270,0,281)
    assert map_box(dict(x1=0,y1=0,x2=1,y2=1),g)==[0,281,480,551]
    with pytest.raises(ValidationError):Box(x1=.8,y1=0,x2=.1,y2=1)
    with pytest.raises(ValidationError):Box(x1=float('nan'),y1=0,x2=.1,y2=1)

@pytest.fixture(scope='module')
def source_bytes(tmp_path_factory):
    p=tmp_path_factory.mktemp('idv2v')/'source.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=blue:s=480x832:r=24','-f','lavfi','-i','sine=frequency=400:sample_rate=48000','-t',str(17/24),'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac',str(p)],check=True,capture_output=True)
    return p.read_bytes()

@pytest.fixture
def setup(tmp_path,source_bytes):
    db=mongomock.MongoClient(tz_aware=True).lumenx_prism;cfg=ModelConfigs(db);media=MediaStore(db,tmp_path/'media');jobs=IDV2VJobs(db)
    service=ComfyApiConfigs(db).save(ComfyApiInput(name='ID',base_url='http://231:8188',resource_group='231-gpu0',min_free_vram_mb=0,memory_check_seconds=30,queue_retry_seconds=1,http_timeout_seconds=60,poll_seconds=.05,execution_timeout_seconds=60))
    config=cfg.save(ModelConfigInput(name='ID',kind='video',provider='comfyui',protocol='custom_http',model='id-v2v',comfyui_api_config_id=service['id'],parameters={'sam_python':'/no/python','sam_checkpoint':'/no/checkpoint','sam_checkpoint_sha256':'a'*64}))
    v=upload_video(media,source_bytes,'source.mp4');b=io.BytesIO();Image.new('RGB',(480,832),'red').save(b,format='PNG');image=media.put(b.getvalue())
    request=PreparationRequest(model_config_id=config['id'],source_video_media_id=v['id'],boxes=[Box(x1=.1,y1=.1,x2=.8,y2=.9)])
    return db,cfg,media,jobs,request,image

def seed_control(setup,count=17):
    db,cfg,media,jobs,request,image=setup;row=jobs.submit_idv2v(request,'prep',cfg,media,PREPARATION);folder=media.root/'idv2v'/row['id'];folder.mkdir(parents=True)
    frames=folder/'source_frames';control=folder/'control';frames.mkdir();control.mkdir();files={}
    content=media.get(image['id'])[1].read_bytes()
    for directory in (frames,control):
        for i in range(count):
            p=directory/f'{i:06d}.png';p.write_bytes(content);files[str(p.relative_to(folder))]=file_hash(p)
    source=media.get(request.source_video_media_id)[1].read_bytes()
    for name in ('normalized.mp4','control.mp4'):(folder/name).write_bytes(source);files[name]=file_hash(folder/name)
    spec={'frame_count':count,'fps':'24/1','duration_seconds':count/24,'width':480,'height':832,'has_audio':True,'source_fps':'24/1','timeline':'test','geometry':geometry(480,832,480,832)}
    manifest={**spec,'fingerprint':row['preparation_fingerprint'],'coverage':[{'frame':i,'coverage':.4} for i in range(count)],'files':files}
    atomic(folder/'manifest.json',manifest);atomic(folder/'receipt.json',{'state':'completed','manifest_sha256':file_hash(folder/'manifest.json'),'started_at':1,'finished_at':2})
    db.ai_jobs.update_one({'_id':row['id']},{'$set':{'status':'succeeded','control_quality_status':'accepted','source_spec':spec,'control_origin_id':row['id'],'control_diagnostics':{},'result':{'artifacts':[]}}})
    req=GenerationRequest(model_config_id=request.model_config_id,source_video_media_id=request.source_video_media_id,stylized_first_frame_media_id=image['id'],preparation_id=row['id'],prompt='anime, preserve performance')
    return row,req

def fake_adapter(setup):
    a=Mock();a.sample_resources.return_value={'gpu_used_bytes':123};a.idle.return_value=True;a.submit.return_value='pid';a.locate.return_value='pid';a.upload_png.side_effect=lambda p,f,n:f+'/'+n
    a.history.return_value={'status':{'completed':True,'status_str':'success','messages':[['execution_start',{'timestamp':1000}],['execution_success',{'timestamp':2000}]]},'outputs':{'15':{'images':[{'filename':f'{i}.png','subfolder':'prism/test','type':'output'} for i in range(17)]}}}
    image=setup[-1];a.download.return_value=setup[2].get(image['id'])[1].read_bytes()
    def history(pid):
        row=next(r for r in setup[0].ai_jobs.find({'type':GENERATION}) if any(w.get('prompt_id')==pid for w in r['windows']))
        window=next(w for w in row['windows'] if w.get('prompt_id')==pid)
        return {'status':{'completed':True,'status_str':'success','messages':[['execution_start',{'timestamp':1000}],['execution_success',{'timestamp':2000}]]},'outputs':{'15':{'images':[{'filename':f'{i}.png','subfolder':f"prism/idv2v/{row['_id']}/window{window['index']:02d}",'type':'output'} for i in range(window['model_frames'])]}}}
    a.history.side_effect=history
    return a

def due(db,id):db.ai_jobs.update_one({'_id':id},{'$set':{'lease_until':utcnow()-timedelta(seconds=1),'not_before':utcnow()-timedelta(seconds=1)}})

def test_idempotency_and_immutable_preparation(setup):
    db,cfg,media,jobs,req,_=setup
    a=jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION);assert jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION)['id']==a['id']
    with pytest.raises(ConfigError,match='idempotency_conflict'):jobs.submit_idv2v(req.model_copy(update={'target_fps':25}),'prep',cfg,media,PREPARATION)
    assert 'sam_python' not in json.dumps(a,default=str)
    changed=req.model_copy(update={'boxes':[Box(x1=0,y1=0,x2=1,y2=1)]})
    assert jobs.submit_idv2v(changed,'changed',cfg,media,PREPARATION)['preparation_fingerprint']!=a['preparation_fingerprint']

def test_generation_rejects_unprepared_or_changed_source(setup):
    db,cfg,media,jobs,req,image=setup
    prep=jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION)
    r=GenerationRequest(model_config_id=req.model_config_id,source_video_media_id=req.source_video_media_id,stylized_first_frame_media_id=image['id'],preparation_id=prep['id'],prompt='anime')
    with pytest.raises(ConfigError,match='control_not_ready'):jobs.submit_idv2v(r,'gen',cfg,media,GENERATION)

def test_generation_outputs_audio_spec_review_and_lock_release(setup):
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup);row=jobs.submit_idv2v(req,'gen',cfg,media,GENERATION);a=fake_adapter(setup)
    assert IDV2VWorker(jobs,cfg,media,'test',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id']);assert result['status']=='succeeded',result
    assert result['execution_timing']['duration_ms']==1000
    assert result['quality_status']=='pending_review';assert len(result['result']['artifacts'])==3
    assert all(a['has_audio'] for a in result['result']['artifacts'] if a['kind']=='video')
    assert db.ai_resources.count_documents({})==0
    assert jobs.review(row['id'],ReviewRequest(quality_status='rejected',notes='嘴型不对'))['review_notes']=='嘴型不对'
    a.submit.assert_called_once()

def test_unknown_submission_is_not_replayed(setup):
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup);row=jobs.submit_idv2v(req,'gen',cfg,media,GENERATION);a=fake_adapter(setup);a.submit.side_effect=OSError('connection lost');a.locate.return_value=None
    w=IDV2VWorker(jobs,cfg,media,'test',adapter_factory=lambda _:a);w.run_once();assert jobs.detail(row['id'])['error_code']=='execution_outcome_unknown';assert db.ai_resources.count_documents({})==1
    jobs.recover(row['id']);w.run_once();assert a.submit.call_count==1

def test_download_recovery_never_resamples(setup):
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup);row=jobs.submit_idv2v(req,'gen',cfg,media,GENERATION);a=fake_adapter(setup);content=a.download.return_value;a.download.side_effect=OSError('download')
    w=IDV2VWorker(jobs,cfg,media,'test',adapter_factory=lambda _:a);w.run_once();assert jobs.detail(row['id'])['error_code']=='idv2v_result_fetch_failed'
    jobs.recover(row['id']);a.download.side_effect=None;a.download.return_value=content;w.run_once();assert jobs.detail(row['id'])['status']=='succeeded';assert a.submit.call_count==1

def test_control_files_are_verified(setup):
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup);folder=media.root/'idv2v'/prep['id'];checked_manifest(folder,jobs.raw(prep['id']))
    (folder/'control/000001.png').write_bytes(b'changed')
    with pytest.raises(ConfigError,match='checksum'):checked_manifest(folder,jobs.raw(prep['id']))

def test_preparation_restart_receipt_not_spawned_twice(setup,monkeypatch):
    db,cfg,media,jobs,req,_=setup;row=jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION);a=fake_adapter(setup);proc=Mock(pid=9999999);popen=Mock(return_value=proc);monkeypatch.setattr('lumenx_prism.idv2v_worker.subprocess.Popen',popen)
    w=IDV2VWorker(jobs,cfg,media,'test',adapter_factory=lambda _:a);w.run_once();due(db,row['id']);w.run_once();assert popen.call_count==1
    assert jobs.detail(row['id'])['status']=='running'

def test_preparation_gpu_pause_prevents_spawn(setup,monkeypatch):
    from lumenx_prism.comfy_control import GPUControl
    db,cfg,media,jobs,req,_=setup;jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION);GPUControl(db).pause()
    popen=Mock();monkeypatch.setattr('lumenx_prism.idv2v_worker.subprocess.Popen',popen)
    assert not IDV2VWorker(jobs,cfg,media,'test',adapter_factory=lambda _:fake_adapter(setup)).run_once();popen.assert_not_called()

def test_graph_preserves_original_style_reference(setup):
    _,cfg,media,jobs,_,_=setup;_,req=seed_control(setup,116);row=jobs.submit_idv2v(req,'gen',cfg,media,GENERATION);raw=jobs.raw(row['id']);g=graph(raw,raw['windows'][1],'previous-source35.png','original-style.png','control')
    assert g['6']['inputs']['image']=='previous-source35.png';assert g['16']['inputs']['image']=='original-style.png';assert g['9']['inputs']['ref_pad_image']==['16',0]
    assert g['10']['inputs']['count']==81

def test_api_auth_typed_input_and_page_read_only(setup,monkeypatch):
    db,cfg,media,jobs,req,_=setup;app.dependency_overrides.update({get_jobs:lambda:jobs,get_model_configs:lambda:cfg,get_media:lambda:media});monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
    try:
        with TestClient(app) as c:
            assert c.get('/tools/idv2v-video').status_code==200
            assert c.get('/v1/idv2v/profiles').json()['items'][0]['id']==str(req.model_config_id)
            assert db.ai_jobs.count_documents({})==0
            r=c.post('/v1/idv2v/preparations',headers={'Idempotency-Key':'api'},json=req.model_dump(mode='json'));assert r.status_code==202,r.text
            assert c.post('/v1/idv2v/preparations',headers={'Idempotency-Key':'bad'},json={**req.model_dump(mode='json'),'sam_python':'/evil'}).status_code==422
            monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','secret')
            assert c.get('/v1/idv2v/profiles').status_code in (401,403)
    finally:app.dependency_overrides.clear()

def test_real_transport_idle_checks_queue_frees_cache_and_memory(setup):
    import httpx
    from lumenx_prism.comfy_idv2v import ComfyIDV2V
    _,cfg,_,_,r,_=setup;a=ComfyIDV2V(resolve(cfg,r.model_config_id));a.client.close();seen=[]
    def handle(request):
        seen.append((request.method,request.url.path))
        if request.url.path=='/free':return httpx.Response(200,content=b'')
        return httpx.Response(200,json={'queue_running':[],'queue_pending':[]} if request.url.path=='/queue' else {'devices':[{'type':'cuda','vram_free':32*1024**3}]} if request.url.path=='/system_stats' else {})
    a.client=httpx.Client(base_url='http://fake',transport=httpx.MockTransport(handle));assert a.idle()
    assert seen.count(('POST','/free'))==1 and seen.count(('GET','/system_stats'))>=4
    assert a.cache_admission['status']=='stable_observed';a.close()

def test_multiple_windows_resume_and_anchor_uses_source_index(setup):
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup,116);row=jobs.submit_idv2v(req,'multi',cfg,media,GENERATION);a=fake_adapter(setup);a.submit.side_effect=['pid0','pid1']
    IDV2VWorker(jobs,cfg,media,'before-restart',adapter_factory=lambda _:a).run_once()
    first=jobs.detail(row['id']);assert first['windows'][0]['state']=='downloaded' and first['windows'][1]['state']=='new'
    due(db,row['id']);IDV2VWorker(jobs,cfg,media,'after-restart',adapter_factory=lambda _:a).run_once()
    result=jobs.detail(row['id']);assert result['status']=='succeeded',result
    assert a.submit.call_count==2
    anchors=[args.args[0] for args in a.upload_png.call_args_list if args.args[2]=='start.png']
    assert anchors[1].name=='000035.png' and anchors[1].parent.name=='window00'
    a=next(a for a in result['result']['artifacts'] if a['role']=='generated_video')
    data=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-select_streams','v:0','-show_entries','stream=nb_read_frames','-of','json',str(media.get(a['id'])[1])]))
    assert int(data['streams'][0]['nb_read_frames'])==116


def test_style_plan_relation_is_frozen_and_checked(setup):
    db,cfg,media,jobs,_,image=setup;prep,req=seed_control(setup);pid=str(uuid4());context=Context(case_id='case',style_plan_id=pid,plan_revision=1)
    db.video_test_style_plans.insert_one({'_id':pid,'case_id':'case','frame_index':0,'revision':1,'source_video':{'id':str(req.source_video_media_id)},'selected_frame':{'media':{'id':image['id']}}})
    req=req.model_copy(update={'context':context});row=jobs.submit_idv2v(req,'plan',cfg,media,GENERATION)
    db.video_test_style_plans.update_one({'_id':pid},{'$set':{'revision':2}})
    assert jobs.submit_idv2v(req,'plan',cfg,media,GENERATION)['id']==row['id']
    with pytest.raises(ConfigError,match='style_plan_changed'):jobs.submit_idv2v(req,'another',cfg,media,GENERATION)
    assert jobs.raw(row['id'])['request']['context']['plan_revision']==1


def test_matching_control_reused_but_corrupted_files_refused(setup):
    db,cfg,media,jobs,req,_=setup;prep,_=seed_control(setup);new=jobs.submit_idv2v(req,'same-control',cfg,media,PREPARATION);a=fake_adapter(setup)
    assert IDV2VWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    r=jobs.detail(new['id']);assert r['status']=='succeeded' and r['result']['reused_from']==prep['id'];a.idle.assert_not_called()

def test_gpu_history_native_recognition_and_archive_guards(setup):
    from lumenx_prism.comfy_control import ComfyControl,GPUControl
    db,cfg,media,jobs,_,_=setup;_,req=seed_control(setup);row=jobs.submit_idv2v(req,'gen',cfg,media,GENERATION)
    db.ai_jobs.update_one({'_id':row['id']},{'$set':{'windows.0.state':'submitting','windows.0.submission_id':row['id']+':window0','windows.0.prompt_id':'native','status':'queued'}})
    task=ComfyControl(db,cfg).identify_task([0,'native',{}, {'prism_submission_id':row['id']+':window0'}],'running')
    assert task['origin']=='prism' and task['prism_job_id']==row['id']
    with pytest.raises(ConfigError,match='already_submitted'):GPUControl(db).archive_job(row['id'])
    db.ai_jobs.update_one({'_id':row['id']},{'$set':{'status':'failed'}})
    assert jobs.list(20,0,gpu_history=True,job_type=GENERATION)['items'][0]['id']==row['id']

def test_sam_spawn_definite_failure_releases_resource(setup,monkeypatch):
    db,cfg,media,jobs,req,_=setup;row=jobs.submit_idv2v(req,'prep',cfg,media,PREPARATION);a=fake_adapter(setup)
    monkeypatch.setattr('lumenx_prism.idv2v_worker.subprocess.Popen',Mock(side_effect=FileNotFoundError('python')))
    IDV2VWorker(jobs,cfg,media,'w',adapter_factory=lambda _:a).run_once()
    assert jobs.detail(row['id'])['error_code']=='idv2v_sam_start_failed'
    assert not jobs.raw(row['id']).get('process_intent') and db.ai_resources.count_documents({})==0

@pytest.mark.parametrize('empty',[False,True])
def test_preparation_cfr_conversion_and_empty_mask_receipt(setup,monkeypatch,empty):
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace
    np=pytest.importorskip('numpy',reason='NumPy is in the separate SAM runtime; optional array regression is skipped in the lightweight Prism environment')
    from lumenx_prism.idv2v_prepare import run
    _,_,media,jobs,req,_=setup;folder=media.root/'prepare-script';folder.mkdir(parents=True)
    checkpoint=folder/'checkpoint.pt';checkpoint.write_bytes(b'mock-weights')
    g=geometry(480,832,480,832);mask=np.zeros((1,1,832,480),dtype='float32')
    if not empty:mask[:,:,:600,:250]=1
    class Tensor:
        def __gt__(self,other):return self
        def cpu(self):return self
        def numpy(self):return mask.astype(bool)
    class Predictor:
        def init_state(self,video_path,**kwargs):self.count=len(list(Path(video_path).glob('*.jpg')));return {}
        def add_new_points_or_box(self,**kwargs):assert kwargs['box'].tolist()==pytest.approx(map_box(req.boxes[0].model_dump(),g))
        def propagate_in_video(self,state):
            for i in range(self.count):yield i,[1],Tensor()
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(inference_mode=nullcontext,autocast=lambda *a,**kw:nullcontext(),bfloat16='bf16'))
    monkeypatch.setitem(sys.modules,'sam2',SimpleNamespace())
    monkeypatch.setitem(sys.modules,'sam2.build_sam',SimpleNamespace(build_sam2_video_predictor=lambda *a:Predictor()))
    source,path=media.get(req.source_video_media_id)
    atomic(folder/'input.json',{'source_path':str(path),'source_sha256':source['sha256'],'sam_checkpoint':str(checkpoint),'sam_checkpoint_sha256':file_hash(checkpoint),'geometry':g,'target_fps':25,'sam_config':'mock','boxes':[b.model_dump() for b in req.boxes],'fingerprint':'test'})
    if empty:
        with pytest.raises(ValueError,match='abnormal_mask'):run(folder)
        assert json.loads((folder/'receipt.json').read_text())['state']=='failed'
    else:
        run(folder);manifest=json.loads((folder/'manifest.json').read_text());assert manifest['source_fps']=='24/1' and manifest['fps']=='25/1' and manifest['frame_count']==18
        assert json.loads((folder/'receipt.json').read_text())['state']=='completed'


# Automatic control is deliberately independent of the legacy manual script.
def test_auto_request_and_fingerprint_keep_manual_contract(setup):
    db,cfg,media,jobs,manual,_=setup
    legacy=manual.model_dump(mode='json',exclude={'control_mode','min_area_ratio','max_area_ratio','top_n','sam3_prompt','name'})
    old=jobs.submit_idv2v(manual,'manual',cfg,media,PREPARATION)
    assert jobs.raw(old['id'])['request_hash']==digest({'type':PREPARATION,'input':legacy})
    assert jobs.raw(old['id'])['workflow_snapshot']==versions()
    auto=PreparationRequest(model_config_id=manual.model_config_id,source_video_media_id=manual.source_video_media_id,control_mode='sam2_auto')
    a=jobs.submit_idv2v(auto,'auto',cfg,media,PREPARATION)
    b=jobs.submit_idv2v(auto.model_copy(update={'top_n':3}),'auto3',cfg,media,PREPARATION)
    assert a['preparation_fingerprint']!=b['preparation_fingerprint']!=old['preparation_fingerprint']
    assert jobs.raw(a['id'])['workflow_snapshot']['auto_script']==file_hash(AUTO_SCRIPT)
    assert jobs.submit_idv2v(auto,'auto',cfg,media,PREPARATION)['id']==a['id']
    with pytest.raises(ValidationError):PreparationRequest(model_config_id=manual.model_config_id,source_video_media_id=manual.source_video_media_id)
    with pytest.raises(ValidationError):PreparationRequest(**{**auto.model_dump(),'boxes':manual.boxes})
    with pytest.raises(ValidationError):PreparationRequest(**{**auto.model_dump(),'min_area_ratio':.5,'max_area_ratio':.1})


def test_auto_worker_selects_fixed_executable_and_freezes_input(setup,monkeypatch):
    db,cfg,media,jobs,manual,_=setup
    req=PreparationRequest(model_config_id=manual.model_config_id,source_video_media_id=manual.source_video_media_id,control_mode='sam2_auto')
    row=jobs.submit_idv2v(req,'auto',cfg,media,PREPARATION)
    popen=Mock(return_value=Mock(pid=9999999));monkeypatch.setattr('lumenx_prism.idv2v_worker.subprocess.Popen',popen)
    w=IDV2VWorker(jobs,cfg,media,'w',adapter_factory=lambda _:fake_adapter(setup));w.run_once()
    assert popen.call_args.args[0][1]==str(AUTO_SCRIPT.resolve())
    payload=json.loads((w.folder(row['id'])/'input.json').read_text())
    assert payload['control_mode']=='sam2_auto' and payload['top_n']==5 and payload['boxes']==[]
    due(db,row['id']);w.run_once();assert popen.call_count==1


def test_generation_carries_auto_control_version(setup):
    db,cfg,media,jobs,_,_=setup
    prep,req=seed_control(setup)
    db.ai_jobs.update_one({'_id':prep['id']},{'$set':{'request.control_mode':'sam2_auto','workflow_snapshot':versions('sam2_auto')}})
    row=jobs.submit_idv2v(req,'auto-generation',cfg,media,GENERATION)
    assert jobs.raw(row['id'])['workflow_snapshot']==versions('sam2_auto')
    # Changing automatic script/version cannot silently reuse stale control.
    db.ai_jobs.update_one({'_id':prep['id']},{'$set':{'workflow_snapshot.auto_script':'0'*64}})
    with pytest.raises(ConfigError,match='control_version_mismatch'):jobs.submit_idv2v(req,'new-auto',cfg,media,GENERATION)


def test_control_review_required_and_alias_rejection_propagates(setup):
    from lumenx_prism.style_transfer import ReviewRequest
    db,cfg,media,jobs,_,_=setup;prep,req=seed_control(setup)
    jobs.review_control(prep['id'],ReviewRequest(quality_status='pending_review',notes=''))
    assert jobs.submit_idv2v(req,'unreviewed',cfg,media,GENERATION)['status']=='queued'
    assert jobs.detail(prep['id'])['control_quality_status']=='pending_review'
    jobs.review_control(prep['id'],ReviewRequest(quality_status='accepted',notes=''))
    assert jobs.submit_idv2v(req,'approved',cfg,media,GENERATION)['status']=='queued'
    alias=str(uuid4());original=jobs.raw(prep['id']);original['_id']=alias
    original['control_origin_id']=prep['id'];original['idempotency_key']='alias';db.ai_jobs.insert_one(original)
    jobs.review_control(alias,ReviewRequest(quality_status='rejected',notes='左脸缺失'))
    assert jobs.detail(prep['id'])['control_quality_status']=='rejected'
    assert jobs.detail(alias)['control_review_notes']=='左脸缺失'
    assert jobs.submit_idv2v(req,'rejected',cfg,media,GENERATION)['status']=='queued'
    # Existing immutable generation requests remain idempotent after a later review.
    assert jobs.submit_idv2v(req,'approved',cfg,media,GENERATION)['id']


def test_control_review_requires_finished_preparation(setup):
    from lumenx_prism.style_transfer import ReviewRequest
    _,cfg,media,jobs,request,_=setup;p=jobs.submit_idv2v(request,'pending',cfg,media,PREPARATION)
    with pytest.raises(ConfigError,match='review_requires_success'):
        jobs.review_control(p['id'],ReviewRequest(quality_status='accepted',notes=''))


def test_sam3_service_fingerprint_and_gpu_group(setup):
    db,cfg,media,jobs,manual,_=setup
    services=ComfyApiConfigs(db)
    service=services.save(ComfyApiInput(name='SAM3',base_url='http://sam3:8197',resource_group='231-gpu0',min_free_vram_mb=0,memory_check_seconds=1,queue_retry_seconds=1,http_timeout_seconds=60,poll_seconds=1,execution_timeout_seconds=7200))
    db.model_comfigs.update_one({'_id':str(manual.model_config_id)},{'$set':{'parameters.sam3_api_config_id':service['id'],'parameters.sam3_checkpoint_sha256':'b'*64}})
    req=PreparationRequest(model_config_id=manual.model_config_id,source_video_media_id=manual.source_video_media_id,control_mode='sam3_person')
    row=jobs.submit_idv2v(req,'sam3',cfg,media,PREPARATION)
    assert jobs.raw(row['id'])['sam3_service_snapshot']['id']==service['id']
    assert jobs.raw(row['id'])['workflow_snapshot']['control_mode']=='sam3_person'
    assert 'http://sam3:8197' in resolve(cfg,manual.model_config_id)['parameters']['peer_base_urls']
    assert jobs.submit_idv2v(req,'sam3',cfg,media,PREPARATION)['id']==row['id']
    with pytest.raises(ValidationError):PreparationRequest(**{**req.model_dump(),'boxes':manual.boxes})
    db.comfyui_api_config.update_one({'_id':service['id']},{'$set':{'resource_group':'other-card'}})
    with pytest.raises(ConfigError,match='gpu_group_mismatch'):jobs.submit_idv2v(req,'wrong',cfg,media,PREPARATION)


def test_sam3_prompt_changes_control_fingerprint(setup):
    db, cfg, media, jobs, request, _ = setup
    config_id = str(request.model_config_id)
    config = cfg.get(config_id)
    db.model_comfigs.update_one(
        {'_id':config_id},
        {'$set':{'parameters.sam3_api_config_id':str(config['comfyui_api_config_id'])}},
    )
    body = dict(model_config_id=request.model_config_id,source_video_media_id=request.source_video_media_id,
                control_mode='sam3_person')
    fixed = PreparationRequest(**body)
    assert 'sam3_prompt' not in request_body(fixed)
    people = PreparationRequest(**body,sam3_prompt=' person:8 ')
    faces = PreparationRequest(**body,sam3_prompt='face:2')
    people_job = jobs.submit_idv2v(people,'test-people',cfg,media,PREPARATION)
    faces_job = jobs.submit_idv2v(faces,'test-faces',cfg,media,PREPARATION)
    assert people_job['request']['sam3_prompt']=='person:8'
    assert people_job['preparation_fingerprint']!=faces_job['preparation_fingerprint']
    with pytest.raises(ValidationError):
        PreparationRequest(**body,sam3_prompt='person:9')


@pytest.mark.parametrize('duration, accepted', [(12, True), (30, True), (30.04, False)])
def test_mask_test_duration_limit_does_not_extend_generation_controls(setup, duration, accepted):
    db, cfg, media, jobs, manual, _ = setup
    config = cfg.get(str(manual.model_config_id))
    db.model_comfigs.update_one(
        {'_id': config['_id']},
        {'$set': {'parameters.sam3_api_config_id': str(config['comfyui_api_config_id'])}},
    )
    media.collection.update_one({'_id': str(manual.source_video_media_id)}, {'$set': {'duration_seconds': duration}})
    control = PreparationRequest(model_config_id=manual.model_config_id,
                                 source_video_media_id=manual.source_video_media_id, control_mode='sam3_person')
    mask_test = control.model_copy(update={'sam3_prompt': 'person:2'})
    with pytest.raises(ConfigError, match='idv2v_source_too_long'):
        jobs.submit_idv2v(control, 'generation-control', cfg, media, PREPARATION)
    if accepted:
        assert jobs.submit_idv2v(mask_test, 'mask-test', cfg, media, PREPARATION)['id']
    else:
        with pytest.raises(ConfigError, match='idv2v_source_too_long'):
            jobs.submit_idv2v(mask_test, 'mask-test', cfg, media, PREPARATION)


def test_existing_sam3_workflow_snapshot_remains_usable():
    for old_hash in LEGACY_SAM3_SCRIPT_HASHES:
        snapshot = {**versions('sam3_person'),'sam3_script':old_hash}
        assert workflow_matches(snapshot)
        assert not workflow_matches({**snapshot,'workflow':'unexpected'})


def test_mask_test_history_filters_and_paginates_newest_first(setup, monkeypatch):
    db, cfg, media, jobs, request, _ = setup
    config_id = str(request.model_config_id)
    config = cfg.get(config_id)
    db.model_comfigs.update_one({'_id':config_id},
                                {'$set':{'parameters.sam3_api_config_id':str(config['comfyui_api_config_id'])}})
    body = dict(model_config_id=request.model_config_id,source_video_media_id=request.source_video_media_id,
                control_mode='sam3_person')
    ids = []
    start = utcnow()
    for index, prompt in enumerate(('person:8','face:2','person:2',None)):
        item = jobs.submit_idv2v(PreparationRequest(**body,sam3_prompt=prompt),f'history-{index}',cfg,media,PREPARATION)
        db.ai_jobs.update_one({'_id':item['id']},{'$set':{'created_at':start+timedelta(seconds=index)}})
        ids.append(item['id'])
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
    monkeypatch.setitem(app.dependency_overrides,get_jobs,lambda:jobs)
    with TestClient(app) as client:
        first = client.get('/v1/idv2v/preparations?mask_tests_only=true&limit=2').json()
        second = client.get('/v1/idv2v/preparations?mask_tests_only=true&limit=2&offset=2').json()
        general = client.get('/v1/idv2v/preparations').json()
    assert first['total']==second['total']==3
    assert [item['id'] for item in first['items']]==[ids[2],ids[1]]
    assert [item['id'] for item in second['items']]==[ids[0]]
    assert [item['id'] for item in general['items']]==ids[::-1]


def test_sam3_cleanup_fills_internal_gap_without_merging_people_or_padding():
    np = pytest.importorskip('numpy')
    pytest.importorskip('scipy')
    from lumenx_prism.idv2v_sam3_prepare import clean_subject_mask
    g = geometry(320,180,160,100)
    mask = np.zeros((100,160),dtype=bool)
    mask[16:95,15:60] = True
    mask[16:95,90:150] = True
    mask[30:55,25:45] = False
    mask[:5] = True
    result = clean_subject_mask(mask,g)
    assert result[30:55,25:45].all()
    assert not result[:,65:85].any()
    assert not result[:5].any() and not result[95:].any()
    assert (result | ~mask)[5:95].all()


def test_sam3_multi_concept_budget():
    from lumenx_prism.idv2v_sam3_prepare import sam3_object_limit
    assert sam3_object_limit('face:2, white shirt:1')==3
    assert sam3_object_limit('face:2, white shirt')==3
    assert sam3_object_limit('person:8')==8
    with pytest.raises(ValueError, match='之和'):
        sam3_object_limit('person:8, face:1')


def test_sam3_mask_test_default_and_custom_names(setup):
    db, cfg, media, jobs, request, _ = setup
    config_id = str(request.model_config_id)
    config = cfg.get(config_id)
    db.model_comfigs.update_one({'_id':config_id},
                                {'$set':{'parameters.sam3_api_config_id':str(config['comfyui_api_config_id'])}})
    body=dict(model_config_id=request.model_config_id,source_video_media_id=request.source_video_media_id,
              control_mode='sam3_person',sam3_prompt='face:2, white shirt:1')
    automatic=jobs.submit_idv2v(PreparationRequest(**body),'automatic-name',cfg,media,PREPARATION)
    manual=jobs.submit_idv2v(PreparationRequest(**body,name=' 双人脸和衬衫 '),'manual-name',cfg,media,PREPARATION)
    assert automatic['display_title']==mask_test_title(body['sam3_prompt'],automatic['created_at'])
    assert 'name' not in automatic['request']
    assert manual['display_title']==manual['request']['name']=='双人脸和衬衫'
    assert automatic['preparation_fingerprint']==manual['preparation_fingerprint']
