"""Probe required tool choice against one Mongo-configured model; no DB writes."""
import argparse
import json
from pathlib import Path

import httpx
from dotenv import dotenv_values
from openai import OpenAI, APIStatusError
from pymongo import MongoClient

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, default=PROJECT_ROOT / '.env')
    parser.add_argument('--model-config-id')
    args = parser.parse_args()
    env = dotenv_values(args.env_file)
    with MongoClient(env['PRISM_MONGODB_URI'], serverSelectionTimeoutMS=10000) as mongo:
        collection = mongo[env.get('PRISM_MONGODB_DATABASE', 'lumenx_prism')].model_comfigs
        binding = collection.find_one({'_id': 'bindings'}) or {}
        config = collection.find_one({'_id': args.model_config_id or binding.get('storyboard_generation_id'), 'record_type': 'model'})
    if not config or not config.get('enabled') or config.get('kind') != 'text' or config.get('protocol') != 'openai_chat':
        raise ValueError('Select an enabled text/openai_chat model configuration.')
    # This diagnostic compares only the thinking toggle; it does not save it.
    tool = {'type': 'function', 'function': {'name': 'echo', 'description': 'Echo a value',
        'parameters': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value']}}}
    results = []
    with OpenAI(api_key=config['api_key'], base_url=config['base_url'], max_retries=0,
                timeout=60, http_client=httpx.Client(trust_env=False)) as client:
        for mode in ['configured', 'disabled']:
            extra = dict((config.get('parameters') or {}).get('extra_body') or {})
            if mode == 'disabled':
                extra['thinking'] = {'type': 'disabled'}
            row = {'thinking': mode, 'tool_choice': 'required'}
            try:
                reply = client.chat.completions.create(model=config['model'],
                    messages=[{'role': 'user', 'content': 'Call echo with value ok.'}],
                    tools=[tool], tool_choice='required', max_tokens=256, extra_body=extra)
                row.update(status='success', tool_called=any(c.function.name == 'echo'
                    for c in (reply.choices[0].message.tool_calls or [])),
                    usage=reply.usage.model_dump() if reply.usage else None)
            except APIStatusError as exc:
                body = exc.body if isinstance(exc.body, dict) else {}
                error = body.get('error', body)
                message = error.get('message', '') if isinstance(error, dict) else str(error)
                row.update(status='http_error', http_status=exc.status_code, message=message)
            results.append(row)
    report = {'model_id': config['_id'], 'model': config['model'], 'revision': config['revision'],
              'scope': 'One-turn provider capability probe only; not a full Agent regression.', 'results': results}
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    if any(secret and secret in serialized for secret in [config['api_key'], env['PRISM_MONGODB_URI']]):
        raise RuntimeError('Refusing to persist a credential.')
    target = PROJECT_ROOT / 'data/experiments/h3_skill_agent/tool-choice-probe.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(serialized)
    print(serialized)


if __name__ == '__main__':
    main()
