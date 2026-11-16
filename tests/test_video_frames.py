import io
import subprocess
from uuid import uuid4

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from test_images import setup
from lumenx_prism.api import app, get_media

@pytest.fixture
def client(setup, monkeypatch):
    monkeypatch.setenv('AI_SERVICE_API_KEY','test-token')
    app.dependency_overrides[get_media]=lambda:setup[2]
    with TestClient(app) as c:
        c.headers['Authorization']='Bearer test-token'
        yield c
    app.dependency_overrides.clear()

@pytest.fixture
def video(tmp_path):
    for i,color in enumerate(['red','green','blue','white','black']):
        Image.new('RGB',(96,64),color).save(tmp_path/f'{i:03}.png')
    path=tmp_path/'source.mp4'
    subprocess.run(['ffmpeg','-v','error','-framerate','10','-i',str(tmp_path/'%03d.png'),'-c:v','libx264','-pix_fmt','yuv420p',str(path)],check=True)
    return path.read_bytes()

def test_upload_preserves_original_and_extracts_exact_frame(client,video,setup):
    r=client.post('/v1/video-frames/media',files={'file':('source.mp4',video,'video/mp4')})
    assert r.status_code==201,r.text
    data=r.json();assert data['frame_count']==5 and data['fps']=='10/1'
    assert client.get(data['download_url']).content==video
    frame=client.post('/v1/video-frames/extract',json={'video_media_id':data['id'],'frame_index':2})
    assert frame.status_code==201,frame.text
    f=frame.json();assert f['frame_index']==2 and f['timestamp_seconds']==pytest.approx(.2)
    im=Image.open(io.BytesIO(client.get(f['download_url']).content))
    assert im.size==(96,64)
    red,green,blue=im.convert('RGB').getpixel((48,32));assert blue>200 and red<20 and green<20
    assert setup[0].collection.count_documents({})==0
    assert client.post('/v1/video-frames/extract',json={'video_media_id':data['id'],'frame_index':5}).status_code==422
    for index in [-1,True,1.5]:
        assert client.post('/v1/video-frames/extract',json={'video_media_id':data['id'],'frame_index':index}).status_code==422

def test_upload_auth_validation_and_media_kind(client,setup):
    assert client.post('/v1/video-frames/media',files={'file':('bad.mp4',b'bad')}).status_code==422
    r=client.post('/v1/video-frames/extract',json={'video_media_id':str(uuid4()),'frame_index':0});assert r.status_code==404
    from test_images import png
    image=setup[2].put(png())
    assert client.post('/v1/video-frames/extract',json={'video_media_id':image['id'],'frame_index':0}).status_code==422
    client.headers.clear()
    assert client.post('/v1/video-frames/media',files={'file':('bad.mp4',b'bad')}).status_code==401


def test_variable_frame_rate_uses_decoded_timestamp(client,video,tmp_path):
    # Reuse the generated color PNGs, but give them non-uniform frame durations.
    listing=tmp_path/'vfr.txt'
    listing.write_text(''.join(f"file '{tmp_path / (str(i).zfill(3)+'.png')}'\nduration {duration}\n" for i,duration in enumerate([.08,.32,.12,.2,.16])))
    target=tmp_path/'vfr.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','concat','-safe','0','-i',str(listing),'-vsync','vfr','-c:v','libx264','-pix_fmt','yuv420p',str(target)],check=True)
    import json
    probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time','-of','json',str(target)]))
    expected=float(probe['frames'][2]['best_effort_timestamp_time'])-float(probe['frames'][0]['best_effort_timestamp_time'])
    uploaded=client.post('/v1/video-frames/media',files={'file':('vfr.mp4',target.read_bytes(),'video/mp4')})
    assert uploaded.status_code==201,uploaded.text
    result=client.post('/v1/video-frames/extract',json={'video_media_id':uploaded.json()['id'],'frame_index':2})
    assert result.status_code==201,result.text
    assert result.json()['timestamp_seconds']==pytest.approx(expected)
