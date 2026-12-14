import json
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import mongomock
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lumenx_prism.api import app, get_jobs, get_media
from lumenx_prism.idv2v import GENERATION
from lumenx_prism.media import MediaStore
from lumenx_prism.remake import KIND


@pytest.fixture
def comparison(tmp_path, monkeypatch):
    db = mongomock.MongoClient().lumenx_prism
    media = MediaStore(db, tmp_path)
    monkeypatch.setitem(app.dependency_overrides, get_jobs, lambda: SimpleNamespace(collection=db.ai_jobs))
    monkeypatch.setitem(app.dependency_overrides, get_media, lambda: media)
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED', 'false')

    def add_video(color, size, duration, audio=False):
        media_id = str(uuid4())
        name = media_id + '.mp4'
        command = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color={color}:s={size}:r=25']
        if audio:
            command += ['-f', 'lavfi', '-i', 'sine=frequency=400', '-c:a', 'aac']
        subprocess.run(command + ['-t', duration, '-c:v', 'libx264', str(tmp_path / name)], check=True)
        db.ai_media.insert_one({'_id': media_id, 'relative_path': name, 'kind': 'video', 'sha256': color})
        return media_id

    source = add_video('red', '160x90', '1.2', audio=True)
    idv2v = str(uuid4())
    remake = str(uuid4())
    for job_id, kind, color, size, duration in [
        (idv2v, GENERATION, 'green', '160x90', '0.6'),
        (remake, KIND, 'blue', '90x160', '1.6'),
    ]:
        generated = add_video(color, size, duration)
        db.ai_jobs.insert_one({
            '_id': job_id, 'type': kind, 'status': 'succeeded',
            'request': {'source_video_media_id': source},
            'result': {'artifacts': [
                {'id': source, 'role': 'comparison_video'},
                {'id': generated, 'role': 'generated_video'},
            ]},
        })
    return db, {'idv2v_job_id': idv2v, 'remake_job_id': remake}


def test_comparison_encodes_order_audio_and_source_duration(comparison, tmp_path):
    _, payload = comparison
    with TestClient(app) as client:
        response = client.post('/v1/video-compare', json=payload)
    assert response.status_code == 200, response.text[:200] if response.status_code != 200 else ''
    assert response.headers['content-type'] == 'video/mp4'
    output = tmp_path / 'output.mp4'
    output.write_bytes(response.content)
    streams = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output),
    ]))['streams']
    video, audio = streams
    assert response.headers['x-prism-video-frames'] == video['nb_frames']
    assert (video['width'], video['height'], video['avg_frame_rate']) == (2496, 480, '24/1')
    assert float(video['duration']) == pytest.approx(1.2, abs=1/24)
    assert audio['codec_type'] == 'audio'

    # Sample after the ID-V2V clip ends, verifying its last frame stays in the center.
    still = tmp_path / 'still.png'
    subprocess.run(['ffmpeg', '-v', 'error', '-ss', '0.9', '-i', str(output),
                    '-frames:v', '1', str(still)], check=True)
    with Image.open(still) as image:
        for index, x in enumerate((416, 1248, 2080)):
            color = image.getpixel((x, 240))
            assert color[index] > max(color[channel] for channel in range(3) if channel != index) + 80


def test_comparison_rejects_incomplete_wrong_type_and_different_source(comparison):
    db, payload = comparison
    with TestClient(app) as client:
        response = client.post('/v1/video-compare', json=payload | {'idv2v_job_id': payload['remake_job_id']})
        assert response.status_code == 404
        db.ai_jobs.update_one({'_id': payload['remake_job_id']}, {'$set': {'status': 'queued'}})
        response = client.post('/v1/video-compare', json=payload)
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'remake_comparison_job_incomplete'

        source = db.ai_media.find_one({'sha256': 'red'})
        other = str(uuid4())
        db.ai_media.insert_one(source | {'_id': other, 'sha256': 'different-content'})
        db.ai_jobs.update_one({'_id': payload['remake_job_id']}, {'$set': {
            'status': 'succeeded', 'request.source_video_media_id': other,
        }})
        response = client.post('/v1/video-compare', json=payload)
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'video_comparison_source_mismatch'


def test_history_saves_searches_and_reuses_the_same_video(comparison, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from lumenx_prism import video_compare_api

    db, payload = comparison
    for key, name in [('idv2v_job_id', 'ID-V2V sample'), ('remake_job_id', 'Remake sample')]:
        db.ai_jobs.update_one({'_id': payload[key]}, {'$set': {'request.name': name}})

    def unexpected_encode(*args):
        pytest.fail('History playback and repeated submission should use the saved MP4')

    with TestClient(app) as client:
        path = '/v1/video-compare'
        original = client.post(path, json=payload)
        assert original.status_code == 200
        history_path = path + '/history'
        matches = client.get(history_path, params={'search': payload['remake_job_id'][:12].upper()})
        row, = matches.json()['items']
        created = datetime.fromisoformat(row['created_at']).replace(tzinfo=timezone.utc)
        assert row['name'] == created.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
        assert row['idv2v_job_name'] == 'ID-V2V sample'
        assert row['remake_job_name'] == 'Remake sample'
        assert client.get(history_path, params={'search': 'ffffffffff'}).json()['items'] == []
        assert client.get(history_path, params={'search': '.*'}).status_code == 422

        monkeypatch.setattr(video_compare_api, 'encode_comparison', unexpected_encode)
        db.ai_jobs.delete_many({})
        for result in (client.post(path, json=payload),
                       client.get(history_path + '/' + row['id'] + '/video')):
            assert result.status_code == 200
            assert result.content == original.content
            assert result.headers['x-prism-video-frames'] == original.headers['x-prism-video-frames']
        assert client.get(history_path).json()['items'] == [row]
