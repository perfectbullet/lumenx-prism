"""Duration contract: detection accepts long clips without relaxing H3 references."""
import io
import shutil
import subprocess
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from test_production import setup
from lumenx_prism.api import app, get_jobs, get_model_configs, get_media
from lumenx_prism.identity_detection import IdentityDetectionInput, detect_identity
from lumenx_prism.model_configs import ModelConfigInput, ConfigError
from lumenx_prism.h3_reference_media import put_reference


@pytest.fixture
def long_video(tmp_path):
    if not shutil.which('ffmpeg'):
        pytest.skip('ffmpeg unavailable')
    path = tmp_path / '150-seconds.mp4'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'color=c=blue:s=32x32:r=2:d=150', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)],
                   check=True, timeout=30)
    return path.read_bytes()


def test_150_second_upload_submission_and_full_length_sampling(setup, long_video, monkeypatch):
    db, jobs, configs, media, *_ = setup
    config = configs.save(ModelConfigInput(name='identity', kind='video', provider='insightface',
        protocol='custom_http', model='buffalo_l', base_url='http://identity', api_key='mock-key'))
    monkeypatch.setenv('AI_SERVICE_API_KEY', 'test-token')
    app.dependency_overrides[get_jobs] = lambda: jobs
    app.dependency_overrides[get_model_configs] = lambda: configs
    app.dependency_overrides[get_media] = lambda: media
    try:
        with TestClient(app) as client:
            endpoint = '/v1/videos/identity-detection/media'
            assert client.post(endpoint, files={'file': ('clip.mp4', long_video)}).status_code == 401
            client.headers['Authorization'] = 'Bearer test-token'
            uploaded = client.post(endpoint, files={'file': ('clip.mp4', long_video)})
            assert uploaded.status_code == 201, uploaded.text
            video = uploaded.json()
            assert video['duration_seconds'] == pytest.approx(150, abs=.05)
            original = media.snapshot([video['id']])[0]
            from lumenx_prism.h3_standalone import H3StandaloneInput, references
            with pytest.raises(ConfigError, match='h3_reference_duration_invalid'):
                references(H3StandaloneInput(mode='ref2va', prompt='test', video_references=[{'media_id': video['id']}]), media)
            # The H3 upload endpoint retains its short-reference validation.
            rejected = client.post('/v1/media/references/video', files={'file': ('clip.mp4', long_video)})
            assert rejected.status_code == 422
            assert rejected.json()['detail']['code'] == 'h3_reference_duration_invalid'
            image_bytes = io.BytesIO()
            Image.new('RGB', (64, 64)).save(image_bytes, format='PNG')
            image = media.put(image_bytes.getvalue())
            payload = dict(video_media_id=video['id'], reference_media_id=image['id'], model_config_id=config['id'])
            response = client.post('/v1/videos/identity-detection/jobs', json=payload, headers={'Idempotency-Key': 'long'})
            assert response.status_code == 202, response.text
            job = response.json()
    finally:
        app.dependency_overrides.clear()

    # FFmpeg extracts/renders a real 150-second fixture; provider calls stay mocked.
    real_client = httpx.Client
    frame_count = 0
    def handle(request):
        nonlocal frame_count
        if request.url.path == '/v1/detect':
            # Only the reference has a face; target frames are valid no-face samples.
            if b'filename="reference"' in request.content:
                return httpx.Response(200, json={'faces': [{'bbox': {'normalized': {
                    'left': .2, 'top': .2, 'width': .5, 'height': .5}}}]})
            frame_count += 1
            if frame_count == 1:
                return httpx.Response(200, json={'faces': [{'bbox': {'normalized': {
                    'left': .2, 'top': .2, 'width': .5, 'height': .5}}}]})
            return httpx.Response(200, json={'faces': []})
        if request.url.path == '/v1/compare':
            return httpx.Response(200, json={'similarity': .9})
        raise AssertionError(request.url)
    monkeypatch.setattr('lumenx_prism.identity_detection.httpx.Client',
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs))
    result = detect_identity(media, [original, media.snapshot([image['id']])[0]],
                             jobs.get(job['id'])['request'], config, job['id'])
    assert frame_count == 150
    assert result['samples'][0]['status'] == 'matched'
    assert len(result['samples']) == 150
    assert result['samples'][-1]['timestamp_seconds'] == 149
    assert result['anomaly_intervals'][-1]['end_seconds'] == pytest.approx(150)
    assert result['artifacts'][0]['duration_seconds'] == pytest.approx(150, abs=.05)


@pytest.mark.parametrize('seconds', [150.1, 151, 300])
def test_detection_job_rejects_over_limit_metadata(setup, seconds):
    db, jobs, configs, media, *_ = setup
    config = configs.save(ModelConfigInput(name='identity', kind='video', provider='insightface',
        protocol='custom_http', model='buffalo_l', base_url='http://identity', api_key='mock-key'))
    video_id, image_id = str(uuid4()), str(uuid4())
    monkey_media = type('Media', (), {'snapshot': lambda self, ids: [
        {'id': video_id, 'kind': 'video', 'duration_seconds': seconds}, {'id': image_id, 'kind': 'image'}]})()
    payload = IdentityDetectionInput(video_media_id=video_id, reference_media_id=image_id, model_config_id=config['id'])
    with pytest.raises(ConfigError, match='identity_video_duration_invalid'):
        jobs.submit_new('identity_detection', payload, 'too-long', configs, monkey_media)
    assert not db.ai_jobs.find_one({'idempotency_key': 'too-long'})


def test_detection_upload_rejects_over_limit_before_transcoding(setup, monkeypatch):
    import json
    from types import SimpleNamespace
    media = setup[3]
    calls = []
    def probe(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout=json.dumps({'streams': [{'codec_type': 'video', 'width': 64, 'height': 64}],
                                                   'format': {'duration': 151}}).encode())
    monkeypatch.setattr('lumenx_prism.h3_reference_media.subprocess.run', probe)
    with pytest.raises(ConfigError, match='identity_video_duration_invalid'):
        put_reference(media, b'fixture', 'video', video_max_seconds=150)
    assert len(calls) == 1  # Probe only; no FFmpeg conversion of a rejected input.
