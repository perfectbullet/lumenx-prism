"""Multi-role detection uses only existing InsightFace HTTP primitives."""
import io
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError

from lumenx_prism.identity_multirole import (
    MultiIdentityInput, assign_faces, compare_multiple_frames, select_reference_face,
)
from test_production import setup
from test_identity_calibration import video


def face(left=.1, width=.2, height=.3):
    return {'bbox': {'normalized': {'left': left, 'top': .1, 'width': width, 'height': height}}, 'detection_score': .95}


def test_exact_assignment_does_not_use_greedy_or_duplicate_faces():
    # Greedy would consume face 0 for A and leave B without a valid face.
    assert assign_faces([[.90, .80], [.85, None]]) == {0: 1, 1: 0}
    assert assign_faces([[None], [None]]) == {}
    assert len(assign_faces([[.8], [.9]])) == 1


def test_input_rejects_repeated_roles_and_reference_cards():
    data = dict(video_media_id=str(uuid4()), model_config_id=str(uuid4()),
                characters=[dict(character_id='a', reference_media_id=str(uuid4()))])
    assert MultiIdentityInput(**data).characters[0].reference_mode == 'auto'
    data['characters'] *= 2
    with pytest.raises(ValidationError):
        MultiIdentityInput(**data)


def test_three_view_card_uses_largest_face_and_preserves_original():
    stream = io.BytesIO(); Image.new('RGB', (900, 500)).save(stream, 'PNG')
    original = stream.getvalue()
    def handle(request):
        assert request.url.path == '/v1/detect'
        return httpx.Response(200, json={'faces': [face(.5, .05, .08), face(.03, .3, .7)]})
    with httpx.Client(base_url='http://identity/', transport=httpx.MockTransport(handle)) as client:
        cropped, selection = select_reference_face(client, original, 'image/png')
    assert selection['detected_faces'] == 2
    assert selection['strategy'] == 'largest_face'
    assert selection['face_box']['left'] == .03
    assert Image.open(io.BytesIO(cropped)).width < 900
    assert stream.getvalue() == original


def test_named_and_unnamed_roles_use_embeddings_once_for_references(tmp_path):
    frame = tmp_path/'001.jpg'; Image.new('RGB', (100, 100)).save(frame)
    image = io.BytesIO(); Image.new('RGB', (100, 100)).save(image, 'PNG')
    calls = []
    embeddings = iter([[1., 0.], [0., 1.], [0., 1.], [1., 0.]])
    def handle(request):
        calls.append(request.url.path)
        if request.url.path == '/v1/detect':
            # Reference cards each have a single face; frame has two.
            count = 1 if len(calls) <= 4 else 2
            return httpx.Response(200, json={'faces': [face(.05)] if count == 1 else [face(.05), face(.65)]})
        assert request.url.path == '/v1/embeddings'
        return httpx.Response(200, json={'model': {'id': 'same-model'}, 'faces': [{'embedding': next(embeddings)}]})
    roles = [dict(character_id='a', name='小林', reference_media_id='ref-a', reference_mode='auto'),
             dict(character_id='b', name='', reference_media_id='ref-b', reference_mode='auto')]
    with httpx.Client(base_url='http://identity/', transport=httpx.MockTransport(handle)) as client:
        samples, references = compare_multiple_frames(client, [frame], roles,
            [dict(id='ref-a', mime_type='image/png'), dict(id='ref-b', mime_type='image/png')],
            lambda ref: image.getvalue(), .4)
    assert [r['display_name'] for r in references] == ['小林', 'B']
    assert samples[0]['face_boxes'][0]['character_id'] == 'b'
    assert samples[0]['face_boxes'][1]['character_id'] == 'a'
    assert all(r['status'] == 'matched' for r in samples[0]['characters'])
    assert calls.count('/v1/embeddings') == 4
    assert not any('embedding' in r for r in references)


def test_reference_without_face_does_not_call_embedding():
    from lumenx_prism.model_configs import ConfigError
    image = io.BytesIO(); Image.new('RGB', (100, 100)).save(image, 'PNG')
    with httpx.Client(base_url='http://identity/', transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={'faces': []}))) as client:
        with pytest.raises(ConfigError, match='identity_reference_no_face'):
            select_reference_face(client, image.getvalue(), 'image/png')


def test_multirole_api_snapshots_names_and_rejects_calibration(setup, monkeypatch):
    from fastapi.testclient import TestClient
    from lumenx_prism.api import app, get_jobs, get_model_configs, get_media
    from lumenx_prism.identity_calibration import CalibrationInput
    from lumenx_prism.model_configs import ModelConfigInput, ConfigError
    db, jobs, configs, media, *_ = setup
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED', 'false')
    detector = configs.save(ModelConfigInput(name='identity', kind='video', provider='insightface',
        protocol='custom_http', model='buffalo_l', base_url='http://identity', api_key='test'))
    ref = next(media.collection.find({'kind': 'image'}))['id']
    db.prism_work_variants.insert_one({'kind': 'character', 'name': '林月', 'selected': {'media': {'id': ref}}})
    original = video(media)
    payload = dict(video_media_id=original['id'], model_config_id=detector['id'],
                   characters=[dict(character_id='lin', reference_media_id=ref)])
    app.dependency_overrides.update({get_jobs: lambda: jobs, get_model_configs: lambda: configs, get_media: lambda: media})
    try:
        with TestClient(app) as client:
            first = client.post('/v2/videos/identity-detection/jobs', json=payload, headers={'Idempotency-Key': 'multi'})
            assert first.status_code == 202, first.text
            row = first.json()
            assert row['request']['characters'][0]['name'] == '林月'
            assert [r['kind'] for r in row['reference_snapshot']] == ['video', 'image']
            assert client.post('/v2/videos/identity-detection/jobs', json=payload,
                headers={'Idempotency-Key': 'multi'}).json()['id'] == row['id']
            payload['characters'][0]['name'] = 'changed'
            assert client.post('/v2/videos/identity-detection/jobs', json=payload,
                headers={'Idempotency-Key': 'multi'}).status_code == 409
        db.ai_jobs.update_one({'_id': row['id']}, {'$set': {'status': 'succeeded'}})
        from lumenx_prism.identity_calibration import calibration_source
        with pytest.raises(ConfigError, match='calibration_single_subject_detection_required'):
            calibration_source(jobs, row['id'], configs, media)
    finally:
        app.dependency_overrides.clear()


def test_reference_preview_persists_crop_and_detects_scene_without_a_face(setup, monkeypatch):
    from lumenx_prism.identity_multirole import preview_reference, ReferenceFaceInput
    from lumenx_prism.model_configs import ModelConfigInput, ConfigError
    db, _, configs, media, *_ = setup
    detector = configs.save(ModelConfigInput(name='identity', kind='video', provider='insightface',
        protocol='custom_http', model='buffalo_l', base_url='http://identity', api_key='test'))
    ref = next(media.collection.find({'kind': 'image'}))['id']
    responses = iter([{'faces': [face()]}, {'faces': []}])
    monkeypatch.setattr('lumenx_prism.identity_multirole.client_for', lambda config:
        httpx.Client(base_url='http://identity/', transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=next(responses)))))
    payload = ReferenceFaceInput(reference_media_id=ref, model_config_id=detector['id'])
    result = preview_reference(media, configs, payload)
    assert result['original_media_id'] == ref
    assert result['reference']['id'] != ref
    assert media.get(ref)
    with pytest.raises(ConfigError, match='identity_reference_no_face'):
        preview_reference(media, configs, payload)


def test_annotation_names_are_literal_utf8_text(tmp_path, monkeypatch):
    from lumenx_prism.identity_detection import _render_annotation
    commands = []
    monkeypatch.setattr('lumenx_prism.identity_detection.subprocess.run', lambda args, **kwargs: commands.append(args))
    samples = [dict(timestamp_seconds=0, face_boxes=[dict(left=.1, top=.1, width=.3, height=.3,
        matched=True, similarity=.9, display_name="林月: 'A', %{evil}")])]
    _render_annotation(tmp_path/'source.mp4', tmp_path/'result.mp4', samples)
    assert "林月: 'A', %{evil}" in next(tmp_path.glob('identity-label-*.txt')).read_text()
    assert 'expansion=none' in (tmp_path/'result.filters.txt').read_text()
    assert not any('林月' in arg for arg in commands[0])
