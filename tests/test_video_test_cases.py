import importlib.util
import io
import hashlib
import subprocess
from pathlib import Path
from uuid import uuid4

import mongomock
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lumenx_prism.api import app, get_video_test_cases, get_media
from lumenx_prism.media import MediaStore
from lumenx_prism.model_configs import ConfigError
from lumenx_prism.video_test_cases import VideoTestCases, CaseEdit, CaseReference, CaseCreate


@pytest.fixture
def repo():
    r = VideoTestCases(mongomock.MongoClient(tz_aware=True).lumenx_prism)
    r.indexes()
    return r


def seed(repo, key='demo', **overrides):
    values = dict(title='遮脸测试', project='idv2v', category='restylization', suite='basic',
                  source_media={'id': str(uuid4()), 'kind': 'video', 'sha256': 'a'*64}, source_sha256='a'*64,
                  references=[{'role': 'first_frame', 'media': {'id': str(uuid4()), 'kind': 'image'}}],
                  goal='改变画风', preserve='人物与动作', original_prompt='Original prompt\n',
                  prompts={'idv2v': 'original', 'remake': 'structured draft', 'ltx': 'draft'},
                  demonstrations=[], provenance={'source_path': '/fixture/source.mp4'}, notes=[])
    values.update(overrides)
    return repo.seed(key, **values)


def edit(row, **overrides):
    values = dict(expected_revision=row['revision'], title=row['title'], goal=row['goal'], preserve=row['preserve'],
                  idv2v_prompt='original', remake_prompt='structured draft', ltx_prompt='draft',
                  review={'segment_checked': True, 'reference_checked': True, 'intent_checked': True, 'notes': '已检查'})
    values.update(overrides)
    return CaseEdit(**values)


def test_seed_repeat_deduplicates_without_overwriting_human_edits(repo):
    row = seed(repo)
    changed = repo.edit(row['id'], edit(row, title='人工修订'))
    assert changed['preparation_status'] == 'ready'
    again = seed(repo)
    assert again['id'] == row['id'] and again['title'] == '人工修订'
    assert again['original_prompt'] == 'Original prompt\n'
    assert repo.collection.count_documents({}) == 1
    assert again['review_count'] == 1 and 'review_history' not in again


def test_incomplete_inputs_cannot_become_ready_by_ticking_checks(repo):
    row = seed(repo, references=[], prompts={'idv2v': 'original', 'remake': '', 'ltx': ''})
    result = repo.edit(row['id'], edit(row, remake_prompt='', ltx_prompt=''))
    assert result['preparation_status'] == 'needs_data'
    assert len(result['data_gaps']) == 2
    only_end = seed(repo, 'end-only', references=[{'role': 'keyframe', 'media': {'id': str(uuid4())}}])
    assert only_end['preparation_status'] == 'needs_data'


def test_showcase_is_never_confused_with_source_case(repo):
    row = seed(repo, suite='showcase', source_media=None, references=[])
    result = repo.edit(row['id'], edit(row))
    assert result['preparation_status'] == 'needs_data'
    assert '并排展示' in result['data_gaps'][0]


def test_model_adaptation_plan_keeps_source_frames_and_rates_explicit(repo):
    row = seed(repo, source_media={'id': str(uuid4()), 'kind': 'video', 'frame_count': 116, 'fps': '24/1'})
    plans = {p['model']: p['instructions'] for p in row['model_preparation']}
    assert '124计算帧' in plans['Viggle Remake'] and '裁回116帧' in plans['Viggle Remake']
    assert set(plans)=={'TeleStyle Video','Viggle Remake','ID-V2V'}
    slow = seed(repo, 'ten-fps', source_media={'id': str(uuid4()), 'kind': 'video', 'frame_count': 34, 'fps': '10/1'})
    assert '重采样到24fps' in slow['model_preparation'][1]['instructions']
    assert slow['source_media']['frame_count'] == 34


def test_filters_literal_search_pagination_and_shared_sources(repo):
    a = seed(repo, 'first')
    seed(repo, 'second', project='telestyle', suite='extended', title='A [demo]')
    assert repo.collection.count_documents({'source_sha256': a['source_sha256']}) == 2
    assert repo.list(q='[demo]')['total'] == 1
    assert repo.list(q='.*')['total'] == 0
    assert repo.list(project='telestyle', suite='extended')['total'] == 1
    assert repo.list(limit=1)['has_more']
    assert len(repo.list(limit=1, offset=1)['items']) == 1
    assert repo.list(status='ready')['total'] == 0


def test_revision_conflict_cannot_overwrite_another_review(repo):
    row = seed(repo)
    repo.edit(row['id'], edit(row, title='新版本'))
    with pytest.raises(ConfigError) as error:
        repo.edit(row['id'], edit(row, title='过期版本'))
    assert error.value.status == 409
    assert repo.get(row['id'])['title'] == '新版本'
    with pytest.raises(ConfigError) as missing: repo.get(str(uuid4()))
    assert missing.value.status == 404


def test_reference_replacement_resets_checks_preserves_history_and_kind(repo, tmp_path):
    row = seed(repo)
    row = repo.edit(row['id'], edit(row))
    media = MediaStore(repo.collection.database, tmp_path)
    b = io.BytesIO(); Image.new('RGB', (30, 20), 'blue').save(b, format='PNG')
    image = media.put(b.getvalue())
    changed = repo.attach_reference(row['id'], CaseReference(expected_revision=2, media_id=image['id']), media)
    assert not changed['review']['reference_checked'] and not changed['review']['intent_checked']
    assert changed['preparation_status'] == 'needs_review'
    assert changed['references'][0]['media']['id'] == image['id']
    assert repo.collection.find_one({'_id': row['id']})['review_history'][-1]['previous_references']
    with pytest.raises(ConfigError):
        repo.attach_reference(row['id'], CaseReference(expected_revision=2, media_id=image['id']), media)


def test_manual_create_rejects_wrong_media_kind_and_extracts_source_first_frame(repo, tmp_path):
    from lumenx_prism.video_media import put_video
    media = MediaStore(repo.collection.database, tmp_path/'media')
    b = io.BytesIO(); Image.new('RGB', (64, 64), 'blue').save(b, format='PNG')
    ref = media.put(b.getvalue())
    with pytest.raises(ConfigError) as invalid:
        repo.create(CaseCreate(title='invalid', source_media_id=ref['id']), media)
    assert invalid.value.code == 'video_test_source_invalid'
    path = tmp_path/'source.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=24',
                    '-frames:v','9','-c:v','libx264','-pix_fmt','yuv420p',str(path)],check=True,capture_output=True)
    source = put_video(media, path.read_bytes(), None, 'fixture')
    row = repo.create(CaseCreate(title='手动素材',source_media_id=source['id'],reference_media_id=ref['id'],
                                goal='改画风',preserve='保持结构',original_prompt='Exact manual prompt'),media)
    assert row['first_frame']['width'] == 64 and row['first_frame']['height'] == 64
    assert row['original_prompt_sha256'] == hashlib.sha256(b'Exact manual prompt').hexdigest()
    assert row['source_sha256'] == source['sha256']
    assert row['preparation_status'] == 'needs_data'  # Other model drafts still need preparation.


def test_api_auth_schema_no_jobs_and_immutable_original(repo, monkeypatch):
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED', 'true')
    monkeypatch.setenv('AI_SERVICE_API_KEY', 'fixture-token')
    row = seed(repo)
    app.dependency_overrides[get_video_test_cases] = lambda: repo
    try:
        with TestClient(app) as client:
            assert client.get('/tools/video-test-cases').status_code == 200
            assert client.get('/v1/video-test-cases').status_code == 401
            client.headers['Authorization'] = 'Bearer fixture-token'
            assert client.get('/v1/video-test-cases?project=idv2v').json()['total'] == 1
            assert client.get('/v1/video-test-cases?project=unknown').status_code == 422
            assert client.get('/v1/video-test-cases?limit=0').status_code == 422
            assert client.get('/v1/video-test-cases?status=ready').json()['total'] == 0
            response = client.put('/v1/video-test-cases/'+row['id'], json=edit(row).model_dump(mode='json'))
            assert response.status_code == 200 and response.json()['preparation_status'] == 'ready'
            assert response.headers['cache-control'] == 'no-store'
            assert client.put('/v1/video-test-cases/'+row['id'], json=edit(row).model_dump()).status_code == 409
            malicious = edit(response.json()).model_dump() | {'original_prompt': 'overwrite'}
            assert client.put('/v1/video-test-cases/'+row['id'], json=malicious).status_code == 422
            assert client.get('/v1/video-test-cases/'+str(uuid4())).status_code == 404
        assert repo.collection.database.ai_jobs.count_documents({}) == 0
        assert repo.collection.database.model_comfigs.count_documents({}) == 0
    finally:
        app.dependency_overrides.clear()


def test_importer_preserves_original_prompts_and_classifies_extra_keyframes(repo, tmp_path):
    spec = importlib.util.spec_from_file_location('video_case_import', Path(__file__).parents[1]/'scripts/import_video_test_cases.py')
    module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    folder = tmp_path/'test_samples/first_last_frame/two_women_spotlight';folder.mkdir(parents=True)
    (folder/'source.mp4').write_bytes(b'fixture')
    (folder/'prompt.txt').write_text('Exact original\n')
    (folder/'stylized_first_frame.png').write_bytes(b'image')
    (folder/'keyframes').mkdir();(folder/'keyframes/80.png').write_bytes(b'last')
    class FixtureImporter(module.Importer):
        def video(self, path): return {'id': str(uuid4()), 'kind': 'video', 'sha256': 'c'*64,
                                       'video_duration_seconds': 3.24, 'container_duration_seconds': 3.24}
        def image(self, path): return {'id': str(uuid4()), 'kind': 'image'}
        def first(self, path): return self.image(path)
    imp = FixtureImporter(repo, None)
    imp.add_idv2v(tmp_path/'test_samples');imp.add_idv2v(tmp_path/'test_samples')
    row = repo.list()['items'][0]
    assert repo.collection.count_documents({}) == 1
    assert row['suite'] == 'extended' and row['original_prompt'] == 'Exact original\n'
    assert row['references'][1]['frame_index'] == 80
    assert row['prompts']['idv2v'] == row['original_prompt']
    assert 'subject_definitions:' in row['prompts']['remake']
    assert row['preparation_status'] == 'needs_review'
