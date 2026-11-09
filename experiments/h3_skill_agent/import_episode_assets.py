"""Import an external script and prepared reference catalog through Prism HTTP.

Does not run an LLM, regenerate images or modify existing video jobs. All import
receipts remain under ignored data/. Replaying uses saved work IDs and stable
asset idempotency keys; matching names never silently merge identities.
"""
import argparse
import hashlib
import json
from pathlib import Path
import httpx
from dotenv import dotenv_values

PROJECT=Path(__file__).resolve().parents[2]
DATA=PROJECT/'data/experiments/h3_skill_agent'

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.pending');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');temp.replace(path)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submit',action='store_true')
    parser.add_argument('--base-url',default='http://192.168.8.231:17178')
    args=parser.parse_args();base=args.base_url.rstrip('/')
    source=DATA/'materials/精神小妹也要修机甲_剧本.md'
    catalog=json.loads((DATA/'production/EP02-v1/asset-catalog.json').read_text())
    text=source.read_text();digest=hashlib.sha256(text.strip().encode()).hexdigest()
    for ref in catalog['reference_images']:
        if hashlib.sha256((DATA/'materials'/ref['relative_path']).read_bytes()).hexdigest()!=ref['sha256']:
            raise ValueError('Reference changed: '+ref['reference_code'])
    print(json.dumps({'work_title':'精神小妹也要修机甲','images':len(catalog['reference_images']),
        'text_props':len(catalog['text_defined_assets']),'submit':args.submit},ensure_ascii=False))
    if not args.submit:return
    receipt_path=DATA/'production/EP02-v1/asset-library-import.json'
    receipt=json.loads(receipt_path.read_text()) if receipt_path.exists() else {'base_url':base,'source_sha256':digest,'assets':{},'variants':{},'media':{}}
    if receipt['base_url']!=base or receipt['source_sha256']!=digest:raise ValueError('Import receipt scope changed')
    env=dotenv_values(PROJECT/'.env');headers={'Authorization':'Bearer '+env['AI_SERVICE_API_KEY']} if env.get('AI_SERVICE_API_KEY') else {}
    uploads_path=DATA/'production/EP02-v1/submissions/uploads.json'
    uploads=json.loads(uploads_path.read_text()) if uploads_path.exists() else {}
    with httpx.Client(base_url=base,headers=headers,timeout=120,trust_env=False) as client:
        def call(method,path,**kwargs):
            response=client.request(method,path,**kwargs);response.raise_for_status();return response.json()
        if not receipt.get('work_id'):
            # Recover a successful create if the preceding run lost its response.
            offset=0;found=[]
            while True:
                page=call('GET',f'/v1/works?limit=100&offset={offset}')
                found.extend(w for w in page['items'] if w['source_sha256']==digest and w['title']=='精神小妹也要修机甲')
                if not page['has_more']:break
                offset+=100
            if len(found)>1:raise ValueError('Multiple matching works; select a receipt work_id explicitly')
            work=found[0] if found else call('POST','/v1/works',json={'title':'精神小妹也要修机甲','kind':'script','text':text,'filename':source.name})
            receipt['work_id']=work['id'];save(receipt_path,receipt)
        work=call('GET','/v1/works/'+receipt['work_id'])
        if work['source_sha256']!=digest:raise ValueError('Saved work source differs')
        root='/v1/works/'+work['id']
        def variant(key,name,kind,description,version):
            asset_id=receipt['assets'].get(key)
            payload={'kind':kind,'name':name,'description':description,'variant_name':version,
                     'source_label':'外部剧本与已选参考素材导入','tags':['EP02']}
            if asset_id:payload['asset_id']=asset_id
            # Save the exact initial request before POST; replay must not add asset_id
            # after a prior successful creation and trigger an idempotency conflict.
            request_key=key+'/'+version
            pending=receipt.setdefault('requests',{}).get(request_key)
            if pending:payload=pending
            else:receipt['requests'][request_key]=payload;save(receipt_path,receipt)
            row=call('POST',root+'/assets',json=payload,headers={'Idempotency-Key':'ep02-asset-library-v1-'+hashlib.sha256(request_key.encode()).hexdigest()})
            receipt['assets'][key]=row['asset_id'];receipt['variants'][request_key]=row['id'];save(receipt_path,receipt)
            return row
        for ref in catalog['reference_images']:
            key=ref['logical_asset_key'];kind=key.split('/')[0]
            row=variant(key,ref['name'],kind,ref['role'],ref['view_or_variant'])
            saved=receipt['media'].get(ref['reference_code']) or uploads.get(ref['reference_code'],{}).get('id') or ref.get('media_id')
            if saved:
                response=client.get('/v1/media/'+saved+'/download')
                if response.status_code==404:saved=None
                else:
                    response.raise_for_status()
                    if hashlib.sha256(response.content).hexdigest()!=ref['sha256']:raise ValueError('Media hash mismatch')
            if not saved:
                path=DATA/'materials'/ref['relative_path']
                with path.open('rb') as stream:m=call('POST','/v1/media',files={'file':(path.name,stream,'image/png')})
                if m['sha256']!=ref['sha256']:raise ValueError('Upload hash mismatch')
                saved=m['id']
            receipt['media'][ref['reference_code']]=saved;save(receipt_path,receipt)
            row=call('GET',root+'/assets/'+row['id']+'/library')['variant']
            role='identity' if kind=='character' else 'scene_view' if kind=='scene' else 'prop_detail'
            call('POST',root+'/assets/'+row['id']+'/references',json={'revision':row['revision'],'media_id':saved,'role':role,
                'label':ref['view_or_variant'],'source_label':'EP02 已选参考图 '+ref['reference_code'],'select':not bool(row.get('selected'))})
        for prop in catalog['text_defined_assets']:
            variant(prop['logical_asset_key'],prop['name'],'prop',prop['role'],'文字设定')
        receipt['status']='imported';receipt['page_url']=base+'/tools/assets?work='+work['id'];save(receipt_path,receipt)
        print(json.dumps({'work_id':work['id'],'assets':len(receipt['assets']),'variants':len(receipt['variants']),
            'images':len(receipt['media']),'page_url':receipt['page_url']},ensure_ascii=False))

if __name__=='__main__':main()
