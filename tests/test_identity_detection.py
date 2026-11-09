import httpx
from PIL import Image

from lumenx_prism.identity_detection import _compare_frames, _intervals


def test_insightface_video_sampling_selects_only_the_best_matching_face(tmp_path):
    box = dict(left=0.1, top=0.2, width=0.3, height=0.4)
    other_box = dict(left=0.6, top=0.2, width=0.3, height=0.4)
    face = {'bbox': {'normalized': box}}
    other_face = {'bbox': {'normalized': other_box}}
    responses = iter([
        ('/v1/detect', {'faces': [face]}),
        ('/v1/detect', {'faces': [face]}),
        ('/v1/compare', {'similarity': 0.25}),
        ('/v1/detect', {'faces': [face]}),
        ('/v1/compare', {'similarity': 0.2}),
        ('/v1/detect', {'faces': [face, other_face]}),
        ('/v1/compare', {'similarity': 0.6}),
        ('/v1/compare', {'similarity': 0.8}),
        ('/v1/detect', {'faces': []}),
    ])

    def handle(request):
        path, result = next(responses)
        assert request.url.path == path
        assert request.headers['content-type'].startswith('multipart/form-data;')
        return httpx.Response(200, json=result)

    frames = []
    for index in range(4):
        path = tmp_path / f'{index}.jpg'
        Image.new('RGB', (100, 100)).save(path)
        frames.append(path)

    with httpx.Client(base_url='http://insightface', transport=httpx.MockTransport(handle)) as client:
        samples, selection = _compare_frames(client, frames, b'test reference', 'image/png', 0.4)

    assert selection == {'strategy': 'center_largest', 'detected_faces': 1, 'face_box': box}
    assert [sample['similarity'] for sample in samples] == [0.25, 0.2, 0.8, None]
    assert samples[2]['face_boxes'] == [
        {**box, 'similarity': 0.6, 'matched': False},
        {**other_box, 'similarity': 0.8, 'matched': True},
    ]
    assert _intervals(samples, 3.5) == [
        {'start_seconds': 0, 'end_seconds': 2, 'status': 'suspected_mismatch'},
        {'start_seconds': 3, 'end_seconds': 3.5, 'status': 'no_face'},
    ]


def test_center_weighting_prefers_centered_face_over_larger_edge_face():
    from lumenx_prism.identity_detection import _center_largest_score

    center = dict(x=85, y=35, width=30, height=30)
    edge = dict(x=0, y=25, width=50, height=50)
    assert _center_largest_score(center, (200, 100)) > _center_largest_score(edge, (200, 100))


def test_identity_worker_only_claims_identity_jobs():
    import mongomock
    from lumenx_prism.jobs import Jobs
    from lumenx_prism.worker import Worker

    jobs = Jobs(mongomock.MongoClient().db)
    identity = Worker(jobs, None, media=object(), capabilities='identity')
    text = Worker(jobs, None, media=object(), capabilities='text')
    assert identity.production_worker.kinds == ['identity_detection']
    assert not identity.handles_text
    assert identity.image_worker is None
    assert 'identity_detection' not in text.production_worker.kinds
