from unittest.mock import Mock
import httpx
from lumenx_prism.gpu_cache import release_cache, finish_cleanup


def adapter(free, busy=False):
    a=Mock()
    values=iter(free)
    def call(method,path):
        if path=='/queue':return {'queue_running':['other'] if busy else [],'queue_pending':[]}
        return {'devices':[{'type':'cuda','vram_free':next(values),'vram_total':1000}]}
    a.json.side_effect=call
    return a


def test_release_waits_for_observations_not_http_ack():
    a=adapter([10,20,90,90,90])
    r=release_cache(a,required_bytes=80,attempts=4,pause=0)
    assert r['status']=='stable_observed' and len(r['samples'])>=3
    assert r['before']['free_bytes']==10 and r['after']['free_bytes']==90
    a.client.post.assert_called_once()


def test_external_gpu_occupancy_returns_wait():
    r=release_cache(adapter([10]*5),required_bytes=80,attempts=4,pause=0)
    assert r['status']=='memory_wait'


def test_busy_native_queue_never_receives_free():
    a=adapter([],busy=True)
    assert release_cache(a,pause=0)['status']=='skipped_native_busy'
    a.client.post.assert_not_called()


def test_cleanup_requires_resource_ownership():
    jobs=Mock();a=Mock();jobs.collection.database.ai_resources.find_one.return_value=None
    finish_cleanup(a,jobs,{'_id':'job'},'gpu')
    a.cleanup.assert_not_called()


def test_cleanup_failure_is_recorded():
    a=adapter([10]);a.client.post.side_effect=httpx.ConnectError('offline')
    r=release_cache(a,pause=0)
    assert r['status']=='cleanup_error' and r['error']=='ConnectError'
