#!/usr/bin/env python3
"""Register FaceFusion models through Prism's API; connection addresses are explicit inputs."""
import argparse
import json
import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prism-url', required=True)
    parser.add_argument('--facefusion-url', required=True)
    parser.add_argument('--prism-token', default='')
    args = parser.parse_args()
    # FaceFusion intentionally receives no auth; a Prism token applies only to Prism requests.
    with httpx.Client(timeout=30, follow_redirects=False) as external:
        response = external.get(args.facefusion_url.rstrip('/') + '/health')
        response.raise_for_status()
        if response.json().get('status') != 'ready':
            raise SystemExit('FaceFusion is not ready')
    headers = {'Authorization': 'Bearer ' + args.prism_token} if args.prism_token else {}
    with httpx.Client(base_url=args.prism_url.rstrip('/') + '/', headers=headers, timeout=30) as client:
        configs = []
        for offset in range(0, 10001, 100):
            response = client.get('v1/model-configs', params={'offset': offset, 'limit': 100})
            response.raise_for_status()
            page = response.json(); configs.extend(page['items'])
            if not page['has_more']:
                break
        ids = {}
        for model in ('hyperswap_1a_256', 'inswapper_128_fp16'):
            old = next((c for c in configs if c['provider'] == 'facefusion' and c['model'] == model
                        and c.get('base_url', '').rstrip('/') == args.facefusion_url.rstrip('/')), None)
            if old:
                ids[model] = old['id']
                continue
            response = client.post('v1/model-configs', json={
                'name': 'FaceFusion · ' + model, 'kind': 'video', 'provider': 'facefusion',
                'protocol': 'custom_http', 'model': model, 'base_url': args.facefusion_url,
                'parameters': {'http_timeout_seconds': 60, 'timeout_seconds': 7200, 'poll_seconds': 3},
                'notes': '单人物校准测试候选；无鉴权，不自动替换原片。',
            })
            response.raise_for_status()
            ids[model] = response.json()['id']
        print(json.dumps(ids, ensure_ascii=False))


if __name__ == '__main__':
    main()
