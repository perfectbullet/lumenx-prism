import importlib.util
import json
from pathlib import Path
from datetime import datetime,timezone
import mongomock

spec=importlib.util.spec_from_file_location('evaluation_export',Path(__file__).resolve().parents[1] / 'scripts' / 'export_style_evaluation.py')
exporter=importlib.util.module_from_spec(spec);spec.loader.exec_module(exporter)


def test_export_keeps_failed_inputs_and_reviews_separate_and_redacts_credentials(tmp_path):
    db=mongomock.MongoClient(tz_aware=True).db
    db.ai_jobs.insert_one({'_id':'prep','type':'idv2v_control_preparation','status':'succeeded',
                           'control_quality_status':'rejected','request':{'control_mode':'sam2_box'},'api_key':'never-export'})
    db.video_test_cases.insert_one({'_id':'case','title':'shared video'})
    db.video_test_style_plans.insert_one({'_id':'plan','case_id':'case','style_sample_id':'style','style_snapshot':{'name':'ink'}})
    for model,kind in exporter.KINDS.items():
        db.ai_jobs.insert_one({'_id':model,'type':kind,'status':'succeeded','quality_status':'accepted','review_notes':'',
            'created_at':datetime(2026,1,1,tzinfo=timezone.utc),
            'request':{'preparation_id':'prep' if model=='idv2v' else None,'source_video_media_id':'source',
                       'stylized_first_frame_media_id':'frame','context':{'style_plan_id':'plan'}},
            'reference_snapshot':[{'id':'source','sha256':'a','kind':'video'},{'id':'frame','sha256':'b','kind':'image'}],
            'result':{'artifacts':[]}})
    out=tmp_path/'export';exporter.export(db,out,tmp_path/'media')
    summary=json.loads((out/'summary.json').read_text())
    assert summary['idv2v']['input_eligibility']=={'control_rejected':1}
    assert summary['idv2v']['reviews']=={'accepted':1} # Keep the user's original decision.
    assert 'never-export' not in (out/'idv2v/preparations.jsonl').read_text()
    a=json.loads((out/'idv2v/records.jsonl').read_text());b=json.loads((out/'remake/records.jsonl').read_text())
    assert a['pair_key']==b['pair_key'] and a['metrics']['comfy_seconds'] is None
    assert (out/'idv2v/tasks.csv').read_bytes().startswith(b'\xef\xbb\xbf')
    assert len(json.loads((out/'checksums.json').read_text()))>=8


def test_comments_are_not_invented_dimension_scores():
    assert exporter.issue_tags('')==[]
    assert exporter.issue_tags('嘴型不对')==['mouth']
    assert exporter.metric({})['gpu_observed_gib'] is None


def test_telestyle_only_export_does_not_require_person_control(tmp_path):
    db=mongomock.MongoClient(tz_aware=True).db
    db.ai_jobs.insert_one({'_id':'tele','type':'video_style_transfer','status':'failed',
        'created_at':datetime(2026,1,1,tzinfo=timezone.utc), 'request':{},
        'effective_parameters':{'steps':12,'scheduler':'DPM++'}, 'error_code':'execution_outcome_unknown'})
    out=tmp_path/'export'
    exporter.export(db,out,tmp_path/'media',{'telestyle':'video_style_transfer'})
    row=json.loads((out/'telestyle/records.jsonl').read_text())
    assert row['input_eligibility']=='no_extra_control_required'
    assert row['job']['status']=='failed'
    assert not (out/'idv2v').exists()
    assert 'video-style-transfer?job=tele' in (out/'telestyle/tasks.csv').read_text()
