"""Public OpenAPI contracts and backwards-compatible response serialization."""
import json
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from lumenx_prism.api import app, get_media
from lumenx_prism.api_contracts import (BusinessErrorResponse, InputErrorResponse,
    CompositionJobResponse, StyleJobResponse)
from lumenx_prism.video_composition_api import get_compositions

# Independently list the backend's main flow; don't derive coverage only from the mapping being tested.
MAIN = [
 ('post','/v1/video-frames/media'), ('post','/v1/video-tools/jobs'),
 ('get','/v1/video-tools/jobs/{job_id}'), ('post','/v1/video-frames/extract'),
 ('post','/v1/images/generate/jobs'), ('get','/v1/jobs/{job_id}'),
 ('post','/v1/style-transfer/jobs'), ('get','/v1/style-transfer/jobs/{job_id}'),
 ('post','/v1/video-compositions/jobs'), ('get','/v1/video-compositions/jobs/{job_id}'),
]

def schema():return app.openapi()

@pytest.mark.parametrize('method,path',MAIN)
def test_flow_responses_are_typed_and_errors_explicit(method,path):
    op=schema()['paths'][path][method]
    success=next(v for k,v in op['responses'].items() if k.startswith('2'))
    assert '$ref' in success['content']['application/json']['schema']
    assert op['tags'] and op['summary']
    for status in ['401','404','422','503']:
        assert '$ref' in op['responses'][status]['content']['application/json']['schema']
    assert op['security']==[{'HTTPBearer':[]}]


def test_async_queries_and_binary_download_are_machine_readable():
    x=schema()
    for method,path in MAIN:
        op=x['paths'][path][method]
        if '202' in op['responses']:
            assert op['responses']['202']['headers']['Location']['schema']['type']=='string'
    download=x['paths']['/v1/media/{media_id}/download']['get']['responses']['200']
    for mime in ['video/mp4','image/png','application/zip','application/json']:
        assert download['content'][mime]['schema']=={'type':'string','format':'binary'}
    upload=x['paths']['/v1/video-frames/media']['post']['requestBody']['content']
    assert 'multipart/form-data' in upload


def test_all_openapi_references_resolve_and_operation_ids_remain_unique():
    x=schema();ids=[]
    def visit(value):
        if isinstance(value,dict):
            if '$ref' in value:
                assert value['$ref'].startswith('#/')
                node=x
                for part in value['$ref'][2:].split('/'):node=node[part.replace('~1','/').replace('~0','~')]
            for v in value.values():visit(v)
        elif isinstance(value,list):
            for v in value:visit(v)
    visit(x)
    for path,ops in x['paths'].items():
        for method,op in ops.items():
            if method in ('get','post','put','delete','patch'):ids.append(op['operationId'])
    assert len(ids)==len(set(ids))
    assert x['paths']['/v1/style-transfer/jobs']['post']['operationId']=='submit_v1_style_transfer_jobs_post'
    assert x['paths']['/v1/video-compositions/jobs']['post']['operationId']=='submit_v1_video_compositions_jobs_post'


def test_response_models_preserve_extensions_and_missing_fields():
    row={'id':str(uuid4()),'status':'succeeded','extra_metadata':{'future':'kept'},
         'created_at':datetime(2026,11,24,tzinfo=timezone.utc),
         'result':{'artifacts':[{'id':str(uuid4()),'role':'composed_video','future_codec':'kept'}]}}
    parsed=CompositionJobResponse.model_validate(row).model_dump(mode='json',exclude_unset=True)
    assert parsed['extra_metadata']==row['extra_metadata']
    assert parsed['result']['artifacts'][0]['future_codec']=='kept'
    assert 'phase' not in parsed and 'request' not in parsed and 'kind' not in parsed['result']['artifacts'][0]
    assert datetime.fromisoformat(parsed['created_at'])==row['created_at']

@pytest.mark.parametrize('row',[
 {'detail':{'code':'style_video_spec_invalid'}},
 {'detail':{'code':'idempotency_conflict','context':{'expected_revision':3}}},
 {'detail':[{'type':'missing','loc':['body','clips'],'msg':'Field required','input':{}}]},
])
def test_error_schemas_accept_actual_envelopes(row):
    parsed=InputErrorResponse.model_validate(row).model_dump(exclude_unset=True)
    assert parsed==row


def test_query_http_response_retains_existing_payload(monkeypatch):
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false')
    job_id=str(uuid4());row={'id':job_id,'status':'queued','phase':'queued','extension':{'keep':True}}
    class Fake:
        def get(self,id):assert str(id)==job_id;return row
    app.dependency_overrides[get_compositions]=lambda:Fake()
    try:
        with TestClient(app) as client:
            r=client.get('/v1/video-compositions/jobs/'+job_id)
            assert r.status_code==200 and r.json()==row
    finally:app.dependency_overrides.pop(get_compositions,None)


def test_download_http_remains_binary_with_declared_contract(tmp_path,monkeypatch):
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED','false');path=tmp_path/'video.mp4';path.write_bytes(b'unchanged-mp4-bytes')
    class Fake:
        def get(self,id):return {'mime_type':'video/mp4'},path
    app.dependency_overrides[get_media]=lambda:Fake()
    try:
        with TestClient(app) as client:
            r=client.get('/v1/media/'+str(uuid4())+'/download')
            assert r.status_code==200 and r.content==path.read_bytes()
            assert r.headers['content-type']=='video/mp4' and r.headers['x-content-type-options']=='nosniff'
    finally:app.dependency_overrides.pop(get_media,None)
