"""Durable, single-subject FaceFusion candidates. Never mutates the source video."""
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import io
from PIL import Image
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .identity_detection import IdentityDetectionInput, identity_config
from .jobs import utcnow
from .identity_source import CropBox
from .model_configs import ConfigError, ModelConfigs
from .video_media import MAX_VIDEO_BYTES, put_video

MODELS = ('hyperswap_1a_256', 'inswapper_128_fp16')


class FaceFusionParameters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    http_timeout_seconds: float = Field(default=60, ge=1, le=600)
    timeout_seconds: float = Field(default=7200, ge=60, le=86400)
    poll_seconds: float = Field(default=3, ge=.1, le=60)


class ClipRange(BaseModel):
    """Seconds in the saved source video; both ends are explicit and finite."""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)

    @model_validator(mode='after')
    def duration(self):
        if not 2 <= self.end_seconds - self.start_seconds <= 150:
            raise ValueError('A clip must be between 2 and 150 seconds')
        return self


class ReferenceCrop(BaseModel):
    model_config = ConfigDict(extra='forbid')
    original_media_id: UUID
    box: CropBox


class CalibrationInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    source_detection_job_id: UUID
    model_config_id: UUID
    single_subject_confirmed: Literal[True]
    name: str = Field(default='', max_length=100)
    clip: ClipRange | None = None
    reference_media_id: UUID | None = None
    reference_crop: ReferenceCrop | None = None
    pixel_boost: Literal['256x256', '512x512'] = '512x512'
    enhance_face: bool = False
    reference_frame_mode: Literal['auto', 'manual'] = 'auto'
    reference_frame_number: int = Field(default=0, ge=0)
    reference_face_distance: float = Field(default=.3, ge=0, le=1)

    @model_validator(mode='after')
    def distance_step(self):
        if self.reference_crop and not self.reference_media_id:
            raise ValueError('reference_crop requires reference_media_id')
        if abs(self.reference_face_distance * 20 - round(self.reference_face_distance * 20)) > 1e-6:
            raise ValueError('reference_face_distance must be a multiple of 0.05')
        return self


class CandidateChoice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    choice: Literal['original', 'candidate']


def facefusion_config(configs, config_id):
    row = configs.get(str(config_id))
    if not row.get('enabled') or (row['kind'], row['provider'], row['protocol']) != ('video', 'facefusion', 'custom_http'):
        raise ConfigError('facefusion_config_invalid', 422)
    if row['model'] not in MODELS or not row.get('base_url'):
        raise ConfigError('facefusion_config_invalid', 422)
    FaceFusionParameters.model_validate(row['parameters'])
    return row


def validate_target_report(result):
    samples = result.get('samples') or []
    if not samples or not any(s.get('face_boxes') for s in samples):
        raise ConfigError('calibration_target_face_missing', 422)
    if any(len(s.get('face_boxes', [])) > 1 for s in samples):
        raise ConfigError('calibration_multiple_people_unsupported', 422)


def calibration_source(jobs, source_id, configs, media, *, check_target=True, reference_media_id=None):
    source = jobs.get(str(source_id))
    if source['type'] != 'identity_detection' or source['status'] != 'succeeded':
        raise ConfigError('calibration_detection_required', 422)
    if source['request'].get('characters'):
        raise ConfigError('calibration_single_subject_detection_required', 422)
    result = source.get('result') or {}
    if reference_media_id is None and result.get('reference_selection', {}).get('detected_faces') != 1:
        raise ConfigError('calibration_single_reference_required', 422)
    # Other people outside a selected clip must not block extracting that clip.
    # The newly saved clip receives its own mandatory detection before FaceFusion.
    if check_target:
        validate_target_report(result)
    request = IdentityDetectionInput.model_validate(source['request'])
    detector = identity_config(configs, request.model_config_id)
    if detector['revision'] != source['model_config']['revision']:
        raise ConfigError('calibration_detection_config_changed', 409)
    refs = media.snapshot([request.video_media_id, request.reference_media_id])
    for original, ref in zip(source['reference_snapshot'], refs):
        if ref['sha256'] != original['sha256']:
            raise ConfigError('media_content_changed', 409)
        media.read_verified(ref['id'], ref['sha256'])
    if reference_media_id is not None:
        replacement = media.snapshot([reference_media_id])[0]
        if replacement['kind'] != 'image':
            raise ConfigError('image_reference_required', 422)
        if replacement.get('size_bytes', 0) > 20 * 1024 * 1024:
            raise ConfigError('media_size_invalid', 413)
        media.read_verified(replacement['id'], replacement['sha256'])
        refs[1] = replacement
    return source, refs


def prepare_calibration(jobs, payload, configs, media):
    config = facefusion_config(configs, payload.model_config_id)
    source, refs = calibration_source(jobs, payload.source_detection_job_id, configs, media, check_target=payload.clip is None and payload.reference_media_id is None, reference_media_id=payload.reference_media_id)
    duration = refs[0]['duration_seconds']
    if payload.clip:
        if payload.clip.end_seconds > duration + 1e-6:
            raise ConfigError('calibration_clip_out_of_bounds', 422)
        duration = payload.clip.end_seconds - payload.clip.start_seconds
    # Reference frames are relative to the selected clip, not the full source.
    frames = float(Fraction(refs[0].get('fps') or '24/1')) * duration
    if payload.reference_frame_mode == 'manual' and payload.reference_frame_number >= frames:
        raise ConfigError('calibration_reference_frame_invalid', 422)
    if payload.reference_crop:
        original = validate_reference_crop(media, payload.reference_crop, refs[1])
        refs.append(original)  # Preserve the unmodified card SHA alongside the final face.
    return config, refs


def validate_reference_crop(media, provenance, face):
    original = media.snapshot([provenance.original_media_id])[0]
    if original['kind'] != 'image':
        raise ConfigError('image_reference_required', 422)
    content = media.read_verified(original['id'], original['sha256'])
    width, height = original['width'], original['height']
    # Canvas coordinates follow the browser's EXIF-oriented image, not raw JPEG axes.
    with Image.open(io.BytesIO(content)) as image:
        if image.getexif().get(274) in (5, 6, 7, 8):
            width, height = height, width
    box = provenance.box
    if (box.x + box.width > width + .01 or box.y + box.height > height + .01
            or face['width'] != round(box.width) or face['height'] != round(box.height)):
        raise ConfigError('identity_crop_invalid', 422)
    return original


def choose_target_frame(report, target, mode, manual_frame):
    """Use a visible single face with the largest sampled area, not a padded first frame.

    Sampling cannot guarantee FaceFusion detector acceptance or track identity across cuts.
    Manual selection remains available; no fallback to replacing every face.
    """
    fps = float(Fraction(target.get('fps') or '24/1'))
    duration = target['duration_seconds']
    if mode == 'manual':
        return {'mode':mode, 'frame_number':manual_frame, 'timestamp_seconds':manual_frame / fps}
    candidates = []
    for sample in report.get('samples', []):
        boxes = sample.get('face_boxes') or []
        time = sample.get('timestamp_seconds', -1)
        if len(boxes) != 1 or not 0 <= time < duration:continue
        box = boxes[0]
        area = float(box.get('width', 0)) * float(box.get('height', 0))
        if area > 0:candidates.append((area, -abs(time-duration/2), time))
    if not candidates:raise ConfigError('calibration_target_face_missing', 422)
    time = max(candidates)[2]
    frame = min(max(0, round(time * fps)), max(0, int(duration * fps)-1))
    return {'mode':mode, 'frame_number':frame, 'timestamp_seconds':frame / fps,
            'selection_basis':'largest_single_face_sample'}


def extract_segment(media, original, clip, job_id):
    """Accurate re-encoded cut, keeping source untouched and retaining any audio.

    Stream-copy is unsuitable: keyframe alignment can include a different person
    before the requested start. Stable per-job media IDs make recovery repeatable.
    """
    content = media.read_verified(original['id'], original['sha256'])
    media.root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(media.root).free < len(content) * 4 + 256 * 1024 * 1024:
        raise ConfigError('media_disk_full', 503)
    with TemporaryDirectory(prefix='identity-segment-', dir=media.root) as directory:
        path = Path(directory) / 'source.mp4'
        output = Path(directory) / 'segment.mp4'
        path.write_bytes(content)
        length = clip.end_seconds - clip.start_seconds
        try:
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path),
                '-ss', str(clip.start_seconds), '-t', str(length),
                '-map', '0:v:0', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'fast',
                '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags', '+faststart', str(output)],
                check=True, capture_output=True, timeout=max(120, int(original['duration_seconds'] * 4)))
        except (OSError, subprocess.SubprocessError):
            raise ConfigError('calibration_clip_failed', 502) from None
        segment = put_video(media, output.read_bytes(), job_id, 'identity_segment')
    if ((segment['width'], segment['height']) != (original['width'], original['height'])
            or abs(segment['duration_seconds'] - length) > .2
            or segment['has_audio'] != original['has_audio']):
        raise ConfigError('calibration_clip_properties_changed', 502)
    media.collection.update_one({'_id': segment['id']}, {'$set': {
        'source_video_media_id': original['id'], 'source_range': clip.model_dump(mode='json')}})
    return segment


MEMORY_MARKERS = ('CUBLAS_STATUS_ALLOC_FAILED', 'CUDNN_STATUS_ALLOC_FAILED',
                  'CUDA_ERROR_OUT_OF_MEMORY', 'CUDA OUT OF MEMORY', 'CUDA ERROR: OUT OF MEMORY',
                  'CUDA FAILURE 2: OUT OF MEMORY')


def failure_detail(external, lines=()):
    """Classify only explicit GPU allocation errors; CPU OOM/other CUDA faults stay generic."""
    raw = str(external.get('error_code') or '')
    marker = next((m for m in MEMORY_MARKERS if m in '\n'.join(str(x) for x in lines[-200:])[-262144:].upper()), None)
    if raw.lower() in ('cuda_out_of_memory', 'gpu_out_of_memory', 'insufficient_vram') or marker:
        return {'code':'facefusion_insufficient_vram', 'external_error_code':raw,
                'evidence':marker or raw}
    return {'code':'facefusion_execution_failed', 'external_error_code':raw}


def external_failure(client, id, external):
    # Diagnostic retrieval must never requeue an already failed inference or hide its outcome.
    try:
        lines = client.logs(id).get('lines', [])
        if not isinstance(lines, list):lines = []
    except (httpx.HTTPError, ConfigError, ValueError, TypeError):
        lines = []
    return failure_detail(external, lines)


def diagnose_failure(jobs, configs, id):
    """Read-only diagnosis for older failed Prism tasks; never changes IDs or submits work."""
    job = jobs.get(str(id))
    if job['type'] != 'identity_calibration' or job['status'] != 'failed':
        raise ConfigError('calibration_failed_task_required', 409)
    result = {'job_id':job['id'], 'code':job.get('error_code')}
    if job.get('error_code') != 'facefusion_execution_failed':return result
    state = job.get('calibration_state') or {}
    if state.get('failure_detail'):return {**result, **state['failure_detail']}
    if not state.get('external_job_id'):return result
    try:
        config = facefusion_config(configs, job['model_config']['id'])
        if config['revision'] != job['model_config']['revision']:return result
        client = FaceFusionClient(config)
        try:return {**result, **external_failure(client, state['external_job_id'], {'error_code':state.get('external_error_code')})}
        finally:client.close()
    except ConfigError:return result


class FaceFusionClient:
    """No auth header, no redirects, no caller-controlled remote URL or disk path."""
    def __init__(self, config):
        self.parameters = FaceFusionParameters.model_validate(config['parameters'])
        self.client = httpx.Client(base_url=config['base_url'].rstrip('/') + '/',
                                  timeout=self.parameters.http_timeout_seconds, follow_redirects=False)

    def json(self, method, path, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if response.status_code >= 500 or response.status_code == 429:
            raise httpx.TransportError('facefusion_temporarily_unavailable')
        if response.status_code >= 300:
            raise ConfigError('facefusion_request_rejected', 502, details={'http_status': response.status_code})
        return response.json()

    def upload(self, media, ref):
        blob = media.read_verified(ref['id'], ref['sha256'])
        suffix = '.mp4' if ref['kind'] == 'video' else '.png' if ref['mime_type'] == 'image/png' else '.jpg' if ref['mime_type'] == 'image/jpeg' else '.webp'
        row = self.json('POST', 'v1/media', files={'file': ('input' + suffix, blob, ref['mime_type'])})
        return str(UUID(row['id']))

    def submit(self, payload, key):
        return self.json('POST', 'v1/jobs', json=payload, headers={'Idempotency-Key': key})

    def job(self, id):
        return self.json('GET', 'v1/jobs/' + str(UUID(id)))

    def logs(self, id):
        return self.json('GET', 'v1/jobs/' + str(UUID(id)) + '/logs', params={'tail':200}, timeout=5)

    def download(self, id):
        chunks, size = [], 0
        with self.client.stream('GET', 'v1/jobs/' + str(UUID(id)) + '/result') as response:
            if response.status_code >= 500 or response.status_code == 429:
                raise httpx.TransportError('facefusion_temporarily_unavailable')
            if response.status_code >= 300:
                raise ConfigError('facefusion_result_unavailable', 502)
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_VIDEO_BYTES:
                    raise ConfigError('calibration_output_too_large', 502)
                chunks.append(chunk)
        return b''.join(chunks)

    def close(self):
        self.client.close()


def calibration_step(jobs, configs, media, job, save, client_factory=None):
    """One bounded durable step. None means requeue; leases fence all state changes."""
    payload = CalibrationInput.model_validate(job['request'])
    config = facefusion_config(configs, payload.model_config_id)
    if config['revision'] != job['model_config']['revision']:
        raise ConfigError('model_config_changed', 409)
    state = dict(job.get('calibration_state') or {})
    if not state:
        source, refs = calibration_source(jobs, payload.source_detection_job_id, configs, media, check_target=payload.clip is None and payload.reference_media_id is None, reference_media_id=payload.reference_media_id)
        state = {'stage': 'extracting' if payload.clip else 'reference_detection' if payload.reference_media_id else 'uploading', 'started_at': utcnow(), 'source_detection_job_id': source['id'],
                 'detector_snapshot': source['model_config'], 'idempotency_key': 'prism-calibration:' + job['_id']}
        save(calibration_state=state, phase=state['stage'])
    params = FaceFusionParameters.model_validate(config['parameters'])
    if utcnow() - state['started_at'] > timedelta(seconds=params.timeout_seconds):
        raise ConfigError('calibration_wait_timeout', 504)
    source = jobs.get(str(payload.source_detection_job_id))
    detector = identity_config(configs, source['request']['model_config_id'])
    if detector['revision'] != state['detector_snapshot']['revision']:
        raise ConfigError('calibration_detection_config_changed', 409)
    def checkpoint(**values):
        state.update(values)
        save(calibration_state=dict(state), phase=state['stage'], waiting_reason=None)
    refs = job['reference_snapshot']
    target, baseline = refs[0], source
    if payload.clip:
        if not state.get('segment'):
            segment = extract_segment(media, refs[0], payload.clip, job['_id'])
            checkpoint(stage='segment_detection', segment=segment, source_range=payload.clip.model_dump(mode='json'))
        target = state['segment']
    if payload.clip or payload.reference_media_id:
        # A changed face invalidates both whole-video and clip baseline scores.
        # The exact same new image is used for the new baseline and candidate check.
        detection_key = 'segment_detection_job_id' if payload.clip else 'reference_detection_job_id'
        stage = 'segment_detection' if payload.clip else 'reference_detection'
        if not state.get(detection_key):
            baseline_request = {**source['request'], 'video_media_id': target['id'], 'reference_media_id': refs[1]['id']}
            baseline_request.pop('source', None)
            detection = jobs.submit_new('identity_detection', IdentityDetectionInput.model_validate(baseline_request),
                'calibration:' + job['_id'] + ':' + stage.replace('_', '-'), configs, media)
            checkpoint(stage=stage, **{detection_key: detection['id']})
        baseline = jobs.get(state[detection_key])
        if baseline['status'] in ('queued', 'running'):
            return None
        if baseline['status'] != 'succeeded':
            raise ConfigError('calibration_segment_detection_failed' if payload.clip else 'calibration_reference_detection_failed',
                502, details={'child_error_code': baseline.get('error_code')})
        if baseline['result'].get('reference_selection', {}).get('detected_faces') != 1:
            raise ConfigError('calibration_single_reference_required', 422)
        validate_target_report(baseline['result'])
        if job['request'].get('reference_frame_mode', 'manual') == 'manual' and payload.reference_frame_number >= float(Fraction(target.get('fps') or '24/1')) * target['duration_seconds']:
            raise ConfigError('calibration_reference_frame_invalid', 422)
    if not state.get('target_reference'):
        # Existing stored requests lacking this field retain their original manual frame.
        selection = choose_target_frame(baseline['result'], target, job['request'].get('reference_frame_mode', 'manual'), payload.reference_frame_number)
        checkpoint(target_reference=selection)
    client = (client_factory or FaceFusionClient)(config)
    try:
        if not state.get('source_upload_id'):
            checkpoint(source_upload_id=client.upload(media, refs[1]))
        if not state.get('target_upload_id'):
            checkpoint(target_upload_id=client.upload(media, target))
        if not state.get('external_job_id'):
            request = {'source_media_ids': [state['source_upload_id']], 'target_media_id': state['target_upload_id'],
                       'model': config['model'], 'pixel_boost': payload.pixel_boost, 'enhance_face': payload.enhance_face,
                       'face_selector_mode': 'reference', 'reference_face_position': 0,
                       'reference_frame_number': state['target_reference']['frame_number'],
                       'reference_face_distance': payload.reference_face_distance, 'output_quality': 90}
            # Upload IDs and the exact body are persisted before calling the external service.
            checkpoint(stage='submitting', external_request=request)
            external = client.submit(state['external_request'], state['idempotency_key'])
            checkpoint(stage='facefusion', external_job_id=str(UUID(external['id'])))
        if not state.get('candidate'):
            external = client.job(state['external_job_id'])
            checkpoint(external_status=external['status'], external_execution_seconds=external.get('execution_seconds'), external_error_code=external.get('error_code'))
            if external['status'] in ('queued', 'processing'):
                return None
            if external['status'] != 'succeeded':
                detail = external_failure(client, state['external_job_id'], external)
                checkpoint(failure_detail=detail)
                raise ConfigError(detail['code'], 502, details=detail)
            checkpoint(stage='downloading')
            candidate = put_video(media, client.download(state['external_job_id']), job['_id'], 'identity_candidate')
            if ((candidate['width'], candidate['height']) != (target['width'], target['height'])
                    or abs(candidate['duration_seconds'] - target['duration_seconds']) > .2
                    or candidate['has_audio'] != target['has_audio']):
                raise ConfigError('calibration_output_properties_changed', 502)
            checkpoint(stage='candidate_detection', candidate=candidate)
        if not state.get('candidate_detection_job_id'):
            detector_request = {**source['request'], 'video_media_id': state['candidate']['id'], 'reference_media_id': refs[1]['id']}
            # Candidate is a new media item, not the original H3 output; do not assert H3 ownership.
            detector_request.pop('source', None)
            child = jobs.submit_new('identity_detection', IdentityDetectionInput.model_validate(detector_request),
                                    'calibration:' + job['_id'] + ':candidate-detection', configs, media)
            checkpoint(candidate_detection_job_id=child['id'])
        child = jobs.get(state['candidate_detection_job_id'])
        if child['status'] in ('queued', 'running'):
            return None
        if child['status'] != 'succeeded':
            raise ConfigError('calibration_candidate_detection_failed', 502, details={'child_error_code': child.get('error_code')})
        checkpoint(stage='completed')
        return {'artifacts': [state['candidate']], 'original_video_media_id': target['id'],
                'source_video_media_id': refs[0]['id'], 'source_range': state.get('source_range'),
                'baseline_detection_job_id': baseline['id'], 'target_reference':state['target_reference'],
                'reference_media_id': refs[1]['id'], 'source_reference_media_id': source['request']['reference_media_id'],
                'source_detection_job_id': source['id'],
                'reference_crop': payload.reference_crop.model_dump(mode='json') if payload.reference_crop else None,
                'candidate_detection_job_id': child['id'], 'before': baseline['result'], 'after': child['result'],
                'review_required': True, 'external_job_id': state['external_job_id']}
    finally:
        client.close()
