import io
import json
from datetime import timedelta
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from test_images import setup
from lumenx_prism.api import app, get_jobs, get_media, get_model_configs
from lumenx_prism.comfy_control import GPUControl
from lumenx_prism.image_jobs import ImageWorker
from lumenx_prism.image_schemas import ImageRequest
from lumenx_prism.jobs import utcnow
from lumenx_prism.model_configs import ModelConfigInput
from lumenx_prism.wan_images import WanImages


def png(width, height):
    data = io.BytesIO()
    Image.new('RGB', (width, height), 'blue').save(data, format='PNG')
    return data.getvalue()


def configure(configs):
    return configs.save(ModelConfigInput(
        name='Wan Pro', kind='image', provider='dashscope', protocol='custom_http',
        model='wan2.7-image-pro', base_url='https://dashscope.aliyuncs.com/api/v1',
        api_key='provider-secret', parameters={'poll_seconds': 0.05}
    ))['id']


def test_wan_api_worker_and_matching_output_canvas(setup, monkeypatch):
    jobs, configs, media, _, qwen = setup
    wan_id = configure(configs)
    qwen_id = configs.resolve_image_model()['_id']
    reference = media.put(png(1001, 701))
    second = media.put(png(800, 800))
    upstream_id = str(uuid4())
    result_url = 'https://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/result.png'
    input_body = {}
    requests = []

    def upstream(request):
        requests.append(request)
        if request.method == 'POST':
            input_body.update(json.loads(request.content))
            assert request.url.path == '/api/v1/services/aigc/image-generation/generation'
            assert request.headers['x-dashscope-async'] == 'enable'
            assert request.headers['authorization'] == 'Bearer provider-secret'
            return httpx.Response(200, json={'output': {'task_id': upstream_id}})
        if request.url.path == '/api/v1/tasks/' + upstream_id:
            return httpx.Response(200, json={'output': {'task_status': 'SUCCEEDED', 'choices': [
                {'message': {'content': [{'type': 'image', 'image': result_url}]}}
            ]}})
        assert str(request.url) == result_url
        assert 'authorization' not in request.headers
        return httpx.Response(200, content=png(1008, 704))

    def adapter(config):
        client = WanImages(config)
        client.client.close()
        client.client = httpx.Client(base_url=config['base_url']+'/', transport=httpx.MockTransport(upstream))
        return client

    monkeypatch.delenv('AI_SERVICE_API_KEY', raising=False)
    app.dependency_overrides.update({get_jobs: lambda: jobs, get_model_configs: lambda: configs, get_media: lambda: media})
    try:
        with TestClient(app) as client:
            options = client.get('/v1/images/prompt-models').json()
            assert options['default_id'] == qwen_id
            assert [option['id'] for option in options['items']] == [qwen_id, wan_id]
            assert 'provider-secret' not in str(options)
            assert client.put(f'/v1/model-configs/{wan_id}/image-generation').status_code == 422
            body = {'prompt_mode': 'raw', 'prompt': 'Make the background green', 'model_config_id': wan_id,
                    'reference_media_ids': [reference['id'], second['id']], 'match_reference_size': True}
            queued = client.post('/v1/images/generate/jobs', json=body, headers={'Idempotency-Key': 'wan-edit'})
            assert queued.status_code == 202
            assert client.post('/v1/images/generate/jobs', json={**body, 'negative_prompt': 'blue'},
                               headers={'Idempotency-Key': 'wan-invalid'}).status_code == 422
            gpu = GPUControl(jobs.collection.database)
            assert gpu.pause()['queued'] == 0
            assert client.get('/v1/jobs?type=image_generation&gpu_only=true').json()['total'] == 0
            worker = ImageWorker(jobs, configs, media, 'test', adapter_factory=lambda _: qwen, wan_factory=adapter)
            assert worker.run_once()
            row = client.get('/v1/jobs/' + queued.json()['id']).json()
            assert row['status'] == 'succeeded'
            assert client.get('/v1/gpu/jobs/history').json()['total'] == 0
            artifact = row['result']['artifacts'][0]
            assert (artifact['width'], artifact['height']) == (1001, 701)
            assert client.get(artifact['download_url']).status_code == 200
            assert len(requests) == 3 and input_body['model'] == 'wan2.7-image-pro'
            assert input_body['parameters']['size'] == '1001*701'
            content = input_body['input']['messages'][0]['content']
            assert content[0]['image'].startswith('data:image/png;base64,')
            assert content[0]['image'] != content[1]['image']
            assert content[2] == {'text': body['prompt']}
            qwen.submit.assert_not_called()
    finally:
        app.dependency_overrides.clear()


def test_wan_ambiguous_submission_is_never_replayed(setup):
    jobs, configs, media, _, qwen = setup
    wan_id = configure(configs)
    request = ImageRequest(prompt_mode='raw', prompt='A boat at sunrise', model_config_id=wan_id)
    job = jobs.submit_image(request, 'wan-interrupted', configs.resolve_image_model(wan_id), media)
    claim = jobs.claim_image('previous-worker', 60)
    jobs.update_owned(claim, executions=[{'index': 0, 'state': 'submitting'}])
    jobs.collection.update_one({'_id': claim['_id']}, {'$set': {'lease_until': utcnow()-timedelta(seconds=1)}})
    worker = ImageWorker(jobs, configs, media, 'test', wan_factory=lambda _: qwen)
    assert worker.run_once()
    assert jobs.get(job['id'])['error_code'] == 'execution_outcome_unknown'
    qwen.submit.assert_not_called()
