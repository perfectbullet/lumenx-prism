"""将已保存的 H3 Agent 结果转成 Prism HTTP 请求。

数据流：results/<样本>.json 的 output.prompt → 按 cases 中顺序上传参考图
→ 拼接 reference_media_ids → POST 新版 Ref2VA jobs → GET 回读核对 → 保存回执。

这里不再次调用语言模型，也不直连 ComfyUI 或写 MongoDB。
默认只准备 plan.json；显式 --submit 才上传图片和提交视频任务。
本脚本仅复现首轮4个固定样本，不是整集批量生成器。
首次请求的默认尺寸864×1536用于保留首轮实验；后来3条排队任务改为768×1344，
对应第2版请求见 resize_queued.py 与 submissions/.../updates/768x1344/，
不要把首次提交回执当成当前任务版本，也不要用本脚本覆盖已修改的任务。
"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parents[2]
DATA = PROJECT / 'data/experiments/h3_skill_agent'
# A/B/E/F/G 是这轮样本的本地素材代号，不是服务端 media ID。
# 中文原稿、图片和运行输出均在已被 Git 忽略的 data 中。
ASSETS = {
    'A': 'assets/char_wangtianwei-v2.png',
    'B': 'assets/generated/ep02/suli_s20261106.png',
    'E': 'assets/generated/ep02/hall_front_s20261107.png',
    'F': 'assets/generated/ep02/hall_reverse_s20261106.png',
    'G': 'assets/generated/ep02/teachbot_s20261105.png',
}
CASES = ['S14a', 'S01', 'S13b_conflict', 'S13b_strict']

def sha(data):
    """摘要用于确认图片没换版本、请求没变化；不是图像质量评分。"""
    return hashlib.sha256(data).hexdigest()

def save(path, value):
    """先写临时文件再替换，减少进程中断留下半个 JSON 的情况。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix('.pending')
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    pending.replace(path)

def prepare(name):
    """读取一个已运行的 Agent 样本并做提交前校验；不产生网络请求。"""
    if name not in CASES:
        raise ValueError('Only the four saved Ref2VA cases are supported by this batch.')
    # cases 提供镜头时长、画幅和素材顺序；results 提供 Agent 的模式、提示词和引用映射。
    case = json.loads((DATA / 'cases' / (name + '.json')).read_text())
    output = json.loads((DATA / 'results' / (name + '.json')).read_text())['output']
    if output['selected_mode'] != 'ref2va':
        raise ValueError('This endpoint accepts Ref2VA only.')
    # 只发送用于生成的 prompt；issues、reason_zh 等分析结果留在本地，不混进提示词。
    prompt = output['prompt']
    if not 1 <= len(prompt) <= 16000 or not 4 <= case['duration_seconds'] <= 15:
        raise ValueError('Prompt length or duration is outside the HTTP contract.')
    references = case['reference_assets']
    # <Picture 1> 必须对应数组第1张。这里校验的是 Picture 映射，
    # 不是要求 Subject 数等于图片数；同一图片可提供多个 Subject。
    expected = [(i, r['asset_key']) for i, r in enumerate(references, 1)]
    actual = [(b['picture_index'], b['asset_key']) for b in output['reference_bindings']]
    if actual != expected:
        raise ValueError('Agent reference order differs from the prepared input.')
    if not {int(n) for n in re.findall(r'<Picture (\d+)>', prompt)} <= set(range(1, len(references)+1)):
        raise ValueError('Prompt refers to an unavailable image.')
    # 确保 Agent 测试时使用的图片，与这次上传的是同一内容版本。
    for ref in references:
        path = DATA / 'materials' / ASSETS[ref['asset_key']]
        if sha(path.read_bytes()) != ref['sha256']:
            raise ValueError(f"Reference hash mismatch: {ref['asset_key']}")
    # 先建立通用参数及历史 Director 参数；main 会转换成所选接口的契约。
    payload = dict(prompt_mode='raw', name=f'H3 Agent EP02 {name} 测试', prompt=prompt,
                   duration_seconds=case['duration_seconds'], aspect_ratio=case['aspect_ratio'],
                   seed=20261105, steps=20, output_megapixels=1.8,
                   ref_image_size='匹配输出（推荐）')
    return references, payload

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases', nargs='*', default=CASES)
    parser.add_argument('--base-url', default='http://192.168.8.231:17178')
    parser.add_argument('--submit', action='store_true', help='Actually upload images and enqueue jobs; default only prepares a plan')
    parser.add_argument('--api-style', choices=['standalone','legacy'], default='standalone')
    parser.add_argument('--width',type=int,default=864)
    parser.add_argument('--height',type=int,default=1536)
    args = parser.parse_args()
    base = args.base_url.rstrip('/')
    plans = {name: prepare(name) for name in args.cases}
    # 当前默认 standalone：对应 /tools/h3-ref2va 页面。
    # legacy 只为保留旧实验复现，不是当前采用的接口。
    endpoint = '/v1/videos/h3/ref2va/jobs' if args.api_style=='standalone' else '/v1/videos/h3-ref2va-v1/jobs'
    if args.api_style=='standalone':
        if args.width%32 or args.height%32 or min(args.width,args.height)<256 or max(args.width,args.height)>2048 or args.width*args.height>2_000_000:
            raise ValueError('Invalid standalone width/height.')
        # 新版使用明确宽高；aspect_ratio、output_megapixels 属于旧接口，不能混传。
        # 本轮没有音频/视频参考，因此传空列表；generate_audio=True 让结果生成音轨。
        for refs,p in plans.values():
            p.pop('aspect_ratio');p.pop('output_megapixels')
            p.update(engine='standalone',mode='ref2va',width=args.width,height=args.height,generate_audio=True,ref_image_size='match',reference_audio_media_ids=[],video_references=[])
            p['name']='H3 Agent Standalone '+p['name'].removeprefix('H3 Agent ')
    directory = DATA / ('submissions/ep02-agent-standalone-v1' if args.api_style=='standalone' else 'submissions/ep02-agent-v1')
    plan = [{'case': n, 'references': [r['asset_key'] for r in refs], 'payload': p,
             'prompt_sha256': sha(p['prompt'].encode())} for n, (refs, p) in plans.items()]
    save(directory/'plan.json', {'base_url': base, 'endpoint': endpoint, 'items': plan})
    # 不加 --submit 时到这里结束；plan 内可检查提示词、素材顺序和生成参数。
    if not args.submit:
        print(json.dumps({'prepared_cases': list(plans), 'plan': str(directory/'plan.json')}, ensure_ascii=False))
        return
    # .env 这里只读取 Prism 服务访问令牌；生成模型由 Prism 服务端从 MongoDB 解析。
    env = dotenv_values(PROJECT / '.env')
    headers = {'Authorization': 'Bearer '+env['AI_SERVICE_API_KEY']} if env.get('AI_SERVICE_API_KEY') else {}
    cache_path = directory / 'uploads.json'
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    old_cache=DATA/'submissions/ep02-agent-v1/uploads.json'
    if not cache and args.api_style=='standalone' and old_cache.exists():
        cache=json.loads(old_cache.read_text())
        save(cache_path,cache)
    # HTTP calls only: never update jobs/configs directly in MongoDB.
    with httpx.Client(base_url=base, headers=headers, timeout=60, trust_env=False) as client:
        for name, (refs, payload) in plans.items():
            ids = []
            # 依次上传，不能排序。相同哈希可复用已上传的 media ID，
            # 但不同 Prism 服务之间不能复用 ID。缓存不保存任何 API key。
            for ref in refs:
                digest = ref['sha256']
                if digest not in cache:
                    path = DATA/'materials'/ASSETS[ref['asset_key']]
                    # 和页面选择文件一样，使用 multipart/form-data 的 file 字段。
                    with path.open('rb') as stream:
                        reply = client.post('/v1/media', files={'file': (path.name, stream, 'image/png')})
                    reply.raise_for_status()
                    media = reply.json()
                    if media['sha256'] != digest:
                        raise ValueError('Uploaded image hash differs from the saved input.')
                    cache[digest] = {'id': media['id'], 'base_url': base, 'sha256': digest}
                    save(cache_path, cache)
                cached = cache[digest]
                if cached['base_url'] != base:
                    raise ValueError('Upload cache belongs to another Prism service.')
                ids.append(cached['id'])
            # API 接收服务端图片 UUID，不接收本机文件路径或 A/B 等素材代号。
            request = payload | {'reference_media_ids': ids}
            # 相同请求复用 Idempotency-Key，可在提交超时后安全重放。
            # 输入发生变化时本脚本拒绝覆盖旧批次；更新原任务应走 /update 接口。
            fingerprint = sha(json.dumps(request, sort_keys=True, ensure_ascii=False).encode())
            key = ('h3-agent-standalone-v1-' if args.api_style=='standalone' else 'h3-agent-ep02-v1-')+fingerprint
            receipt_path = directory/(name+'.json')
            receipt = {'case': name, 'base_url': base, 'endpoint': endpoint,
                       'idempotency_key': key, 'payload': request, 'reference_sha256': [r['sha256'] for r in refs],
                       'submitted_at': datetime.now(timezone.utc).isoformat()}
            # Persist replay information before POST. Identical reruns reuse the key.
            if receipt_path.exists():
                previous = json.loads(receipt_path.read_text())
                if previous['idempotency_key'] != key:
                    raise ValueError('Saved input changed; use a new batch directory to retain the old receipt.')
                receipt.update({k: previous[k] for k in ['job_id','status','submitted_at'] if k in previous})
            save(receipt_path, receipt)
            # 真正的视频任务提交发生在这里：JSON 请求体 + 幂等请求头。
            reply = client.post(receipt['endpoint'], json=request, headers={'Idempotency-Key': key})
            reply.raise_for_status()
            job = reply.json()
            # 回读确认提示词和图片顺序没有被适配过程改错。
            # 这只确认任务已保存，不表示视频生成完成或效果验收通过。
            check = client.get('/v1/jobs/'+job['id'])
            check.raise_for_status()
            stored = check.json()
            # 若这个任务后来通过 /update 变成第2版，当前输入会与首轮请求不同；
            # 此处会明确报差异，不能将其当作首次提交丢失，再另建重复任务。
            if stored['request']['prompt'] != request['prompt'] or stored['request']['reference_media_ids'] != ids:
                raise ValueError('Server input differs from the submitted prompt/reference order.')
            receipt.update(job_id=job['id'], status=stored['status'], http_status=reply.status_code,
                           display_title=stored.get('display_title'), queue_reason=stored.get('queue_reason'))
            save(receipt_path, receipt)
            print(json.dumps({'case':name,'job_id':job['id'],'status':stored['status']},ensure_ascii=False),flush=True)

if __name__ == '__main__':
    main()
