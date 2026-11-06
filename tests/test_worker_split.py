"""Split consumers use the same durable queue and physical GPU fences."""
import threading
from unittest.mock import Mock

import pytest

from test_images import setup
from test_h3_reference import request_for
from lumenx_prism.worker import Worker
from lumenx_prism.production_jobs import ProductionJobs
from lumenx_prism.model_configs import ModelConfigInput
from lumenx_prism.comfy_control import GPUControl


def test_consumer_scopes_do_not_claim_other_task_types(setup, monkeypatch):
    jobs, configs, media, *_ = setup
    workers = {mode: Worker(jobs, configs, media=media, capabilities=mode)
               for mode in ('image', 'video', 'text')}
    assert workers['image'].production_worker is None
    assert workers['video'].image_worker is None
    assert workers['video'].production_worker.kinds == ['video_generation']
    assert workers['text'].image_worker is None
    assert 'video_generation' not in workers['text'].production_worker.kinds
    assert 'video_assembly' in workers['text'].production_worker.kinds
    monkeypatch.setattr(jobs, 'claim', Mock(side_effect=AssertionError('GPU claimed text')))
    batches = Mock(side_effect=AssertionError('GPU advanced text batches'))
    monkeypatch.setattr('lumenx_prism.work_assets.advance_batches', batches)
    assert not workers['image'].run_once()
    assert not workers['video'].run_once()


def test_image_finishes_while_video_is_still_executing_on_other_gpu(setup, monkeypatch):
    jobs, configs, media, request, image_adapter = setup
    config = configs.save(ModelConfigInput(
        name='Video GPU', kind='video', provider='comfyui', protocol='custom_http',
        model='minimax-h3-ref2va', base_url='http://video.invalid',
        parameters={'resource_group': 'video-gpu', 'poll_seconds': .05}))
    configs.bind_production_model('video_generation', config['id'])
    video_jobs = ProductionJobs(jobs.collection.database)
    video = video_jobs.submit_new('video_generation', request_for(media), 'parallel-video', configs, media)
    image = jobs.submit_image(request, 'parallel-image', configs.resolve_image_model(), media)
    image_worker = Worker(jobs, configs, media=media, capabilities='image')
    video_worker = Worker(jobs, configs, media=media, capabilities='video')
    image_worker.image_worker.adapter_factory = lambda _: image_adapter
    started, finish = threading.Event(), threading.Event()
    video_adapter = Mock()
    video_adapter.actual_model = 'h3'
    video_adapter.usage = None
    video_adapter.idle.return_value = True
    video_adapter.upload.return_value = 'ref.png'
    video_adapter.submit.return_value = 'video-prompt'

    def history(_):
        started.set()
        assert finish.wait(10), 'Image worker blocked behind video'
        return {'status': {'completed': True, 'status_str': 'success'},
                'outputs': {'92': {'videos': [{'filename': 'out.mp4'}]}}}

    video_adapter.history.side_effect = history
    video_worker.production_worker.adapter_factory = lambda _: video_adapter
    monkeypatch.setattr('lumenx_prism.production_worker.put_video',
                        lambda *a, **kw: {'id': 'test-video', 'has_audio': True})
    thread = threading.Thread(target=video_worker.run_once)
    thread.start()
    try:
        assert started.wait(5)
        assert image_worker.run_once()
        assert jobs.get(image['id'])['status'] == 'succeeded'
        assert jobs.get(video['id'])['status'] == 'running'
        assert thread.is_alive()
    finally:
        finish.set()
        thread.join(10)
    assert not thread.is_alive()
    assert jobs.get(video['id'])['status'] == 'succeeded'
    assert jobs.collection.database.ai_resources.count_documents({}) == 0


def test_split_workers_keep_shared_gpu_lock_and_pause(setup):
    jobs, configs, media, request, _ = setup
    image = jobs.submit_image(request, 'paused-image', configs.resolve_image_model(), media)
    video_jobs = ProductionJobs(jobs.collection.database)
    # Both types retain the same physical GPU fence even from separate consumers.
    assert jobs.acquire({'_id': image['id']}, 'shared-gpu')
    assert not video_jobs.acquire({'_id': 'other-video'}, 'shared-gpu')
    assert video_jobs.acquire({'_id': 'other-video'}, 'another-gpu')
    GPUControl(jobs.collection.database).pause()
    assert not Worker(jobs, configs, media=media, capabilities='image').run_once()
    assert not Worker(jobs, configs, media=media, capabilities='video').run_once()
    assert jobs.get(image['id'])['status'] == 'queued'
    GPUControl(jobs.collection.database).resume()
    assert jobs.claim_image('image-worker', 60)['_id'] == image['id']
