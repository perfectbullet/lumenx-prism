"""Mechanical checks; deliberately not a semantic/image quality acceptance test."""
import json
import re
from pathlib import Path

import argparse
parser=argparse.ArgumentParser()
parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parents[2]/'data/experiments/h3_skill_agent')
ROOT=parser.parse_args().data_dir.resolve()
expected={'S14a':'ref2va','S01':'ref2va','S13b_conflict':'ref2va','S13b_strict':'ref2va','probe_T2VA':'t2va','probe_FL2VA':'fl2va'}
results=[]
for name, mode in expected.items():
    path=ROOT/'results'/f'{name}.json'
    if not path.exists():
        results.append({'case':name,'missing':True});continue
    result=json.loads(path.read_text());case=json.loads((ROOT/'cases'/f'{name}.json').read_text())
    out=result['output'];prompt=out['prompt'];msgs=result['messages']
    reads=[c['args'].get('file_path','') for m in msgs for c in m['tool_calls'] if c['name']=='read_file']
    sections=['subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music'] if mode=='ref2va' else ['integrated_multimodal_description','overall_soundscape','non_diegetic_music']
    positions=[prompt.find(s+':') for s in sections]
    pictures={int(n) for n in re.findall(r'<Picture (\d+)>',prompt)}
    dialogue={'S01':'这颗螺栓，本来装不进去。','S13b_conflict':'拿得稳的人，修不好这台机器。','S13b_strict':'拿得稳的人，修不好这台机器。'}.get(name)
    checks={
        'expected_mode':out['selected_mode']==mode,
        'skill_pinned':any(m['additional_kwargs'].get('lc_source')=='pinned_skill' for m in msgs),
        'selected_guide_read':any(p.endswith('/ref-en.txt' if mode=='ref2va' else '/base-en.txt') for p in reads),
        'sections_in_order':all(n>=0 for n in positions) and positions==sorted(positions),
        'no_unavailable_picture_labels':pictures <= set(range(1,len(case['reference_assets'])+1)),
        'dialogue_preserved':not dialogue or (dialogue in prompt and dialogue in out['preserved_dialogue']),
    }
    results.append({'case':name,'checks':checks,'all_mechanical_checks_passed':all(checks.values()),'read_files':reads,'elapsed_seconds':result['elapsed_seconds'],
        'model_calls':sum(m['type']=='ai' for m in msgs),'token_usage':{k:sum((m.get('usage_metadata') or {}).get(k,0) for m in msgs) for k in ['input_tokens','output_tokens','total_tokens']}})
report={'scope':'Mechanical format and evidence checks only. Semantic fidelity requires manual review; no media generated and no vision tested.','cases':results}
(ROOT/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(report,ensure_ascii=False,indent=2))
