"""Bounded cache release observations; never interrupt a native execution."""
import time
from .jobs import utcnow


def release_cache(adapter, *, required_bytes=0, attempts=16, pause=.5):
    report = {'requested_at': utcnow(), 'scope': 'whole_device', 'samples': []}
    try:
        queue = adapter.json('GET', '/queue')
        if queue.get('queue_running') or queue.get('queue_pending'):
            return {**report, 'status': 'skipped_native_busy'}
        def sample():
            devices = adapter.json('GET', '/system_stats').get('devices', [])
            device = next((d for d in devices if d.get('type') == 'cuda'), {})
            free = device.get('vram_free')
            if not isinstance(free, int):
                raise ValueError('CUDA memory observation unavailable')
            return {'at': utcnow(), 'free_bytes': free, 'total_bytes': device.get('vram_total')}
        report['before'] = sample()
        adapter.client.post('/free', json={'unload_models': True, 'free_memory': True}).raise_for_status()
        stable = 0
        previous = report['before']['free_bytes']
        for index in range(attempts):
            time.sleep(pause)
            after = sample()
            report['samples'].append(after)
            free = after['free_bytes']
            stable = stable + 1 if abs(free - previous) <= 32 * 1024**2 else 0
            previous = free
            # Wait for several observations, rather than treating HTTP 200 as completion.
            if index >= 2 and stable >= 2 and free >= required_bytes:
                report['status'] = 'stable_observed'
                break
        else:
            report['status'] = 'memory_wait' if previous < required_bytes else 'not_stable'
        report['after'] = after
        report['reclaimed_bytes'] = after['free_bytes'] - report['before']['free_bytes']
        report['required_bytes'] = required_bytes
        report['note'] = 'Observed device memory stability; not proof that every CUDA object was unloaded.'
    except Exception as exc:
        report.update(status='cleanup_error', error=type(exc).__name__)
    report['finished_at'] = utcnow()
    return report


def finish_cleanup(adapter, jobs, job, group):
    """Only clean while this job still owns the physical GPU fence."""
    owner = jobs.collection.database.ai_resources.find_one({'_id': group, 'job_id': job['_id']})
    if owner is None or adapter is None:
        return
    report = adapter.cleanup()
    if isinstance(report, dict):
        jobs.update_owned(job, cache_cleanup=report)
