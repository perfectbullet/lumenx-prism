from datetime import datetime, timezone, timedelta
from uuid import uuid4
import mongomock
import pytest
from fastapi.testclient import TestClient
from lumenx_prism.api import app, get_jobs
from lumenx_prism.jobs import Jobs
from lumenx_prism.idv2v import GENERATION, PREPARATION
from lumenx_prism.remake import KIND as REMAKE
from lumenx_prism.style_transfer import KIND as STYLE


@pytest.fixture
def history(monkeypatch):
    db=mongomock.MongoClient(tz_aware=True).lumenx_prism
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
    app.dependency_overrides[get_jobs]=lambda:Jobs(db)
    start=datetime(2026,11,20,tzinfo=timezone.utc)
    rows={}
    for kind in [GENERATION,REMAKE,STYLE,PREPARATION]:
        rows[kind]=[]
        for i,(status,quality,reviewed) in enumerate([
            ('succeeded','pending_review',False),('succeeded','accepted',True),
            ('succeeded','rejected',False),('succeeded','pending_review',True),
            ('failed','pending_review',False),('running','pending_review',False),
            ('queued','pending_review',False),('cancelled','pending_review',False),
        ]):
            row={'_id':str(uuid4()),'type':kind,'status':status,'phase':'test',
                 'request':{'name':'夜间批测 · '+str(i),'source_video_media_id':str(uuid4()),'stylized_first_frame_media_id':str(uuid4()),'first_frame_aligned':True},'quality_status':quality,
                 'created_at':start+timedelta(days=i),'model_config':{},
                 'source_spec':{'width':480,'height':832},'effective_parameters':{},'result':None}
            if reviewed:row['reviewed_at']=start+timedelta(days=10)
            db.ai_jobs.insert_one(row);rows[kind].append(row)
    with TestClient(app) as client:yield client,db,rows
    app.dependency_overrides.clear()


@pytest.mark.parametrize('path,kind',[('idv2v',GENERATION),('remake',REMAKE),('style-transfer',STYLE)])
def test_filter_review_status_time_sort_and_pagination(history,path,kind):
    c,db,rows=history;base='/v1/'+path+'/jobs'
    def get(**params):
        response=c.get(base,params=params);assert response.status_code==200,response.text;return response.json()
    assert get()['total']==8
    unreviewed=get(review='unreviewed',sort='created_asc',limit=2)
    assert unreviewed['total']==5 and unreviewed['has_more']
    assert [x['id'] for x in unreviewed['items']]==[rows[kind][i]['_id'] for i in [0,4]]
    assert [x['id'] for x in get(review='unreviewed',sort='created_asc',offset=2)['items']]==[rows[kind][i]['_id'] for i in [5,6,7]]
    reviewed=get(review='reviewed',sort='created_asc')
    assert [x['id'] for x in reviewed['items']]==[rows[kind][i]['_id'] for i in [1,2,3]]
    assert reviewed['items'][2]['reviewed_at'] # Saving pending_review is still a manual review.
    assert get(review='unreviewed',quality_status='accepted')['total']==0
    assert get(quality_status='rejected')['total']==1
    assert get(status='failed')['items'][0]['id']==rows[kind][4]['_id']
    ranged=get(created_after='2026-11-21T08:00:00+08:00',created_before='2026-11-23T00:00:00Z',sort='created_asc')
    assert [x['id'] for x in ranged['items']]==[rows[kind][i]['_id'] for i in [1,2,3]]
    assert get(name_prefix='夜间批测 · 1')['total']==1
    assert get(name_prefix='夜间.*')['total']==0 # Prefix is literal, not regex.
    assert get(name_prefix='no matches')['total']==0
    for params in [{'status':'invalid'},{'review':'invalid'},{'sort':'invalid'},
                   {'created_after':'2026-11-20T00:00:00'},
                   {'created_after':'2026-11-23T00:00:00Z','created_before':'2026-11-21T00:00:00Z'}]:
        assert c.get(base,params=params).status_code==422
    # Existing case and plan scopes still combine with filters.
    db.ai_jobs.update_one({'_id':rows[kind][0]['_id']},{'$set':{'request.context':{'case_id':'case','style_plan_id':str(uuid4())}}})
    if path!='style-transfer':assert get(case_id='case',review='unreviewed')['total']==1
    # Legacy missing quality field is unreviewed; tied dates paginate deterministically.
    db.ai_jobs.update_many({'type':kind},{'$set':{'created_at':datetime(2026,11,20,tzinfo=timezone.utc)}})
    db.ai_jobs.update_one({'_id':rows[kind][0]['_id']},{'$unset':{'quality_status':''}})
    assert get(quality_status='pending_review')['total']==6
    expected=sorted(r['_id'] for r in rows[kind])
    assert [get(sort='created_asc',offset=i,limit=1)['items'][0]['id'] for i in range(8)]==expected


def test_bulk_delete_is_scoped_terminal_and_auditable(history,monkeypatch):
    c,db,rows=history
    selected=rows[GENERATION]+rows[REMAKE]+rows[PREPARATION]
    db.ai_jobs.update_one({'_id':rows[GENERATION][0]['_id']},{'$set':{'request.name':'保留任务'}})
    body={'name_prefix':'夜间批测','job_ids':[r['_id'] for r in selected]}
    response=c.post('/v1/idv2v/jobs/bulk-delete',json=body);assert response.status_code==200,response.text
    result=response.json();assert result['deleted_count']==5 and result['skipped_count']==19
    assert db.ai_jobs.count_documents({})==32 # Full documents preserved.
    assert c.get('/v1/idv2v/jobs').json()['total']==3
    assert c.get('/v1/remake/jobs').json()['total']==8
    assert c.get('/v1/idv2v/preparations').json()['total']==8
    assert c.get('/v1/idv2v/jobs/'+rows[GENERATION][1]['_id']).status_code==200
    assert db.ai_jobs.count_documents({'deletion_batch_id':result['batch_id'],'deleted_at':{'$ne':None}})==5
    assert c.post('/v1/idv2v/jobs/bulk-delete',json=body).json()['deleted_count']==0
    for invalid in [{'name_prefix':'','job_ids':body['job_ids']},{'name_prefix':'夜间批测','job_ids':[]},
                    {'name_prefix':'夜间批测','job_ids':['bad']}]:
        assert c.post('/v1/idv2v/jobs/bulk-delete',json=invalid).status_code==422
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','true');monkeypatch.setenv('AI_SERVICE_API_KEY','secret')
    assert c.post('/v1/idv2v/jobs/bulk-delete',json=body).status_code in (401,403)
