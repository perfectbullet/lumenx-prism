"""Register the explicit Wan image option without changing Prism's default model."""
import argparse
import os
import sys

from dotenv import dotenv_values
from lumenx_prism.history import MongoHistory
from lumenx_prism.model_configs import ModelConfigInput, ModelConfigs
from lumenx_prism.wan_images import WAN_MODEL, WAN_PROVIDER


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', default='.env')
    parser.add_argument('--base-url', default='https://dashscope.aliyuncs.com/api/v1')
    parser.add_argument('--key-stdin', action='store_true', help='Read the provider key from standard input')
    args = parser.parse_args()
    env = {**dotenv_values(args.env_file), **os.environ}
    key = (sys.stdin.readline() if args.key_stdin else env.get('DASHSCOPE_API_KEY', '')).strip()
    if not key:
        parser.error('DASHSCOPE_API_KEY is missing')
    base_url = args.base_url.rstrip('/')
    history = MongoHistory(env['PRISM_MONGODB_URI'], env.get('PRISM_MONGODB_DATABASE', 'lumenx_prism'))
    try:
        configs = ModelConfigs(history.client['lumenx_prism'])
        row = configs.collection.find_one({
            'record_type': 'model', 'kind': 'image', 'provider': WAN_PROVIDER,
            'model': WAN_MODEL, 'base_url': base_url,
        })
        if row and row.get('api_key') == key and row.get('enabled'):
            configs.validate_image_model(row)
            config_id = row['_id']
        else:
            payload = ModelConfigInput(
                name='万相 2.7 Image Pro', kind='image', provider=WAN_PROVIDER,
                protocol='custom_http', model=WAN_MODEL, base_url=base_url,
                api_key=key, capabilities=['image_generation', 'reference_images'],
                parameters=row.get('parameters', {}) if row else {},
                revision=row['revision'] if row else None,
                notes='DashScope async API for the prompt image tool.',
            )
            config_id = configs.save(payload, row['_id'] if row else None)['id']
        print('Wan image configuration ID:', config_id)
    finally:
        history.close()


if __name__ == '__main__':
    main()
