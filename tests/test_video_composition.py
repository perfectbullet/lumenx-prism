import hashlib
import json
import shutil
import subprocess
from datetime import timedelta
from uuid import uuid4
import mongomock
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from lumenx_prism.api import app
from lumenx_prism.media import MediaStore
from lumenx_prism.jobs import utcnow
from lumenx_prism.model_configs import ConfigError
from lumenx_prism.video_composition import CompositionJobs, CompositionRequest
from lumenx_prism.video_composition_api import get_compositions

@pytest.fixture
def setup(tmp_path):
    if not shutil.which('ffmpeg'):pytest.skip('ffmpeg required')
    media=MediaStore(mongomock.MongoClient(tz_aware=True).prism,tmp_path)
    def make(color='red',audio=True,size='96x64',fps=24,seconds=1,offset=0):
        id=str(uuid4());path=tmp_path/(id+'.mp4')
        cmd=['ffmpeg','-nostdin','-v','error','-y','-f','lavfi','-i',f'color=c={color}:s={size}:r={fps}:d={seconds}']
        if audio:cmd+=['-f','lavfi','-i',f'sine=frequency=440:sample_rate=48000:duration={seconds}','-c:a','aac']
        cmd+=['-c:v','libx264','-threads','1','-pix_fmt','yuv420p']
        if offset:cmd+=['-output_ts_offset',str(offset)]
        subprocess.run(cmd+[str(path)],check=True,capture_output=True)
        media.collection.insert_one(dict(_id=id,id=id,kind='video',mime_type='video/mp4',size_bytes=path.stat().st_size,
             sha256=hashlib.sha256(path.read_bytes()).hexdigest(),relative_path=path.name,created_at=utcnow()))
        return id
    return CompositionJobs(media),make

def request(ids,mode='mute',source=None):
    audio={'mode':mode}
    if source:audio['source_video_media_id']=source
    return CompositionRequest(clips=[{'media_id':i} for i in ids],audio=audio)

def output(repo,row):
    assert row['status']=='succeeded',(row['id'],row.get('error_code'))
    video=next(a for a in row['result']['artifacts'] if a['role']=='composed_video')
    path=repo.media.get(video['id'])[1]
    probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-of','json',str(path)]))
    return path,probe

@pytest.mark.parametrize('mode',['mute','clip_tracks','source_track'])
def test_real_concat_order_frames_audio_and_report(setup,mode):
    repo,make=setup;a,b=make('red',True),make('blue',False);source=make(seconds=2) if mode=='source_track' else None
    row=repo.submit(request([a,b],mode,source),mode)
    assert row['status']=='queued';assert repo.run_once();done=repo.get(row['id']);path,data=output(repo,done)
    v=next(s for s in data['streams'] if s['codec_type']=='video');assert int(v['nb_read_frames'])==48
    assert (v['width'],v['height'],v['avg_frame_rate'])==(96,64,'24/1')
    assert any(s['codec_type']=='audio' for s in data['streams'])==(mode!='mute')
    for time,dominant in [('0.2',0),('1.2',2)]:
        rgb=subprocess.check_output(['ffmpeg','-v','error','-ss',time,'-i',str(path),'-frames:v','1','-vf','scale=1:1','-f','rawvideo','-pix_fmt','rgb24','pipe:1'])
        assert rgb[dominant]>rgb[2-dominant]+100
    report=next(a for a in done['result']['artifacts'] if a['role']=='report');details=json.loads(repo.media.get(report['id'])[1].read_text())
    assert details['frame_count']==48;assert [i['id'] for i in details['clips']]==[a,b]
    from datetime import datetime
    for ref in details['input_snapshot']:
        assert isinstance(ref['created_at'],str)
        assert datetime.fromisoformat(ref['created_at']).tzinfo is not None
    assert repo.run_once() is False


def test_idempotency_conflict_and_success_reuse(setup):
    repo,make=setup;a=make();r=request([a]);row=repo.submit(r,'once');assert repo.submit(r,'once')['id']==row['id']
    with pytest.raises(ConfigError,match='idempotency_conflict'):repo.submit(request([a,a]),'once')
    repo.run_once();assert repo.submit(r,'once')['status']=='succeeded';assert repo.collection.count_documents({})==1

@pytest.mark.parametrize('fps,size,code',[(25,'96x64','composition_cfr24_required'),(24,'128x64','composition_dimensions_mismatch')])
def test_reject_mismatched_specs_before_enqueue(setup,fps,size,code):
    repo,make=setup;a=make();b=make(fps=fps,size=size)
    with pytest.raises(ConfigError,match=code):repo.submit(request([a,b]),'bad')
    assert repo.collection.count_documents({})==0

@pytest.mark.parametrize('audio,seconds,code',[(False,2,'composition_source_audio_missing'),(True,3,'composition_source_duration_mismatch')])
def test_source_audio_validation(setup,audio,seconds,code):
    repo,make=setup;a=make();s=make(audio=audio,seconds=seconds)
    with pytest.raises(ConfigError,match=code):repo.submit(request([a,a],'source_track',s),'bad')


def test_changed_input_failed_without_publication(setup):
    repo,make=setup;a=make();row=repo.submit(request([a]),'tampered');repo.media.get(a)[1].write_bytes(b'changed')
    repo.run_once();done=repo.get(row['id']);assert done['status']=='failed';assert done['error_code']=='media_content_changed';assert done['result'] is None


def test_expired_worker_resumes_checkpoint_without_encoding(setup,monkeypatch):
    repo,make=setup;row=repo.submit(request([make()]),'recover');repo.run_once();done=repo.get(row['id'])
    repo.collection.update_one({'_id':row['id']},{'$set':{'status':'running','lease_until':utcnow()-timedelta(seconds=5)}})
    monkeypatch.setattr('lumenx_prism.video_composition.compose',lambda *a:pytest.fail('must reuse completed output'))
    repo.run_once();assert repo.get(row['id'])['result']==done['result']


def test_valid_lease_not_stolen_and_lost_worker_cannot_finish(setup,monkeypatch):
    repo,make=setup;row=repo.submit(request([make()]),'lease')
    repo.collection.update_one({'_id':row['id']},{'$set':{'status':'running','lease_until':utcnow()+timedelta(seconds=60)}})
    assert repo.run_once() is False
    repo.collection.update_one({'_id':row['id']},{'$set':{'lease_until':utcnow()-timedelta(seconds=5)}})
    def steal(media,job,progress):
        repo.collection.update_one({'_id':job['id']},{'$set':{'claim_token':'new-owner'}});progress('publishing')
    monkeypatch.setattr('lumenx_prism.video_composition.compose',steal)
    repo.run_once();assert repo.get(row['id'])['status']=='running';assert repo.get(row['id'])['result'] is None


def test_api_contract_auth_and_error_envelopes(setup,monkeypatch):
    repo,make=setup;payload=request([make()]).model_dump(mode='json');app.dependency_overrides[get_compositions]=lambda:repo
    try:
        monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
        with TestClient(app) as client:
            r=client.post('/v1/video-compositions/jobs',json=payload,headers={'Idempotency-Key':'api'});assert r.status_code==202
            assert r.headers['Location'].endswith(r.json()['id']);assert r.headers['cache-control']=='no-store'
            assert client.get(r.headers['Location']).json()['status']=='queued'
            assert client.post('/v1/video-compositions/jobs',json=payload).status_code==422
            assert client.get('/v1/video-compositions/jobs/'+str(uuid4())).json()['detail']['code']=='composition_job_not_found'
            monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','private-test')
            assert client.get(r.headers['Location']).status_code==401
    finally:app.dependency_overrides.clear()

@pytest.mark.parametrize('audio',[{'mode':'source_track'},{'mode':'mute','source_video_media_id':str(uuid4())}])
def test_invalid_audio_contract(audio):
    with pytest.raises(ValidationError):CompositionRequest(clips=[{'media_id':str(uuid4())}],audio=audio)


def test_audio_source_nonzero_video_pts(setup):
    repo,make=setup;a=make(audio=False);src=make(seconds=2,offset=2)
    row=repo.submit(request([a,a],'source_track',src),'offset');repo.run_once()
    _,data=output(repo,repo.get(row['id']));audio=next(s for s in data['streams'] if s['codec_type']=='audio')
    assert abs(float(audio['start_time']))<1/24;assert abs(float(audio['duration'])-2)<1/24


def test_processing_failure_is_reported_without_output(setup,monkeypatch):
    repo,make=setup;row=repo.submit(request([make()]),'ffmpeg-error')
    def fail(*args):raise subprocess.CalledProcessError(1,['ffmpeg'])
    monkeypatch.setattr('lumenx_prism.video_composition.run',fail)
    repo.run_once();done=repo.get(row['id']);assert done['status']=='failed';assert done['result'] is None
    assert done['error_code']=='composition_processing_failed'


def test_s12_lengths_with_clip_audio(setup):
    repo,make=setup;ids=[make(audio=n%2==0,seconds=frames/24) for n,frames in enumerate([49,76,69,116,35])]
    row=repo.submit(request(ids,'clip_tracks'),'s12-shapes');repo.run_once();_,data=output(repo,repo.get(row['id']))
    video=next(s for s in data['streams'] if s['codec_type']=='video');assert int(video['nb_read_frames'])==345
    assert abs(float(video['duration'])-14.375)<.002


def test_real_bson_date_roundtrip_report_regression(setup):
    repo,make=setup;clip=make();job=repo.submit(request([clip]),'dated-report')
    assert hasattr(job['input_snapshot'][0]['created_at'],'isoformat')
    repo.run_once();done=repo.get(job['id']);output(repo,done)
    artifact=next(a for a in done['result']['artifacts'] if a['role']=='report')
    report=json.loads(repo.media.get(artifact['id'])[1].read_text())
    assert report['input_snapshot'][0]['created_at']==job['input_snapshot'][0]['created_at'].isoformat()
