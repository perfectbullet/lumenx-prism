"""DashScope Wan 2.7 image generation via its durable asynchronous HTTP API."""
import base64
import io
import math
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from .media import MAX_BYTES
from .model_configs import ConfigError

WAN_MODEL = 'wan2.7-image-pro'
WAN_PROVIDER = 'dashscope'
WAN_SEED_MAX = 2**31 - 1
WAN_WORKFLOW = {'id': 'dashscope-wan27-image-v1'}
WAN_INPUT_MAX_BYTES = 20_000_000


class WanParameters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    timeout_seconds: int = Field(default=600, ge=30, le=7200)
    poll_seconds: float = Field(default=3, ge=0.05, le=30)


def valid_base_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ''
    return (parts.scheme == 'https' and parts.port in (None, 443)
            and not (parts.username or parts.password or parts.query or parts.fragment)
            and parts.path.rstrip('/') == '/api/v1'
            and (host in ('dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com')
                 or host.endswith(('.cn-beijing.maas.aliyuncs.com', '.ap-southeast-1.maas.aliyuncs.com'))))


def wan_size(width, height, editing, auto=False):
    pixels = width * height
    upper = (2048 if editing else 4096) ** 2
    if max(width, height) > 8 * min(width, height):
        raise ConfigError('wan_size_ratio_invalid', 422)
    if 768**2 <= pixels <= upper:
        return f'{width}*{height}'
    if not auto:
        raise ConfigError('wan_size_pixels_invalid', 422)
    # Round inward at each limit to keep the request within the pixel budget.
    bound = 768**2 if pixels < 768**2 else upper
    scale = math.sqrt(bound / pixels)
    rounding = math.ceil if pixels < bound else math.floor
    w, h = (rounding(side * scale) for side in (width, height))
    if max(w, h) > 8 * min(w, h):
        if w > h:
            h = math.ceil(w / 8)
        else:
            w = math.ceil(h / 8)
    if w * h > upper:
        if w > h:
            w = upper // h
        else:
            h = upper // w
    return f'{w}*{h}'


def validate_request(request, references):
    if request.prompt_mode != 'raw':
        raise ConfigError('wan_requires_raw_prompt', 422)
    if len(request.prompt) > 5000:
        raise ConfigError('wan_prompt_too_long', 422)
    if request.negative_prompt:
        raise ConfigError('wan_negative_prompt_unsupported', 422)
    if request.seed > WAN_SEED_MAX:
        raise ConfigError('wan_seed_invalid', 422)
    for ref in references:
        width, height = ref['width'], ref['height']
        if (not all(240 <= side <= 8000 for side in (width, height))
                or max(width, height) > 8 * min(width, height)
                or ref['size_bytes'] > WAN_INPUT_MAX_BYTES):
            raise ConfigError('wan_reference_invalid', 422)
    if request.match_reference_size:
        return wan_size(references[0]['width'], references[0]['height'], editing=True, auto=True)
    return wan_size(request.width, request.height, editing=bool(references))


def _reference_data(media, reference):
    content = media.read_verified(reference['id'], reference['sha256'])
    mime = reference['mime_type']
    if mime == 'image/png':
        with Image.open(io.BytesIO(content)) as source:
            if 'A' in source.getbands() or 'transparency' in source.info:
                rgba = source.convert('RGBA')
                background = Image.new('RGB', source.size, 'white')
                background.paste(rgba, mask=rgba.getchannel('A'))
                output = io.BytesIO()
                background.save(output, format='JPEG', quality=95)
                content, mime = output.getvalue(), 'image/jpeg'
    return 'data:' + mime + ';base64,' + base64.b64encode(content).decode('ascii')


def _provider_error(response, body):
    code = body.get('code')
    if response.status_code in (401, 403) or code == 'InvalidApiKey':
        return 'wan_auth_failed'
    if response.status_code == 429:
        return 'wan_rate_limited'
    if isinstance(code, str) and 'InappropriateContent' in code:
        return 'wan_content_rejected'
    if response.status_code == 400 or code == 'InvalidParameter':
        return 'wan_request_rejected'
    return 'wan_provider_error'


class WanImages:
    def __init__(self, config):
        self.client = httpx.Client(base_url=config['base_url'].rstrip('/') + '/', timeout=45)
        self.auth = {'Authorization': 'Bearer ' + config['api_key']}
        self.params = WanParameters.model_validate(config['parameters'])

    def close(self):
        self.client.close()

    def prepare(self, job, media, index):
        request = job['request']
        content = [{'image': _reference_data(media, ref)} for ref in job['reference_snapshot']]
        content.append({'text': job['effective_prompt']})
        return {
            'model': WAN_MODEL,
            'input': {'messages': [{'role': 'user', 'content': content}]},
            'parameters': {
                'size': job['workflow_snapshot']['provider_size'],
                'n': 1,
                'seed': (request['seed'] + index) % (WAN_SEED_MAX + 1),
                'watermark': False,
            },
        }

    def submit(self, payload):
        try:
            response = self.client.post('services/aigc/image-generation/generation',
                                        headers={**self.auth, 'X-DashScope-Async': 'enable'}, json=payload)
            body = response.json()
            if not isinstance(body, dict) or response.status_code >= 500:
                raise ValueError()
            if response.is_error or body.get('code'):
                raise ConfigError(_provider_error(response, body), 502)
            return str(UUID(body['output']['task_id']))
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            raise ConfigError('execution_outcome_unknown', 502) from None

    def result_url(self, task_id):
        try:
            response = self.client.get('tasks/' + quote(task_id, safe=''), headers=self.auth)
            if response.status_code == 429 or response.status_code >= 500:
                return None
            body = response.json()
            if response.is_error or body.get('code'):
                raise ConfigError(_provider_error(response, body), 502)
            output = body['output']
            state = output['task_status']
            if state in ('PENDING', 'RUNNING'):
                return None
            if state != 'SUCCEEDED':
                raise ConfigError(_provider_error(response, output) if output.get('code') else 'wan_execution_failed', 502)
            urls = [item['image'] for choice in output['choices'] for item in choice['message']['content']
                    if item.get('type') == 'image']
            if len(urls) != 1:
                raise ValueError()
            return urls[0]
        except httpx.TransportError:
            return None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ConfigError('wan_output_invalid', 502) from None

    def download(self, url):
        parts = urlsplit(url)
        host = parts.hostname or ''
        if (parts.scheme != 'https' or parts.username or parts.password or parts.port not in (443, None)
                or not host.endswith('.aliyuncs.com') or '.oss-' not in host):
            raise ConfigError('wan_output_invalid', 502)
        try:
            with self.client.stream('GET', url) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        raise ConfigError('media_size_invalid', 413)
                return bytes(data)
        except httpx.HTTPError:
            raise ConfigError('wan_download_failed', 502) from None
