import io,json,shutil,subprocess
from uuid import uuid4
from unittest.mock import Mock
import pytest
from PIL import Image
from pydantic import ValidationError
from fastapi.testclient import TestClient
from test_production import setup
from lumenx_prism.h3_standalone import H3StandaloneInput,build,frame_count,references
from lumenx_prism.h3_reference_media import put_reference
from lumenx_prism.h3_versions import update_task,versions
from lumenx_prism.h3_requests import H3ReferenceInput
from lumenx_prism.comfy_videos import snapshot,ComfyVideos
from lumenx_prism.comfy_control import GPUControl
from lumenx_prism.production_worker import ProductionWorker
from lumenx_prism.model_configs import ConfigError
from lumenx_prism.api import app,get_jobs,get_model_configs,get_media


def image(media,color='red',size=(64,64)):
    f=io.BytesIO();Image.new('RGB',size,color).save(f,format='PNG');return media.put(f.getvalue())


def request(mode='t2v',**values):return H3StandaloneInput(mode=mode,prompt='integrated_multimodal_description: a quiet room. Audio: quiet wind.',**values)


@pytest.mark.parametrize('seconds,frames',[(4,107),(5,124),(8,192),(15,362)])
def test_frames_align_to_actual_17k_plus5_grid(seconds,frames):
    assert frame_count(seconds)==frames and frames%17==5 and frames>=round(seconds*24)


@pytest.mark.parametrize('values',[{'width':1345},{'width':2048,'height':2048},{'width':True},{'duration_seconds':float('nan')},{'steps':0},{'seed':2**53},{'seed':True},{'reference_media_ids':[uuid4()]},{'first_frame_media_id':uuid4()}])
def test_t2v_invalid_inputs(values):
    with pytest.raises(ValidationError):request(**values)


def test_mode_specific_reference_contracts():
    id=uuid4()
    with pytest.raises(ValidationError):request('fl2va')
    with pytest.raises(ValidationError):request('fl2va',last_frame_media_id=id)
    with pytest.raises(ValidationError):request('ref2va')
    with pytest.raises(ValidationError):request('ref2va',reference_media_ids=[id,id])
    with pytest.raises(ValidationError):request('ref2va',reference_audio_media_ids=[uuid4() for _ in range(4)])
    assert request('fl2va',first_frame_media_id=id,last_frame_media_id=id).input_media_ids==[id,id]


@pytest.mark.parametrize('last',[False,True])
def test_fl2va_graph_uses_dedicated_model_and_correct_frame_roles(last):
    p=request('fl2va',first_frame_media_id=uuid4(),last_frame_media_id=uuid4() if last else None,generate_audio=False,steps=12,seed=5)
    g=build(p.model_dump(mode='json'),p.prompt,['first.png','last.png'] if last else ['first.png'],'job')
    assert 'fl2va' in g['6']['inputs']['unet_name']
    assert g['104']['class_type']=='MiniMaxH3ImageToVideo'
    assert g['104']['inputs']['first_frame']==['200',0]
    assert ('last_frame' in g['104']['inputs']) is last
    assert g['104']['inputs']['length']==124 and 'audio' not in g['91']['inputs']
    assert g['15']['inputs']['noise_seed']==5 and g['9']['inputs']['steps']==12


def test_multimodal_graph_wires_image_video_paired_audio_and_standalone_audio():
    p=request('ref2va',reference_media_ids=[uuid4()],reference_audio_media_ids=[uuid4()],video_references=[{'media_id':uuid4(),'use_audio':True}],ref_image_size='max')
    g=build(p.model_dump(mode='json'),p.prompt,['pic.png','clip.mp4','voice.wav'],'job');e=g['104']['inputs']
    assert g['104']['class_type']=='MiniMaxH3ReferenceToVideo'
    assert 'ref2va' in g['6']['inputs']['unet_name'] and e['audio_vae']==['24',0]
    assert e['ref_images.ref_image_0']==['200',0]
    assert e['ref_videos.ref_video_0']==['203',0] and e['ref_video_audios.ref_video_audio_0']==['203',1]
    assert g['202']['class_type']=='LoadVideo' and g['203']['class_type']=='GetVideoComponents'
    assert e['ref_audios.ref_audio_0']==['204',0] and g['204']['inputs']['audio']=='voice.wav'
    assert g['91']['inputs']['audio']==['23',0] and e['ref_image_size']=='max'
    assert snapshot(p.model_dump())!=snapshot()


@pytest.fixture
def av_files(tmp_path):
    if not shutil.which('ffmpeg'):pytest.skip('ffmpeg unavailable')
    audio=tmp_path/'a.wav';video=tmp_path/'v.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','sine=frequency=220:duration=2','-c:a','pcm_s16le',str(audio)],check=True)
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=30:d=2','-i',str(audio),'-shortest','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(video)],check=True)
    return audio.read_bytes(),video.read_bytes()


def test_reference_upload_normalizes_preserves_source_and_checks_hash(setup,av_files):
    _,_,_,media,*_=setup;audio,video=av_files
    a=put_reference(media,audio,'audio');v=put_reference(media,video,'video')
    assert a['kind']=='audio' and v['fps']=='24/1' and v['has_audio']
    assert v['source_sha256']!=v['sha256']
    assert 'relative_path' not in a and 'source_relative_path' not in v
    p=request('ref2va',video_references=[{'media_id':v['id'],'use_audio':True}],reference_audio_media_ids=[a['id']])
    refs=references(p,media);assert [r['kind'] for r in refs]==['video','audio']
    _,path=media.get(a['id']);path.write_bytes(b'tampered')
    with pytest.raises(ConfigError,match='media_content_changed'):references(p,media)


def test_invalid_or_wrong_kind_media_cannot_submit(setup):
    _,jobs,cfg,media,*_=setup;a=image(media)
    with pytest.raises(ConfigError,match='decode_failed'):put_reference(media,b'invalid','video')
    with pytest.raises(ConfigError,match='kind_mismatch'):jobs.submit_new('video_generation',request('ref2va',reference_audio_media_ids=[a['id']]),'bad',cfg,media)
    assert jobs.collection.count_documents({'idempotency_key':'bad'})==0


def test_saved_jobs_mode_history_and_in_place_versions(setup):
    db,jobs,cfg,media,*_=setup;a=image(media);p=request()
    j=jobs.submit_new('video_generation',p,'t2v',cfg,media);stamp=jobs.get(j['id'])['created_at']
    assert j['reference_snapshot']==[] and j['workflow_snapshot']['version']=='h3-t2v-standalone-v1'
    assert jobs.submit_new('video_generation',p,'t2v',cfg,media)['id']==j['id']
    r=jobs.submit_new('video_generation',request('ref2va',reference_media_ids=[a['id']]),'ref',cfg,media)
    legacy=jobs.submit_new('video_generation',H3ReferenceInput(prompt='legacy',reference_media_ids=[a['id']]),'legacy',cfg,media)
    assert jobs.list(20,0,video_mode='t2v')['total']==1
    assert jobs.list(20,0,video_mode='ref2va')['items'][0]['id']==r['id']
    assert jobs.list(20,0,video_mode='director_ref2va')['items'][0]['id']==legacy['id']
    GPUControl(db).pause();GPUControl(db).job_pause(j['id'],True)
    changed=update_task(jobs,j['id'],request(steps=12),'updated',1,cfg,media)
    assert changed['id']==j['id'] and changed['input_revision']==2 and changed['created_at']==stamp
    assert changed['scheduling_paused'] and GPUControl(db).paused()
    assert versions(db,j['id'])['items'][0]['request']['steps']==12
    with pytest.raises(ConfigError,match='mode_mismatch'):update_task(jobs,j['id'],request('ref2va',reference_media_ids=[a['id']]),'cross-mode',2,cfg,media)


@pytest.mark.parametrize('mode,generate_audio',[('t2v',True),('t2v',False),('fl2va',True),('ref2va',True)])
def test_worker_executes_mode_and_preserves_gpu_pause(setup,monkeypatch,mode,generate_audio):
    db,jobs,cfg,media,*_=setup;a=image(media,size=(256,256))
    values={'first_frame_media_id':a['id']} if mode=='fl2va' else {'reference_media_ids':[a['id']]} if mode=='ref2va' else {}
    p=request(mode,generate_audio=generate_audio,**values);j=jobs.submit_new('video_generation',p,'run-'+mode,cfg,media)
    adapter=Mock();adapter.idle.return_value=True;adapter.upload.return_value='ref.png';adapter.submit.return_value='pid'
    adapter.history.return_value={'status':{'completed':True,'status_str':'success'},'outputs':{'92':{'videos':[{'filename':'out.mp4'}]}}}
    adapter.actual_model='h3';adapter.usage=None
    def cleanup():
        assert db.ai_resources.find_one({'job_id':j['id']})
        return {'status':'cleanup_error','error':'ConnectError'}
    adapter.cleanup.side_effect=cleanup
    monkeypatch.setattr('lumenx_prism.production_worker.put_video',lambda *a,**kw:{'id':'out','has_audio':generate_audio})
    worker=ProductionWorker(jobs,cfg,media,'modes',['video_generation'],adapter_factory=lambda _:adapter)
    GPUControl(db).pause();assert worker.run_once() is False
    GPUControl(db).resume();assert worker.run_once()
    out=jobs.get(j['id']);assert out['status']=='succeeded',out
    assert out['result']['mode']==mode and out['result']['frame_count']==124
    assert adapter.submit.call_args.args[0]['104']['class_type']==('MiniMaxH3ReferenceToVideo' if mode=='ref2va' else 'MiniMaxH3ImageToVideo')
    adapter.cleanup.assert_called_once()
    assert out['cache_cleanup']['status']=='cleanup_error'
    calls=[call[0] for call in adapter.method_calls]
    assert calls.index('history')<calls.index('cleanup')<calls.index('download')
    assert not db.ai_resources.find_one()


def test_fl2va_precise_http_and_worker_export(setup, monkeypatch, tmp_path):
    _,jobs,cfg,media,*_=setup
    first=image(media,size=(319,255))
    last=image(media,'blue',size=(320,256))
    payload={'mode':'fl2va','prompt':'The scene changes from red to blue.','duration_seconds':2.32,
             'output_fps':25,'first_frame_media_id':first['id'],'last_frame_media_id':last['id']}
    monkeypatch.setenv('AI_SERVICE_API_KEY','h3-test')
    monkeypatch.setitem(app.dependency_overrides,get_jobs,lambda:jobs)
    monkeypatch.setitem(app.dependency_overrides,get_model_configs,lambda:cfg)
    monkeypatch.setitem(app.dependency_overrides,get_media,lambda:media)
    url='/v1/videos/h3/fl2va/jobs'
    with TestClient(app) as client:
        client.headers.update({'Authorization':'Bearer h3-test','Idempotency-Key':'exact-fl2va'})
        response=client.post(url,json=payload)
        assert response.status_code==202,response.text
        job=response.json()
        assert (job['request']['width'],job['request']['height'])==(319,255)
        assert client.post(url,json=payload).json()['id']==job['id']
        assert client.post(url,json={**payload,'width':320}).status_code==422
        assert client.post(url,json={**payload,'duration_seconds':0.04}).status_code==422
        assert client.post(url,json={**payload,'mode':'t2v'}).status_code==422
        response=client.post(url+'/'+job['id']+'/update',json=payload,
                             headers={'Idempotency-Key':'exact-update','X-Input-Revision':'1'})
        assert response.status_code==200,response.text
        assert response.json()['request']['output_fps']==25

    source=tmp_path/'native.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=black:s=320x256:r=24',
                    '-f','lavfi','-i','sine=frequency=220:duration=2.333333',
                    '-vf',"drawbox=color=red:t=fill:enable='eq(n,0)',drawbox=color=blue:t=fill:enable='eq(n,55)'",
                    '-frames:v','56','-c:v','libx264','-c:a','aac',str(source)],check=True)
    adapter=Mock()
    adapter.idle.return_value=True
    adapter.upload.side_effect=['first.png','last.png']
    adapter.submit.return_value='pid'
    adapter.history.return_value={'status':{'completed':True,'status_str':'success'},
                                  'outputs':{'92':{'videos':[{'filename':'native.mp4'}]}}}
    adapter.download.return_value=source.read_bytes()
    ProductionWorker(jobs,cfg,media,'exact',['video_generation'],adapter_factory=lambda _:adapter).run_once()
    row=jobs.get(job['id'])
    assert row['status']=='succeeded',row.get('error_code')
    graph=adapter.submit.call_args.args[0]
    assert (graph['104']['inputs']['width'],graph['104']['inputs']['height'],graph['104']['inputs']['length'])==(320,256,56)
    assert graph['91']['inputs']['fps']==24
    result=row['result']
    artifact=result['artifacts'][0]
    assert (result['fps'],result['frame_count'])==(25,58)
    assert (artifact['width'],artifact['height'],artifact['duration_seconds'],artifact['frame_count'],artifact['has_audio'])==(319,255,2.32,58,True)
    _,filepath=media.get(artifact['id'])
    data=subprocess.check_output(['ffmpeg','-v','error','-i',str(filepath),'-vf',"select='eq(n,0)+eq(n,57)',scale=2:2",
                                  '-vsync','0','-f','rawvideo','-pix_fmt','rgb24','pipe:1'])
    assert len(data)==24
    assert data[0]>220 and data[2]<20
    assert data[12]<20 and data[14]>220


def test_api_mode_auth_upload_validation_and_history(setup,monkeypatch):
    _,jobs,cfg,media,*_=setup;monkeypatch.setenv('AI_SERVICE_API_KEY','test-token')
    app.dependency_overrides[get_jobs]=lambda:jobs;app.dependency_overrides[get_model_configs]=lambda:cfg;app.dependency_overrides[get_media]=lambda:media
    try:
        with TestClient(app) as c:
            for mode in ('t2v','fl2va','ref2va'):assert c.get('/tools/h3-'+mode).status_code==200
            data=request().model_dump(mode='json');url='/v1/videos/h3/t2v/jobs'
            assert c.post(url,json=data,headers={'Idempotency-Key':'api'}).status_code==401
            c.headers['Authorization']='Bearer test-token'
            j=c.post(url,json=data,headers={'Idempotency-Key':'api'});assert j.status_code==202,j.text
            assert c.get('/v1/jobs?video_mode=t2v').json()['total']==1
            assert c.post('/v1/videos/h3/fl2va/jobs',json=data,headers={'Idempotency-Key':'mismatch'}).status_code==422
            assert c.get('/v1/videos/h3/ref2va/jobs/'+j.json()['id']+'/versions').status_code==404
            assert c.post('/v1/media/references/audio',files={'file':('bad.wav',b'bad','audio/wav')}).status_code==422
    finally:app.dependency_overrides.clear()
