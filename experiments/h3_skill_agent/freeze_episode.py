"""Validate saved episode Agent outputs and freeze prompt/request files; no HTTP calls."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def normalize(text):
    return re.sub(r'\s+', '', text)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--episode-dir',type=Path,required=True)
    parser.add_argument('--require-complete',action='store_true')
    args=parser.parse_args()
    root=args.episode_dir.resolve();manifest=json.loads((root/'manifest.json').read_text())
    sections=['subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music']
    report=[]
    for clip in manifest['clips']:
        path=root/'results'/(clip['id']+'.json')
        if not path.exists():
            clip['status']='awaiting_prompt';report.append({'id':clip['id'],'pending':True});continue
        case=json.loads((root/'cases'/(clip['id']+'.json')).read_text())
        result=json.loads(path.read_text());out=result['output'];prompt=out['prompt']
        # 尺寸是用户确定的渲染规格：模型漏写时确定性补到summary，
        # 保留原Agent JSON供追溯，不为补尺寸再次调用模型或改动剧情。
        normalizations=[]
        # 审校差异单独记录；不改原始模型响应、工具轨迹或对白。
        edits_path=root/'editorial-corrections.json'
        edits=json.loads(edits_path.read_text()).get(clip['id'],[]) if edits_path.exists() else []
        for edit in edits:
            if edit['old'] not in prompt:raise ValueError('Editorial source fragment changed: '+clip['id'])
            prompt=prompt.replace(edit['old'],edit['new'])
            normalizations.append({'editorial_reason':edit['reason'],'old':edit['old'],'new':edit['new']})
        if not re.search(r'768\s*[x×]\s*1344',prompt,re.I):
            prompt=prompt.replace('summary:\n','summary:\nOutput dimensions: 768×1344 pixels, portrait (approximately 9:16).\n',1)
            normalizations.append('render_dimensions_added_to_summary')
        expected=[d['text'] for d in case['expected_dialogue']]
        # reported_dialogue偶尔带“角色名：”说明；只去掉源对白中明确的角色前缀，
        # 真正送模型的<d>正文仍须逐字匹配，不能借此放宽对白内容校验。
        speakers={re.split(r'[（(]',d['speaker'])[0] for d in case['expected_dialogue']}
        reported=[]
        for line in out['preserved_dialogue']:
            cleaned=line
            for speaker in speakers:
                cleaned=re.sub(r'^'+re.escape(speaker)+r'(?:[（(]S\d+[）)])?[:：]\s*','',cleaned)
            reported.append(cleaned)
        spoken=re.findall(r'<d>\s*(?:\[[^\]]+\]\s*)?(.*?)</d>',prompt,re.S)
        spoken=[re.sub(r'</?(?:scenetrans|cutoff)>','',v).strip() for v in spoken]
        positions=[prompt.find(s+':') for s in sections]
        expected_bindings=[(i,r['asset_key']) for i,r in enumerate(case['reference_assets'],1)]
        actual_bindings=[(b['picture_index'],b['asset_key']) for b in out['reference_bindings']]
        read_files=[c['args'].get('file_path','') for m in result['messages'] for c in m['tool_calls'] if c['name']=='read_file']
        checks={
            'ref2va':out['selected_mode']=='ref2va',
            'six_sections':all(p>=0 for p in positions) and positions==sorted(positions),
            'picture_order':expected_bindings==actual_bindings,
            'no_missing_pictures':{int(n) for n in re.findall(r'<Picture (\d+)>',prompt)}<=set(range(1,len(expected_bindings)+1)),
            'verbatim_dialogue':list(map(normalize,expected))==list(map(normalize,spoken)),
            'reported_dialogue':list(map(normalize,expected))==list(map(normalize,reported)),
            'current_dimensions':bool(re.search(r'768\s*[x×]\s*1344',prompt,re.I)),
            'no_old_resolution':not re.search(r'\b2[Kk]\b|864\s*[x×]\s*1536',prompt),
            'within_contract':1<=len(prompt)<=16000,
            'skill_loaded':any(m['additional_kwargs'].get('lc_source')=='pinned_skill' for m in result['messages']),
            'ref_guide_read':any(p.endswith('/ref-en.txt') for p in read_files),
            'no_clarification_needed':not out['needs_clarification'],
        }
        passed=all(checks.values());clip['status']='prompt_ready' if passed else 'needs_review'
        clip['prompt_sha256']=hashlib.sha256(prompt.encode()).hexdigest()
        (root/'results'/(clip['id']+'.prompt.txt')).write_text(prompt)
        payload={**manifest['defaults'],'prompt_mode':'raw','name':'EP02 '+clip['id']+' '+clip['title'],'prompt':prompt,
                 'duration_seconds':clip['duration_seconds'],'reference_audio_media_ids':[],'video_references':[]}
        clip['request_template']={'payload_without_image_ids':payload,'reference_codes':clip['reference_codes'],
                                  'note':'Bind ordered media UUIDs from these reference codes before POST; not submitted.'}
        report.append({'id':clip['id'],'checks':checks,'passed':passed,'normalizations':normalizations,'actual_dialogue':spoken,
                       'expected_dialogue':expected,'read_files':read_files,'elapsed_seconds':result['elapsed_seconds']})
    manifest['prompt_preparation_status']='complete' if all(r.get('passed') for r in report) else 'in_progress_or_needs_review'
    manifest['video_submission_status']='not_submitted'
    (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    (root/'validation.json').write_text(json.dumps({'scope':'Format/reference/dialogue validation, not visual or video acceptance.','clips':report},ensure_ascii=False,indent=2))
    print(json.dumps({'ready':sum(bool(r.get('passed')) for r in report),'total':len(report),
                      'needs_review':[r['id'] for r in report if not r.get('pending') and not r.get('passed')],
                      'pending':[r['id'] for r in report if r.get('pending')]},ensure_ascii=False))
    if args.require_complete and manifest['prompt_preparation_status']!='complete':raise SystemExit(1)

if __name__=='__main__':main()
