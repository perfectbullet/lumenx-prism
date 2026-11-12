"""Mocked providers; durable state, no-auth configuration, isolation and recovery."""
import hashlib
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_production import setup
from lumenx_prism.api import app, get_jobs, get_model_configs, get_media
from lumenx_prism.identity_calibration import CalibrationInput, FaceFusionClient
from lumenx_prism.identity_detection import IdentityDetectionInput
from lumenx_prism.identity_source import IdentitySource
from lumenx_prism.jobs import utcnow
from lumenx_prism.model_configs import ModelConfigInput, ConfigError
from lumenx_prism.production_worker import ProductionWorker
from lumenx_prism.worker import Worker


def video(media, name='source', content=b'video'):
    id = str(uuid4()); relative = name + '-' + id + '.mp4'
    (media.root / relative).write_bytes(content)
    row = {'_id': id, 'id': id, 'kind': 'video', 'mime_type': 'video/mp4', 'width': 64, 'height': 64,
           'duration_seconds': 2., 'fps': '24/1', 'has_audio': True, 'size_bytes': len(content),
           'sha256': hashlib.sha256(content).hexdigest(), 'relative_path': relative, 'created_at': utcnow()}
    media.collection.insert_one(row)
    return media.public(row)


def report(score=.2):
    return {'samples': [{'timestamp_seconds': 0, 'status': 'suspected_mismatch' if score < .4 else 'matched',
        'similarity': score, 'face_boxes': [{'left': .2, 'top': .2, 'width': .5, 'height': .5, 'similarity': score, 'matched': score >= .4}]}],
        'reference_selection': {'detected_faces': 1}, 'anomaly_intervals': [], 'sample_interval_seconds': 1, 'artifacts': []}


@pytest.fixture
def calibration(setup, monkeypatch):
    db, jobs, configs, media, *_ = setup
    detector = configs.save(ModelConfigInput(name='detector', kind='video', provider='insightface', protocol='custom_http',
        model='buffalo_l', base_url='http://identity', api_key='mock'))
    fusion = configs.save(ModelConfigInput(name='FaceFusion', kind='video', provider='facefusion', protocol='custom_http',
        model='hyperswap_1a_256', base_url='http://fusion', parameters={'poll_seconds': .1, 'timeout_seconds': 60}))
    original = video(media)
    reference = next(media.collection.find({'kind':'image'}))['id']
    source = jobs.submit_new('identity_detection', IdentityDetectionInput(video_media_id=original['id'],
        reference_media_id=reference, model_config_id=detector['id']), 'before', configs, media)
    db.ai_jobs.update_one({'_id':source['id']}, {'$set':{'status':'succeeded', 'result':report(), 'finished_at':utcnow()}})
    payload = CalibrationInput(source_detection_job_id=source['id'], model_config_id=fusion['id'], single_subject_confirmed=True)
    return db, jobs, configs, media, detector, fusion, original, source, payload


class Fusion:
    uploads = []
    submits = []
    external_status = 'queued'
    timeout_once = False
    external_id = str(uuid4())
    def __init__(self, config): pass
    def upload(self, media, ref):
        self.uploads.append(ref['id']); return str(uuid4())
    def submit(self, payload, key):
        self.submits.append((payload, key))
        if type(self).timeout_once:
            type(self).timeout_once = False
            raise httpx.ReadTimeout('accepted externally; response lost')
        return {'id':self.external_id}
    def job(self, id): return {'id':id, 'status':self.external_status, 'execution_seconds':1.2}
    def logs(self, id): return {'lines':getattr(self,'external_logs',[])}
    def download(self, id): return b'candidate'
    def close(self): pass


def advance(db, worker, id):
    db.ai_jobs.update_one({'_id':id}, {'$set':{'not_before':utcnow() - timedelta(seconds=1)}})
    assert worker.run_once()


def wire(calibration, monkeypatch):
    db, jobs, configs, media, *_ = calibration
    Fusion.uploads=[];Fusion.submits=[];Fusion.external_status='queued';Fusion.timeout_once=False;Fusion.external_logs=[]
    monkeypatch.setattr('lumenx_prism.identity_calibration.FaceFusionClient', Fusion)
    monkeypatch.setattr('lumenx_prism.identity_calibration.put_video', lambda media, blob, job, key: video(media,'candidate',blob))
    return ProductionWorker(jobs, configs, media, 'calibration-test', ['identity_calibration'])


def test_durable_chain_and_explicit_choice(calibration, monkeypatch):
    db,jobs,configs,media,detector,fusion,original,source,payload=calibration
    worker=wire(calibration,monkeypatch)
    parent=jobs.submit_new('identity_calibration',payload,'calibrate',configs,media)
    assert worker.run_once()
    saved=jobs.get(parent['id']);assert saved['status']=='queued'
    assert saved['calibration_state']['external_job_id']==Fusion.external_id
    assert len(Fusion.uploads)==2 and len(Fusion.submits)==1
    assert not db.ai_resources.find_one(), 'calibration must not hold a ComfyUI GPU lock'
    Fusion.external_status='succeeded';advance(db,worker,parent['id'])
    saved=jobs.get(parent['id']);child_id=saved['calibration_state']['candidate_detection_job_id']
    child=jobs.get(child_id);assert child['type']=='identity_detection'
    assert child['request']['reference_media_id']==source['request']['reference_media_id']
    db.ai_jobs.update_one({'_id':child_id},{'$set':{'status':'succeeded','result':report(.9)}})
    advance(db,worker,parent['id']);out=jobs.get(parent['id'])
    assert out['status']=='succeeded' and out['result']['before']['samples'][0]['similarity']==.2
    assert out['result']['after']['samples'][0]['similarity']==.9
    assert not out.get('calibration_choice')
    assert len(Fusion.uploads)==2 and len(Fusion.submits)==1
    app.dependency_overrides[get_jobs]=lambda:jobs
    monkeypatch.setenv('AI_SERVICE_API_KEY','test-token')
    try:
        with TestClient(app) as client:
            url='/v1/videos/identity-calibration/jobs/'+parent['id']+'/choice'
            assert client.put(url,json={'choice':'candidate'}).status_code==401
            client.headers['Authorization']='Bearer test-token'
            picked=client.put(url,json={'choice':'candidate'});assert picked.status_code==200,picked.text
            assert picked.json()['calibration_choice']['media_id']==out['result']['artifacts'][0]['id']
            keep=client.put(url,json={'choice':'original'});assert keep.json()['calibration_choice']['media_id']==original['id']
    finally: app.dependency_overrides.clear()
    assert jobs.get(source['id'])['result']==report(), 'source detection is immutable'


def test_timeout_then_reclaim_reuses_external_key_and_uploaded_media(calibration,monkeypatch):
    db,jobs,configs,media,*_,payload=calibration;worker=wire(calibration,monkeypatch)
    Fusion.timeout_once=True
    parent=jobs.submit_new('identity_calibration',payload,'resume',configs,media)
    assert worker.run_once()
    assert len(Fusion.uploads)==2 and len(Fusion.submits)==1
    # Simulate an expired lease after a process crash; another consumer resumes the persisted state.
    db.ai_jobs.update_one({'_id':parent['id']},{'$set':{'status':'running','lease_until':utcnow()-timedelta(seconds=1)}})
    assert worker.run_once()
    assert len(Fusion.uploads)==2 and len(Fusion.submits)==2
    assert Fusion.submits[0]==Fusion.submits[1]
    assert jobs.get(parent['id'])['calibration_state']['external_job_id']==Fusion.external_id


def test_api_idempotency_and_single_subject_gate(calibration,monkeypatch):
    db,jobs,configs,media,*_,source,payload=calibration
    monkeypatch.setenv('AI_SERVICE_API_KEY','token')
    app.dependency_overrides[get_jobs]=lambda:jobs;app.dependency_overrides[get_model_configs]=lambda:configs;app.dependency_overrides[get_media]=lambda:media
    try:
        with TestClient(app,headers={'Authorization':'Bearer token'}) as client:
            url='/v1/videos/identity-calibration/jobs';body=payload.model_dump(mode='json')
            a=client.post(url,json=body,headers={'Idempotency-Key':'same'});assert a.status_code==202,a.text
            assert client.post(url,json=body,headers={'Idempotency-Key':'same'}).json()['id']==a.json()['id']
            assert client.post(url,json={**body,'single_subject_confirmed':False},headers={'Idempotency-Key':'bad'}).status_code==422
            db.ai_jobs.update_one({'_id':source['id']},{'$set':{'result.reference_selection.detected_faces':3}})
            rejected=client.post(url,json=body,headers={'Idempotency-Key':'multi'})
            assert rejected.status_code==422 and rejected.json()['detail']['code']=='calibration_single_reference_required'
    finally:app.dependency_overrides.clear()


def test_facefusion_never_sends_authentication(monkeypatch):
    seen=[]
    def handle(request):
        seen.append(request)
        assert 'authorization' not in request.headers
        return httpx.Response(200,json={'id':str(uuid4()),'status':'queued'})
    real=httpx.Client
    monkeypatch.setattr('lumenx_prism.identity_calibration.httpx.Client',lambda **kw:real(transport=httpx.MockTransport(handle),**kw))
    client=FaceFusionClient({'base_url':'http://fusion','parameters':{},'api_key':'must-not-leak'})
    try:client.submit({'test':1},'stable');client.job(str(uuid4()))
    finally:client.close()
    assert len(seen)==2 and seen[0].headers['idempotency-key']=='stable'


def test_worker_isolation(calibration):
    _,jobs,configs,media,*_=calibration
    calibration_worker=Worker(jobs,configs,media=media,capabilities='calibration')
    detector_worker=Worker(jobs,configs,media=media,capabilities='identity')
    assert calibration_worker.production_worker.kinds==['identity_calibration']
    assert detector_worker.production_worker.kinds==['identity_detection']


def test_facefusion_config_requires_no_key_and_other_providers_stay_protected(calibration):
    _,_,configs,*_=calibration
    with pytest.raises(ValueError):ModelConfigInput(name='bad',kind='video',provider='facefusion',protocol='custom_http',model='hyperswap_1a_256',base_url='http://fusion',api_key='not-allowed')
    with pytest.raises(ConfigError,match='model_api_key_required'):
        configs.save(ModelConfigInput(name='other',kind='video',provider='other',protocol='custom_http',model='x',base_url='http://other'))


def test_saved_crop_provenance_and_invalid_crop(calibration):
    _,jobs,configs,media,detector,_,original,source,_=calibration
    reference_id=source['request']['reference_media_id']
    provenance=IdentitySource(original_reference_media_id=reference_id,character_name='人物 A',crop_box={'x':1,'y':1,'width':30,'height':30})
    request=IdentityDetectionInput(video_media_id=original['id'],reference_media_id=reference_id,model_config_id=detector['id'],source=provenance)
    row=jobs.submit_new('identity_detection',request,'with-source',configs,media)
    assert row['request']['source']['character_name']=='人物 A'
    assert row['request']['source']['original_reference_media_id']==reference_id
    request=request.model_copy(update={'source':provenance.model_copy(update={'crop_box':provenance.crop_box.model_copy(update={'width':1000})})})
    with pytest.raises(ConfigError,match='identity_crop_invalid'):jobs.submit_new('identity_detection',request,'bad-crop',configs,media)


def test_facefusion_cannot_switch_to_keyed_provider_without_a_key(calibration):
    _,_,configs,_,_,fusion,*_=calibration
    changed=ModelConfigInput(name='other',kind='video',provider='other',protocol='custom_http',model='x',base_url='http://other',revision=fusion['revision'])
    with pytest.raises(ConfigError,match='model_api_key_required'):
        configs.save(changed,fusion['id'])


def test_h3_source_requires_exact_video_version_and_picture(calibration):
    db,jobs,configs,media,detector,_,original,source,_=calibration
    reference=source['request']['reference_media_id'];h3_id=str(uuid4())
    db.ai_jobs.insert_one({'_id':h3_id,'type':'video_generation','status':'succeeded','created_at':utcnow(),
        'request':{'prompt_mode':'raw','engine':'standalone','mode':'ref2va','reference_media_ids':[reference]},
        'result':{'artifacts':[{'id':original['id']}]}})
    provenance=IdentitySource(origin='h3',h3_job_id=h3_id,input_revision=1,reference_media_ids=[reference],
        original_reference_media_id=reference,picture_number=1,character_name='人物 A')
    request=IdentityDetectionInput(video_media_id=original['id'],reference_media_id=reference,model_config_id=detector['id'],source=provenance)
    assert jobs.submit_new('identity_detection',request,'h3-source-valid',configs,media)['request']['source']['input_revision']==1
    for key,changes in [('wrong-version',{'input_revision':2}),('wrong-picture',{'picture_number':2}),('wrong-order',{'reference_media_ids':[]})]:
        bad=request.model_copy(update={'source':provenance.model_copy(update=changes)})
        with pytest.raises(ConfigError,match='identity_source_mismatch'):
            jobs.submit_new('identity_detection',bad,key,configs,media)
    bad=request.model_copy(update={'video_media_id':uuid4()})
    with pytest.raises(ConfigError,match='identity_source_mismatch'):
        jobs.submit_new('identity_detection',bad,'wrong-video',configs,media)


@pytest.mark.parametrize('clip',[{'start_seconds':-1,'end_seconds':2},{'start_seconds':0,'end_seconds':1},
    {'start_seconds':3,'end_seconds':2},{'start_seconds':float('nan'),'end_seconds':4}])
def test_clip_rejects_invalid_times(calibration,clip):
    *_,payload=calibration
    with pytest.raises(ValueError):CalibrationInput.model_validate({**payload.model_dump(), 'clip':clip})


def test_clip_bounds_reference_frame_and_old_idempotency(calibration):
    import json
    db,jobs,configs,media,*_,payload=calibration
    old=payload.model_dump(mode='json');old.pop('clip');old.pop('reference_media_id');old.pop('reference_crop');old.pop('reference_frame_mode')
    expected=hashlib.sha256(json.dumps({'type':'identity_calibration','input':old},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    assert jobs.digest('identity_calibration',payload)==expected
    request=CalibrationInput.model_validate({**old,'clip':{'start_seconds':0,'end_seconds':3}})
    with pytest.raises(ConfigError,match='calibration_clip_out_of_bounds'):
        jobs.submit_new('identity_calibration',request,'out-of-range',configs,media)
    request=CalibrationInput.model_validate({**old,'clip':{'start_seconds':0,'end_seconds':2},'reference_frame_number':48,'reference_frame_mode':'manual'})
    with pytest.raises(ConfigError,match='calibration_reference_frame_invalid'):
        jobs.submit_new('identity_calibration',request,'out-of-frame',configs,media)


def segment_worker(calibration,monkeypatch):
    db,jobs,configs,media,*_,payload=calibration
    worker=wire(calibration,monkeypatch);extractions=[]
    def cut(media,ref,clip,id):
        segment=video(media,'segment',b'segment');extractions.append(segment['id']);return segment
    monkeypatch.setattr('lumenx_prism.identity_calibration.extract_segment',cut)
    request=CalibrationInput.model_validate({**payload.model_dump(),'clip':{'start_seconds':0,'end_seconds':2}})
    return worker,request,extractions


def test_segment_detected_before_external_upload_and_resumes_without_recropping(calibration,monkeypatch):
    db,jobs,configs,media,_,_,original,source,_=calibration
    # A whole-source report with multiple faces must not prevent isolating a single-person clip.
    db.ai_jobs.update_one({'_id':source['id']},{'$set':{'result.samples.0.face_boxes':[{},{}]}})
    worker,payload,extractions=segment_worker(calibration,monkeypatch)
    parent=jobs.submit_new('identity_calibration',payload,'segment-pipeline',configs,media)
    assert worker.run_once();row=jobs.get(parent['id']);baseline_id=row['calibration_state']['segment_detection_job_id']
    assert not Fusion.uploads and not Fusion.submits
    assert jobs.get(baseline_id)['request']['video_media_id']==extractions[0]
    assert 'source' not in jobs.get(baseline_id)['request'] or jobs.get(baseline_id)['request']['source'] is None
    advance(db,worker,parent['id']);assert len(extractions)==1
    db.ai_jobs.update_one({'_id':baseline_id},{'$set':{'status':'succeeded','result':report(.6)}})
    advance(db,worker,parent['id']);assert Fusion.uploads[-1]==extractions[0]
    Fusion.external_status='succeeded';advance(db,worker,parent['id'])
    child_id=jobs.get(parent['id'])['calibration_state']['candidate_detection_job_id']
    db.ai_jobs.update_one({'_id':child_id},{'$set':{'status':'succeeded','result':report(.9)}})
    advance(db,worker,parent['id']);result=jobs.get(parent['id'])['result']
    assert result['original_video_media_id']==extractions[0]!=original['id']
    assert result['source_video_media_id']==original['id']
    assert result['source_range']=={'start_seconds':0.,'end_seconds':2.}
    assert result['baseline_detection_job_id']==baseline_id
    assert result['before']==report(.6) and result['after']==report(.9)
    assert len(extractions)==1 and len(Fusion.submits)==1
    assert jobs.get(source['id'])['request']['video_media_id']==original['id']


@pytest.mark.parametrize('status,bad_report,code',[
    ('succeeded',{'samples':[{'face_boxes':[{},{}]}],'reference_selection':{'detected_faces':1}},'calibration_multiple_people_unsupported'),
    ('succeeded',{'samples':[],'reference_selection':{'detected_faces':1}},'calibration_target_face_missing'),
    ('failed',None,'calibration_segment_detection_failed')])
def test_segment_rejects_unsafe_or_failed_detection_before_facefusion(calibration,monkeypatch,status,bad_report,code):
    db,jobs,configs,media,*_=calibration;worker,payload,_=segment_worker(calibration,monkeypatch)
    parent=jobs.submit_new('identity_calibration',payload,'segment-invalid',configs,media)
    assert worker.run_once();child=jobs.get(parent['id'])['calibration_state']['segment_detection_job_id']
    db.ai_jobs.update_one({'_id':child},{'$set':{'status':status,'result':bad_report}})
    advance(db,worker,parent['id']);row=jobs.get(parent['id'])
    assert row['status']=='failed' and row['error_code']==code
    assert not Fusion.submits and not Fusion.uploads


def test_accurate_segment_preserves_audio_and_source(setup,tmp_path):
    import shutil,subprocess
    from lumenx_prism.video_media import put_video
    from lumenx_prism.identity_calibration import extract_segment,ClipRange
    if not shutil.which('ffmpeg'):pytest.skip('ffmpeg unavailable')
    db,jobs,configs,media,*_=setup
    source=tmp_path/'colors.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=red:s=64x64:r=24:d=2',
        '-f','lavfi','-i','color=c=blue:s=64x64:r=24:d=3','-f','lavfi','-i','sine=frequency=500:duration=5',
        '-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a',
        '-c:v','libx264','-g','240','-c:a','aac',str(source)],check=True,timeout=30)
    original=put_video(media,source.read_bytes(),str(uuid4()),'fixture')
    before=media.read_verified(original['id'],original['sha256'])
    segment=extract_segment(media,original,ClipRange(start_seconds=2,end_seconds=4),str(uuid4()))
    assert segment['has_audio'] and (segment['width'],segment['height'])==(64,64)
    assert segment['duration_seconds']==pytest.approx(2,abs=.06)
    row,path=media.get(segment['id']);assert row['source_video_media_id']==original['id']
    assert row['source_range']=={'start_seconds':2.,'end_seconds':4.}
    first=subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(path),'-frames:v','1',
        '-f','rawvideo','-pix_fmt','rgb24','pipe:1'],capture_output=True,check=True,timeout=10).stdout
    assert first[2]>200 and first[0]<40, 'cut must start on blue, not the preceding red keyframe'
    assert media.read_verified(original['id'],original['sha256'])==before


@pytest.mark.parametrize('clipped',[False,True])
def test_new_reference_rechecks_baseline_and_candidate_with_same_face(calibration,monkeypatch,clipped):
    import io
    from PIL import Image
    db,jobs,configs,media,_,_,original,source,payload=calibration
    data=io.BytesIO();Image.new('RGB',(64,64),'green').save(data,format='PNG');replacement=media.put(data.getvalue())
    # The old reference may be an untrimmed multi-face card; replacing it is permitted.
    db.ai_jobs.update_one({'_id':source['id']},{'$set':{'result.reference_selection.detected_faces':2}})
    if clipped:
        worker,payload,_=segment_worker(calibration,monkeypatch)
    else:worker=wire(calibration,monkeypatch)
    payload=payload.model_copy(update={'reference_media_id':UUID(replacement['id'])})
    parent=jobs.submit_new('identity_calibration',payload,'changed-face',configs,media)
    assert parent['reference_snapshot'][1]['id']==replacement['id']
    assert worker.run_once();row=jobs.get(parent['id'])
    baseline_id=row['calibration_state']['segment_detection_job_id' if clipped else 'reference_detection_job_id']
    baseline=jobs.get(baseline_id)
    assert baseline['request']['reference_media_id']==replacement['id']
    assert baseline['request']['video_media_id']!=original['id'] if clipped else baseline['request']['video_media_id']==original['id']
    assert not Fusion.uploads and not Fusion.submits
    db.ai_jobs.update_one({'_id':baseline_id},{'$set':{'status':'succeeded','result':report(.6)}})
    advance(db,worker,parent['id']);assert Fusion.uploads[0]==replacement['id']
    Fusion.external_status='succeeded';advance(db,worker,parent['id'])
    child_id=jobs.get(parent['id'])['calibration_state']['candidate_detection_job_id']
    assert jobs.get(child_id)['request']['reference_media_id']==replacement['id']
    db.ai_jobs.update_one({'_id':child_id},{'$set':{'status':'succeeded','result':report(.8)}})
    advance(db,worker,parent['id']);result=jobs.get(parent['id'])['result']
    assert result['before']==report(.6) and result['after']==report(.8)
    assert result['reference_media_id']==replacement['id'] and result['source_reference_media_id']==source['request']['reference_media_id']
    assert jobs.get(source['id'])['request']['reference_media_id']==source['request']['reference_media_id']


def test_new_reference_rejects_video_and_stops_if_detection_fails(calibration,monkeypatch):
    import io
    from PIL import Image
    db,jobs,configs,media,_,_,original,source,payload=calibration
    with pytest.raises(ConfigError,match='image_reference_required'):
        jobs.submit_new('identity_calibration',payload.model_copy(update={'reference_media_id':UUID(original['id'])}),'bad-new-reference',configs,media)
    data=io.BytesIO();Image.new('RGB',(64,64),'green').save(data,format='PNG');replacement=media.put(data.getvalue())
    worker=wire(calibration,monkeypatch)
    parent=jobs.submit_new('identity_calibration',payload.model_copy(update={'reference_media_id':UUID(replacement['id'])}),'new-reference-failed',configs,media)
    assert worker.run_once();child=jobs.get(parent['id'])['calibration_state']['reference_detection_job_id']
    db.ai_jobs.update_one({'_id':child},{'$set':{'status':'failed','error_code':'identity_reference_no_face'}})
    advance(db,worker,parent['id']);row=jobs.get(parent['id'])
    assert row['error_code']=='calibration_reference_detection_failed' and not Fusion.submits and not Fusion.uploads


def test_reference_crop_saved_with_original_snapshot_and_bounds(calibration):
    import io
    from PIL import Image
    from lumenx_prism.identity_calibration import ReferenceCrop
    db,jobs,configs,media,_,_,_,source,payload=calibration
    original=source['request']['reference_media_id']
    data=io.BytesIO();Image.new('RGB',(24,28),'green').save(data,format='PNG');face=media.put(data.getvalue())
    provenance=ReferenceCrop(original_media_id=original,box={'x':2,'y':3,'width':24,'height':28})
    request=payload.model_copy(update={'reference_media_id':UUID(face['id']),'reference_crop':provenance})
    row=jobs.submit_new('identity_calibration',request,'crop-valid',configs,media)
    assert row['request']['reference_crop']['original_media_id']==original
    assert row['reference_snapshot'][1]['id']==face['id']
    assert row['reference_snapshot'][2]['id']==original
    assert row['reference_snapshot'][2]['sha256']==media.snapshot([original])[0]['sha256']
    for key,box in [('bounds',{'x':1000,'y':3,'width':24,'height':28}),('size',{'x':2,'y':3,'width':23,'height':28})]:
        bad=request.model_copy(update={'reference_crop':ReferenceCrop(original_media_id=original,box=box)})
        with pytest.raises(ConfigError,match='identity_crop_invalid'):
            jobs.submit_new('identity_calibration',bad,'crop-'+key,configs,media)
    with pytest.raises(ValueError):CalibrationInput.model_validate({**payload.model_dump(),'reference_crop':provenance.model_dump()})



def test_reference_crop_accepts_phone_exif_display_orientation(calibration):
    import io
    from PIL import Image
    from lumenx_prism.identity_calibration import ReferenceCrop
    _,jobs,configs,media,*_,payload=calibration
    photo=Image.new('RGB',(80,40),'green');exif=photo.getexif();exif[274]=6
    data=io.BytesIO();photo.save(data,format='JPEG',exif=exif);original=media.put(data.getvalue())
    data=io.BytesIO();Image.new('RGB',(24,28),'green').save(data,format='PNG');face=media.put(data.getvalue())
    provenance=ReferenceCrop(original_media_id=original['id'],box={'x':2,'y':50,'width':24,'height':28})
    request=payload.model_copy(update={'reference_media_id':UUID(face['id']),'reference_crop':provenance})
    row=jobs.submit_new('identity_calibration',request,'exif-crop',configs,media)
    assert row['request']['reference_crop']['box']['y']==50


@pytest.mark.parametrize('line,expected',[
 ('CUBLAS failure 3: CUBLAS_STATUS_ALLOC_FAILED','facefusion_insufficient_vram'),
 ('CUDA out of memory. Tried to allocate 128 MiB','facefusion_insufficient_vram'),
 ('CUDNN_STATUS_ALLOC_FAILED','facefusion_insufficient_vram'),
 ('CUDA_ERROR_ILLEGAL_ADDRESS','facefusion_execution_failed'),
 ('CPU allocator: out of memory','facefusion_execution_failed'),
 ('face not detected','facefusion_execution_failed')])
def test_gpu_failure_classification_is_specific(line,expected):
    from lumenx_prism.identity_calibration import failure_detail
    assert failure_detail({'error_code':'facefusion_failed'},[line])['code']==expected


def test_memory_failure_saved_and_old_failure_diagnosed_without_resubmission(calibration,monkeypatch):
    from lumenx_prism.identity_calibration import diagnose_failure
    db,jobs,configs,media,*_,payload=calibration;worker=wire(calibration,monkeypatch)
    Fusion.external_status='failed';Fusion.external_logs=['CUBLAS_STATUS_ALLOC_FAILED']
    parent=jobs.submit_new('identity_calibration',payload,'oom-task',configs,media)
    assert worker.run_once();row=jobs.get(parent['id'])
    assert row['status']=='failed' and row['error_code']=='facefusion_insufficient_vram'
    assert row['calibration_state']['failure_detail']['evidence']=='CUBLAS_STATUS_ALLOC_FAILED'
    assert len(Fusion.submits)==1
    db.ai_jobs.update_one({'_id':parent['id']},{'$set':{'error_code':'facefusion_execution_failed'},'$unset':{'calibration_state.failure_detail':''}})
    diagnosis=diagnose_failure(jobs,configs,parent['id'])
    assert diagnosis['code']=='facefusion_insufficient_vram' and len(Fusion.submits)==1
    assert jobs.get(parent['id'])['error_code']=='facefusion_execution_failed', 'diagnosis is read-only'
    app.dependency_overrides[get_jobs]=lambda:jobs
    app.dependency_overrides[get_model_configs]=lambda:configs
    monkeypatch.setenv('AI_SERVICE_API_KEY','diagnosis-token')
    try:
        with TestClient(app) as client:
            path='/v1/videos/identity-calibration/jobs/'+parent['id']+'/failure'
            assert client.get(path).status_code==401
            response=client.get(path,headers={'Authorization':'Bearer diagnosis-token'})
            assert response.status_code==200 and response.json()['code']=='facefusion_insufficient_vram'
    finally:app.dependency_overrides.clear()
    assert len(Fusion.submits)==1



def test_missing_failure_logs_does_not_retry_inference(calibration,monkeypatch):
    db,jobs,configs,media,*_,payload=calibration;worker=wire(calibration,monkeypatch)
    Fusion.external_status='failed'
    monkeypatch.setattr(Fusion,'logs',lambda *a:(_ for _ in ()).throw(httpx.ReadTimeout('log timeout')))
    parent=jobs.submit_new('identity_calibration',payload,'oom-logs-timeout',configs,media)
    assert worker.run_once();assert jobs.get(parent['id'])['error_code']=='facefusion_execution_failed'
    assert len(Fusion.submits)==1



def test_auto_target_avoids_padding_and_uses_largest_visible_single_face():
    from lumenx_prism.identity_calibration import choose_target_frame
    target={'fps':'24/1','duration_seconds':4}
    result={'samples':[{'timestamp_seconds':0,'face_boxes':[]},
        {'timestamp_seconds':1,'face_boxes':[]},
        {'timestamp_seconds':2,'face_boxes':[{'width':.4,'height':.5}]},
        {'timestamp_seconds':3,'face_boxes':[{'width':.2,'height':.2}]}]}
    selected=choose_target_frame(result,target,'auto',0)
    assert selected['frame_number']==48 and selected['timestamp_seconds']==2
    assert choose_target_frame(result,target,'manual',24)['frame_number']==24
    with pytest.raises(ConfigError,match='calibration_target_face_missing'):
        choose_target_frame({'samples':[{'timestamp_seconds':0,'face_boxes':[]}]},target,'auto',0)



def test_auto_frame_is_sent_to_facefusion_and_persisted(calibration,monkeypatch):
    db,jobs,configs,media,_,_,original,source,payload=calibration
    worker=wire(calibration,monkeypatch)
    db.ai_media.update_one({'_id':original['id']},{'$set':{'duration_seconds':4}})
    result=report();result['samples']=[{'timestamp_seconds':0,'face_boxes':[]},
        {'timestamp_seconds':2,'face_boxes':[{'width':.4,'height':.5}]}]
    db.ai_jobs.update_one({'_id':source['id']},{'$set':{'reference_snapshot.0.duration_seconds':4,'result':result}})
    parent=jobs.submit_new('identity_calibration',payload,'auto-target',configs,media)
    assert worker.run_once()
    assert Fusion.submits[0][0]['reference_frame_number']==48
    assert jobs.get(parent['id'])['calibration_state']['target_reference']['timestamp_seconds']==2
    advance(db,worker,parent['id'])
    assert len(Fusion.submits)==1
