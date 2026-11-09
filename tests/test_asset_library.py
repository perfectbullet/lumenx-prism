"""Persisted imports must not masquerade as generation jobs or change frozen inputs."""
import io
from copy import deepcopy
from uuid import uuid4
import mongomock
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from lumenx_prism.api import app, get_jobs, get_media
from lumenx_prism.jobs import Jobs, utcnow
from lumenx_prism.media import MediaStore
from lumenx_prism.works import Works, WorkCreate
from lumenx_prism.asset_library import AssetLibrary, AssetCreate, AssetEdit, ReferenceImport, ReferenceSelect
from lumenx_prism.model_configs import ConfigError


@pytest.fixture
def env(tmp_path):
    db=mongomock.MongoClient(tz_aware=True).db
    media=MediaStore(db,tmp_path/'media')
    works=Works(db)
    work=works.create(WorkCreate(title='外部剧本',kind='script',text='第一集\n已有剧本，无须模型分析。'))
    store=AssetLibrary(db,media)
    return db,media,works,work,store


def image(media,color='red'):
    data=io.BytesIO();Image.new('RGB',(64,64),color).save(data,format='PNG')
    return media.put(data.getvalue())


def create(env,key='new',**kwargs):
    name=kwargs.pop('name','角色甲' if key=='new' or kwargs.get('asset_id') else '角色甲 '+key)
    return env[-1].create(env[3]['id'],AssetCreate(kind='character',name=name,**kwargs),key)


def test_manual_import_without_edition_or_entity_job_is_idempotent(env):
    db,media,works,work,store=env
    row=create(env)
    assert create(env)['id']==row['id']
    assert db.prism_work_assets.count_documents({})==1
    assert db.prism_work_editions.count_documents({})==db.ai_jobs.count_documents({})==0
    with pytest.raises(ConfigError,match='idempotency_conflict'):
        store.create(work['id'],AssetCreate(kind='character',name='另外一个'), 'new')
    with pytest.raises(ConfigError,match='asset_name_exists'):
        create(env,'another',name=row['name'])  # reject, never silently merge identities


def test_new_view_reuses_identity_and_rejects_foreign_identity(env):
    db,media,works,work,store=env
    first=create(env)
    other=create(env,'view',asset_id=first['asset_id'],variant_name='晚装')
    assert other['asset_id']==first['asset_id'] and other['id']!=first['id']
    foreign=works.create(WorkCreate(title='另一个作品',kind='story',text='不同的人物'))
    with pytest.raises(ConfigError,match='identity_mismatch'):
        store.create(foreign['id'],AssetCreate(kind='character',name=first['name'],asset_id=first['asset_id']),'foreign')


def test_attach_and_reselect_preserves_files_jobs_and_history(env):
    db,media,works,work,store=env
    row=create(env);a=image(media);b=image(media,'blue')
    frozen={'_id':str(uuid4()),'type':'video_generation','request':{'reference_media_ids':[a['id']]}}
    db.ai_jobs.insert_one(deepcopy(frozen))
    payload=ReferenceImport(revision=1,media_id=a['id'],label='外部图',select=True)
    row=store.attach(work['id'],row['id'],payload)
    row=store.attach(work['id'],row['id'],ReferenceImport(revision=row['revision'],media_id=b['id'],label='新候选'))
    assert row['selected']['media']['id']==a['id'] and row['selected']['job_id'] is None
    row=store.select(work['id'],row['id'],ReferenceSelect(revision=row['revision'],media_id=b['id']))
    # Retrying the old bind does not undo a later selection or append another reference.
    again=store.attach(work['id'],row['id'],payload)
    assert again['selected']['media']['id']==b['id'] and len(again['media_references'])==2
    detail=store.detail(work['id'],row['id'])
    assert detail['selection_history'][-1]['previous_media_id']==a['id']
    assert db.ai_jobs.find_one({'_id':frozen['_id']})==frozen
    assert media.get(a['id'])[1].exists()
    assert db.ai_jobs.count_documents({})==1


def test_stale_revision_cannot_overwrite_selection_or_edit(env):
    db,media,works,work,store=env
    row=create(env);a=image(media);b=image(media,'blue')
    row=store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=a['id'],select=True))
    with pytest.raises(ConfigError,match='revision_conflict'):
        store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=b['id'],select=True))
    with pytest.raises(ConfigError,match='revision_conflict'):
        store.edit(work['id'],row['id'],AssetEdit(revision=1,variant_name='覆盖'))
    assert store.detail(work['id'],row['id'])['variant']['selected']['media']['id']==a['id']


def test_generated_candidates_and_external_uploads_share_library(env):
    db,media,works,work,store=env
    row=create(env);a=image(media)
    job_id=str(uuid4())
    db.ai_jobs.insert_one({'_id':job_id,'type':'image_generation','status':'succeeded','created_at':utcnow(),
        'request':{'source_context':{'work_id':work['id'],'variant_id':row['id']}},'result':{'artifacts':[a]}})
    assert store.detail(work['id'],row['id'])['references'][0]['source_job_id']==job_id
    selected=store.select(work['id'],row['id'],ReferenceSelect(revision=1,media_id=a['id']))
    assert selected['selected']['job_id']==job_id
    with pytest.raises(ConfigError,match='candidate_invalid'):
        store.select(work['id'],row['id'],ReferenceSelect(revision=2,media_id=uuid4()))


def test_cross_work_variant_missing_file_and_wrong_media_kind_rejected(env):
    db,media,works,work,store=env
    row=create(env);a=image(media)
    foreign=works.create(WorkCreate(title='另一本',kind='novel',text='内容'))
    with pytest.raises(ConfigError,match='not_found'):
        store.attach(foreign['id'],row['id'],ReferenceImport(revision=1,media_id=a['id']))
    with pytest.raises(ConfigError,match='kind_mismatch'):
        store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=a['id'],role='audio'))
    media.get(a['id'])[1].unlink()
    with pytest.raises(ConfigError,match='unavailable'):
        store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=a['id']))


def test_list_literal_search_pagination_and_existing_entities(env):
    db,media,works,work,store=env
    for i in range(4):create(env,str(i),variant_name='外观'+str(i),tags=['校服'])
    assert store.list(work['id'],q='校服',limit=2)['has_more']
    assert len(store.list(work['id'],offset=2,limit=2)['items'])==2
    assert store.list(work['id'],q='.*')['total']==0
    assert store.list(work['id'],kind='scene')['total']==0
    # Catalogs created by entity confirmation need no migration.
    db.prism_work_variants.insert_one({'_id':str(uuid4()),'work_id':work['id'],'kind':'prop','name':'旧道具','revision':1})
    assert store.list(work['id'],kind='prop')['total']==1


def test_asset_library_http_roundtrip_and_auth(env,monkeypatch):
    db,media,works,work,store=env
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','unit-test')
    app.dependency_overrides[get_jobs]=lambda:Jobs(db)
    app.dependency_overrides[get_media]=lambda:media
    h={'Authorization':'Bearer unit-test','Idempotency-Key':'api-import'}
    try:
        with TestClient(app) as client:
            assert client.get('/tools/assets').status_code==200
            assert client.get('/v1/works/'+work['id']+'/asset-library').status_code==401
            url='/v1/works/'+work['id']+'/assets'
            response=client.post(url,headers=h,json={'kind':'scene','name':'实训厅'})
            assert response.status_code==201
            row=response.json();a=image(media)
            r=client.post(url+'/'+row['id']+'/references',headers=h,json={'revision':1,'media_id':a['id'],'role':'scene_view','select':True})
            assert r.status_code==200 and r.json()['selected']['media']['id']==a['id']
            assert client.get(url+'/'+row['id']+'/library',headers=h).json()['references'][0]['media']['id']==a['id']
            assert client.get('/v1/works/'+work['id']+'/asset-library?kind=scene',headers=h).json()['total']==1
            grouped=client.get('/v1/works/'+work['id']+'/asset-library?grouped=true',headers=h).json()
            assert grouped['total']==1 and grouped['items'][0]['variant_count']==1
    finally:
        app.dependency_overrides.clear()


def test_import_keeps_origin_job_as_provenance_not_fake_variant_job(env):
    db,media,works,work,store=env
    row=create(env);a=image(media);origin=str(uuid4())
    media.collection.update_one({'_id':a['id']},{'$set':{'job_id':origin}})
    row=store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=a['id'],select=True))
    assert row['selected']['job_id'] is None
    assert row['selected']['source_job_id']==origin
    assert store.detail(work['id'],row['id'])['references'][0]['source_job_id']==origin


def test_imported_file_can_recover_original_raw_prompt_by_hash(env):
    db,media,works,work,store=env
    row=create(env);a=image(media);source=str(uuid4())
    db.ai_jobs.insert_one({'_id':source,'type':'image_generation','status':'succeeded','created_at':utcnow(),
        'request':{'prompt_mode':'raw','prompt':'Original three-panel character sheet.','negative_prompt':'watermark',
                   'width':1344,'height':768,'seed':8}, 'result':{'artifacts':[a]}})
    # An uploaded copy can have a different UUID but identical bytes.
    copied=image(media)
    store.attach(work['id'],row['id'],ReferenceImport(revision=1,media_id=copied['id'],select=True))
    data=store.detail(work['id'],row['id'])['generation_input']
    assert data['source_job_id']==source and data['prompt']=='Original three-panel character sheet.'
    assert data['negative_prompt']=='watermark' and data['batch_size']==4
    assert data['source_context']['variant_id']==row['id']
    assert 'model_config_id' not in data  # new tasks use current default routing


def test_missing_original_prompt_uses_description_without_asset_template(env):
    db,media,works,work,store=env
    row=create(env,description='这是用户已有的描述。')
    data=store.detail(work['id'],row['id'])['generation_input']
    assert data['source_kind']=='asset_description' and data['source_job_id'] is None
    assert data['prompt']=='这是用户已有的描述。'


def test_raw_image_history_can_filter_specific_variant(env,monkeypatch):
    db,media,works,work,store=env
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
    rows=[create(env,'a'),create(env,'b')]
    from lumenx_prism.image_jobs import ImageJobs
    from lumenx_prism.image_schemas import ImageRequest
    from lumenx_prism.model_configs import ModelConfigs,ModelConfigInput
    configs=ModelConfigs(db)
    config=configs.save(ModelConfigInput(name='mock',kind='image',provider='comfyui',protocol='custom_http',model='qwen-image-2.1',base_url='http://mock',parameters={'resource_group':'test'}))
    configs.bind_image_model(config['id'])
    for i,row in enumerate(rows):
        ImageJobs(db).submit_image(ImageRequest(prompt_mode='raw',prompt='Raw prompt '+str(i),source_context={
            'work_id':work['id'],'asset_id':row['asset_id'],'variant_id':row['id']}), 'raw-scope-'+str(i),configs.resolve_image_model(),media)
    app.dependency_overrides[get_jobs]=lambda:Jobs(db)
    app.dependency_overrides[get_media]=lambda:media
    try:
        with TestClient(app) as client:
            result=client.get('/v1/jobs',params={'type':'image_generation','prompt_mode':'raw','work_id':work['id'],'variant_id':rows[0]['id']})
            assert result.status_code==200 and result.json()['total']==1
            assert client.get('/v1/jobs?type=image_generation&prompt_mode=raw').json()['total']==2
            assert client.get('/v1/jobs?variant_id=invalid').status_code==422
    finally:app.dependency_overrides.clear()


def test_grouped_cards_keep_identity_views_together_before_pagination(env):
    db,media,works,work,store=env
    first=create(env)
    second=create(env,'night',asset_id=first['asset_id'],variant_name='夜间服装')
    create(env,'other')
    page=store.list(work['id'],grouped=True,limit=1)
    assert page['total']==2 and page['has_more']
    matched=store.list(work['id'],grouped=True,q='夜间服装')
    assert matched['total']==1 and matched['items'][0]['variant_count']==2
    assert {v['id'] for v in matched['items'][0]['variants']}=={first['id'],second['id']}
    assert len(store.list(work['id'])['items'])==3  # flat API stays compatible
    assert len(store.detail(work['id'],second['id'])['variants'])==2


def test_name_guard_covers_legacy_identity_normalization_and_other_work(env):
    db,media,works,work,store=env
    db.prism_work_assets.insert_one({'_id':str(uuid4()),'work_id':work['id'],'kind':'character','name':'  Alice  '})
    with pytest.raises(ConfigError,match='asset_name_exists'):
        create(env,'duplicate',name='ＡＬＩＣＥ')
    other=works.create(WorkCreate(title='另一部作品',kind='script',text='不同故事。'))
    assert store.create(other['id'],AssetCreate(kind='character',name='Alice'),'other')['name']=='Alice'
    assert store.create(work['id'],AssetCreate(kind='prop',name='Alice'),'prop')['kind']=='prop'


def test_variant_names_cannot_repeat_on_create_or_rename(env):
    db,media,works,work,store=env
    first=create(env)
    with pytest.raises(ConfigError,match='variant_name_exists'):
        create(env,'same-view',asset_id=first['asset_id'])
    second=create(env,'night',asset_id=first['asset_id'],variant_name='夜间服装')
    with pytest.raises(ConfigError,match='variant_name_exists'):
        store.edit(work['id'],second['id'],AssetEdit(revision=second['revision'],variant_name=first['variant_name']))
    assert store.row(work['id'],second['id'])['variant_name']=='夜间服装'


def test_partial_unique_indexes_protect_concurrent_manual_name_reservation(env):
    from pymongo.errors import DuplicateKeyError
    db,media,works,work,store=env
    first=create(env)
    with pytest.raises(DuplicateKeyError):
        db.prism_work_assets.insert_one({'_id':str(uuid4()),'work_id':work['id'],'kind':'character',
            'name':'角色甲','library_name_key':store.name_key(first['name'])})
