import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('analysis', Path(__file__).resolve().parents[1] / 'scripts' / 'analyze_style_evaluation.py')
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)


def row(model, job_id, key='same', review='accepted', control='control_review_missing'):
    return {'pair_key': key, 'case_title': 'case', 'style_name': 'style', 'control_mode': 'sam3_person',
            'input_eligibility': control, 'comment_tags': [],
            'job': {'_id': job_id, 'quality_status': review, 'model_config': {'revision': 2}},
            'metrics': {'output_width': 832, 'output_height': 480, 'output_fps': '24/1', 'output_frames': 78}}


def test_pairing_retains_rejected_repeat_and_excludes_different_reference():
    pairs = analysis.pair_rows({'idv2v': [row('idv2v', 'a'), row('idv2v', 'b', review='rejected'),
                                         row('idv2v', 'c', key='other-reference')],
                                'remake': [row('remake', 'r')]})
    assert len(pairs) == 2
    assert {p['idv2v_review'] for p in pairs} == {'accepted', 'rejected'}
    assert all(p['same_output_spec'] for p in pairs)
    assert not any(p['control_verified_and_same_spec'] for p in pairs)


def test_missing_spec_is_not_equal_and_fps_difference_is_retained():
    a = row('idv2v', 'a'); b = row('remake', 'b')
    b['metrics']['output_fps'] = '25/1'
    assert not analysis.comparable(a, b)
    a['metrics'].clear(); b['metrics'].clear()
    assert not analysis.comparable(a, b)


def test_selection_excludes_old_control_without_selecting_by_review():
    old = row('idv2v', 'old'); old['control_mode'] = 'sam2_box'
    new = row('idv2v', 'new', review='rejected')
    result = analysis.selection_scope({'idv2v': [old, new], 'remake': [row('remake', 'r')]})
    assert [r['job']['_id'] for r in result['idv2v']] == ['new']
    assert len(result['remake']) == 1
