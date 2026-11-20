import io
import json
import subprocess
import zipfile
from datetime import timedelta
from uuid import uuid4

import pytest
from PIL import Image
from pydantic import ValidationError

from test_images import setup
from test_video_frames import client, video
from lumenx_prism.jobs import utcnow
from lumenx_prism.model_configs import ConfigError
from lumenx_prism.video_frames import upload_video
from lumenx_prism.video_split import (VideoToolRequest, VideoToolJobs, ContextRequest,
                                      inspect, segments, context, list_videos)


def submit(client, media_id, action, **kwargs):
    return client.post('/v1/video-tools/jobs', json={'video_media_id':media_id,'action':action,**kwargs},
                       headers={'Idempotency-Key':str(uuid4())})


def test_inspect_detect_context_export_http(client, video, setup):
    media=setup[2]
    original=upload_video(media,video,'colors.mp4')
    response=submit(client,original['id'],'detect',threshold=.1,min_segment_seconds=0)
    assert response.status_code==202,response.text
    jobs=VideoToolJobs(media)
    assert jobs.run_once()
    result=client.get(response.headers['location']).json()
    assert result['status']=='succeeded',result
    info=result['result']['video']
    assert info['frame_count']==5 and info['frame_times']==pytest.approx([0,.1,.2,.3,.4,.5])
    assert len(result['result']['cuts'])>=2
    frames=client.post('/v1/video-tools/context',json={'video_media_id':original['id'],'frame_index':2,'radius':3})
    assert frames.status_code==200,frames.text
    assert [f['frame_index'] for f in frames.json()['frames']]==list(range(5))
    assert client.get(frames.json()['frames'][0]['download_url']).status_code==200
    response=submit(client,original['id'],'export',cuts=[2,4]);jobs.run_once()
    exported=client.get(response.headers['location']).json()
    assert exported['status']=='succeeded',exported
    result=exported['result']
    assert [a['frame_count'] for a in result['artifacts']]==[2,2,1]
    assert sum(a['frame_count'] for a in result['artifacts'])==5
    bundle=client.get(result['archive']['download_url'])
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as z:
        assert z.namelist()==['clip_001.mp4','clip_002.mp4','clip_003.mp4','manifest.json']
        assert json.loads(z.read('manifest.json'))['end_frame_exclusive']
    assert client.get(original['download_url']).content==video
    assert all(a['fps']=='10/1' for a in result['artifacts'])
    assert not jobs.run_once()


def test_source_query_all_origins_and_dedupe(client,video,setup):
    media=setup[2];db=media.collection.database
    upload=upload_video(media,video,'猫与狗.mp4')
    job_id=str(uuid4())
    db.ai_jobs.insert_one({'_id':job_id,'type':'video_generation','request':{'name':'S12 你敢不敢赌'}})
    generated=upload_video(media,video)
    media.collection.update_one({'_id':generated['id']},{'$set':{'job_id':job_id},'$unset':{'frame_tool_original':''}})
    assert len(list_videos(media)['items'])==2
    assert list_videos(media,'你敢不敢')['items'][0]['id']==generated['id']
    assert list_videos(media,job_id)['items'][0]['id']==generated['id']
    assert list_videos(media,origin='upload')['items'][0]['id']==upload['id']
    assert list_videos(media,'猫与狗')['total']==1
    assert list_videos(media,'[.*')['total']==0
    assert list_videos(media,limit=1)['has_more']
    assert client.get('/v1/video-tools/videos?source=video_generation').json()['total']==1
    # Generated video can also use the existing exact PNG extraction endpoint.
    assert client.post('/v1/video-frames/extract',json={'video_media_id':generated['id'],'frame_index':3}).status_code==201


def test_validation_auth_and_idempotency(client,video,setup):
    media=setup[2];row=upload_video(media,video)
    for cuts in [[2,2],[3,1],[0],[-1],[True],[1.5],None,7,"bad"]:
        assert submit(client,row['id'],'export',cuts=cuts).status_code==422
    first=client.post('/v1/video-tools/jobs',json={'video_media_id':row['id'],'action':'export','cuts':[2]},headers={'Idempotency-Key':'same'})
    second=client.post('/v1/video-tools/jobs',json={'video_media_id':row['id'],'action':'export','cuts':[2]},headers={'Idempotency-Key':'same'})
    assert first.json()['id']==second.json()['id']
    assert client.post('/v1/video-tools/jobs',json={'video_media_id':row['id'],'action':'export','cuts':[3]},headers={'Idempotency-Key':'same'}).status_code==409
    invalid=submit(client,row['id'],'export',cuts=[6]);VideoToolJobs(media).run_once();VideoToolJobs(media).run_once()
    assert client.get(invalid.headers['location']).json()['error_code']=='video_cut_out_of_range'
    assert client.post('/v1/video-tools/context',json={'video_media_id':row['id'],'frame_index':5}).status_code==422
    client.headers.clear()
    assert client.get('/v1/video-tools/videos').status_code==401
    assert submit(client,row['id'],'inspect').status_code==401
    assert client.get(first.headers['location']).status_code==401
    assert client.post('/v1/video-tools/context',json={'video_media_id':row['id'],'frame_index':2}).status_code==401


def test_expired_cpu_job_recovery_and_fencing(setup,video,monkeypatch):
    media=setup[2];row=upload_video(media,video);jobs=VideoToolJobs(media)
    task=jobs.submit(VideoToolRequest(video_media_id=row['id'],action='inspect'),'recover')
    jobs.collection.update_one({'_id':task['id']},{'$set':{'status':'running','claim_token':'dead', 'lease_until':utcnow()-timedelta(seconds=1)}})
    assert jobs.run_once()
    assert jobs.get(task['id'])['status']=='succeeded'
    task=jobs.submit(VideoToolRequest(video_media_id=row['id'],action='inspect'),'fence')
    original=inspect
    def steal(*args):
        jobs.collection.update_one({'_id':task['id']},{'$set':{'claim_token':'new-owner'}})
        return original(*args)
    monkeypatch.setattr('lumenx_prism.video_split.inspect',steal)
    jobs.run_once()
    assert jobs.get(task['id'])['status']=='running'


def test_variable_rate_exports_conserve_frames_and_audio(setup,video,tmp_path):
    media=setup[2]
    listing=tmp_path/'vfr.txt'
    listing.write_text(''.join(f"file '{tmp_path / (str(i).zfill(3)+'.png')}'\nduration {duration}\n" for i,duration in enumerate([.08,.32,.12,.2,.16])))
    path=tmp_path/'vfr-audio.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','concat','-safe','0','-i',str(listing),
                    '-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=1',
                    '-vsync','vfr','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(path)],check=True)
    row=upload_video(media,path.read_bytes());jobs=VideoToolJobs(media)
    task=jobs.submit(VideoToolRequest(video_media_id=row['id'],action='export',cuts=[2,4]),'vfr')
    jobs.run_once();saved=jobs.get(task['id'])
    assert saved['status']=='succeeded',saved
    result=saved['result'];assert sum(a['frame_count'] for a in result['artifacts'])==5
    assert all(a['has_audio'] for a in result['artifacts'])
    assert result['segments'][0]['end_seconds']==pytest.approx(.4)
    # Compare decoded frame colors across all clips, including their ordering.
    original_raw=subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-vsync','0','-f','rawvideo','-pix_fmt','rgb24','-'])
    frame_bytes=96*64*3
    center=(32*96+48)*3
    original_colors=[original_raw[n+center:n+center+3] for n in range(0,len(original_raw),frame_bytes)]
    exported_colors=[]
    for artifact in result['artifacts']:
        _,out=media.get(artifact['id'])
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(out)]))
        v=next(s for s in probe['streams'] if s['codec_type']=='video')
        a=next(s for s in probe['streams'] if s['codec_type']=='audio')
        assert abs(float(v['duration'])-float(a['duration']))<.03
        raw=subprocess.check_output(['ffmpeg','-v','error','-i',str(out),'-vsync','0','-f','rawvideo','-pix_fmt','rgb24','-'])
        exported_colors.extend(raw[n+center:n+center+3] for n in range(0,len(raw),frame_bytes))
    assert len(exported_colors)==len(original_colors)==5
    assert all(max(abs(a-b) for a,b in zip(left,right))<15 for left,right in zip(original_colors,exported_colors))


def test_worker_text_consumes_cpu_tool_jobs(setup,video):
    from lumenx_prism.worker import Worker
    jobs,configs,media,*_=setup;original=upload_video(media,video)
    task=VideoToolJobs(media).submit(VideoToolRequest(video_media_id=original['id'],action='inspect'),'text')
    assert Worker(jobs,configs,media=media,capabilities='text').run_once()
    assert VideoToolJobs(media).get(task['id'])['status']=='succeeded'


def test_context_boundaries_cache_and_preview_validation(client,video,setup,monkeypatch):
    media=setup[2];row=upload_video(media,video)
    assert client.post('/v1/video-tools/context',json={'video_media_id':row['id'],'frame_index':1}).status_code==409
    inspect(media,row['id'])
    first=context(media,ContextRequest(video_media_id=row['id'],frame_index=0,radius=3))
    assert [f['frame_index'] for f in first['frames']]==[0,1,2]
    previews=client.post('/v1/video-tools/previews',json={'video_media_id':row['id'],'frames':[0,2,4]})
    assert previews.status_code==200
    # Previously generated frames are served without another FFmpeg process.
    monkeypatch.setattr('lumenx_prism.video_split.run',lambda *args:pytest.fail('unexpected re-decode'))
    assert len(context(media,ContextRequest(video_media_id=row['id'],frame_index=0,radius=3))['frames'])==3
    assert client.post('/v1/video-tools/previews',json={'video_media_id':row['id'],'frames':[True]}).status_code==422
    assert client.post('/v1/video-tools/previews',json={'video_media_id':row['id'],'frames':[5]}).status_code==422


@pytest.mark.parametrize('offset',[0,5])
def test_audio_delay_and_nonzero_pts_are_preserved(setup,tmp_path,offset):
    path=tmp_path/'delayed.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=96x64:rate=10:duration=0.5',
        '-itsoffset','0.2','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=0.3',
        '-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-output_ts_offset',str(offset),str(path)],check=True)
    media=setup[2];row=upload_video(media,path.read_bytes());jobs=VideoToolJobs(media)
    task=jobs.submit(VideoToolRequest(video_media_id=row['id'],action='export',cuts=[2]),'audio-delay')
    jobs.run_once();result=jobs.get(task['id'])
    assert result['status']=='succeeded',result
    assert [a['frame_count'] for a in result['result']['artifacts']]==[2,3]
    assert all(a['has_audio'] for a in result['result']['artifacts'])
    import array
    amplitudes=[]
    for artifact in result['result']['artifacts']:
        _,clip=media.get(artifact['id'])
        raw=subprocess.check_output(['ffmpeg','-v','error','-i',str(clip),'-map','0:a:0','-f','s16le','-'])
        samples=array.array('h',raw)
        amplitudes.append(sum(abs(n) for n in samples)/len(samples))
    assert amplitudes[0]<20 and amplitudes[1]>500
