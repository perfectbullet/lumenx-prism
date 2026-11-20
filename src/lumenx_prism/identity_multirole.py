"""Single-video, multi-role evaluation using the existing InsightFace REST API."""
import io
import json
import math
import subprocess
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

import httpx
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .identity_detection import _crop_face, _intervals, _post, _render_annotation
from .identity_source import IdentitySource
from .model_configs import ConfigError
from .h3_reference_media import INPUT_OPTIONS
from .video_media import put_video


class CharacterReference(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    character_id: str = Field(min_length=1, max_length=100)
    name: str = Field(default='', max_length=100)
    reference_media_id: UUID
    reference_mode: Literal['auto', 'manual'] = 'auto'
    source: IdentitySource | None = None


class MultiIdentityInput(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    video_media_id: UUID
    model_config_id: UUID
    characters: list[CharacterReference] = Field(min_length=1, max_length=9)
    threshold: float = Field(default=.4, ge=0, le=1)
    name: str = Field(default='', max_length=100)

    @model_validator(mode='after')
    def distinct(self):
        for values in ([c.character_id for c in self.characters],
                       [c.reference_media_id for c in self.characters]):
            if len(set(values)) != len(values):
                raise ValueError('Each role must have a unique ID and reference image')
        return self


class ReferenceFaceInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reference_media_id: UUID
    model_config_id: UUID


def reference_metadata(db, media_id):
    """Names must come from asset records, never prompt guesses or Picture order."""
    matches = list(db.prism_work_variants.find(
        {'kind': 'character', 'selected.media.id': str(media_id)}, {'name': 1}).limit(2))
    names = {r.get('name', '').strip() for r in matches if r.get('name')}
    if len(names) == 1:
        return names.pop()
    rows = list(db.ai_jobs.find({'type': 'image_generation', 'request.asset_type': 'character',
        'result.artifacts.id': str(media_id)}, {'request.name': 1}).limit(2))
    names = {r.get('request', {}).get('name', '').strip() for r in rows if r.get('request', {}).get('name')}
    return names.pop() if len(names) == 1 else ''


def client_for(config):
    headers = {'Authorization': 'Bearer ' + config['api_key']} if config.get('api_key') else {}
    return httpx.Client(base_url=config['base_url'].rstrip('/') + '/', headers=headers, timeout=30)


def select_reference_face(client, content, mime, mode='auto'):
    faces = _post(client, 'v1/detect', {'image': ('reference', content, mime)}, {'max_faces': 100})['faces']
    if not faces:
        raise ConfigError('identity_reference_no_face', 422)
    if mode == 'manual' and len(faces) != 1:
        raise ConfigError('identity_reference_requires_single_face', 422)
    # A character sheet repeats the same role. Prefer its close-up over small body views.
    selected = max(faces, key=lambda f: f['bbox']['normalized']['width'] * f['bbox']['normalized']['height'])
    box = selected['bbox']['normalized']
    with Image.open(io.BytesIO(content)) as original:
        image = ImageOps.exif_transpose(original).convert('RGB')
        cropped = _crop_face(image, box)
    return cropped, {'strategy': 'largest_face' if mode == 'auto' else 'manual_single_face',
                     'detected_faces': len(faces), 'face_box': box}


def preview_reference(media, configs, payload):
    from .identity_detection import identity_config
    config = identity_config(configs, payload.model_config_id)
    ref = media.snapshot([payload.reference_media_id])[0]
    if ref['kind'] != 'image':
        raise ConfigError('image_reference_required', 422)
    with client_for(config) as client:
        cropped, selection = select_reference_face(client, media.read_verified(ref['id'], ref['sha256']), ref['mime_type'])
    artifact = media.put(cropped, artifact_key='identity-reference-preview:' + ref['sha256'])
    return {'original_media_id': ref['id'], 'reference': artifact, 'selection': selection,
            'name': reference_metadata(media.collection.database, ref['id']), 'model_config_revision': config['revision']}


def _embedding(client, image, contract):
    try:
        result = _post(client, 'v1/embeddings', {'image': ('face.jpg', image, 'image/jpeg')}, {})
    except ConfigError as exc:
        if exc.code == 'insightface_face_not_found':
            return None
        raise
    faces = result.get('faces') or []
    if len(faces) != 1:
        return None
    values = faces[0].get('embedding') or []
    if (not values or len(values) > 4096 or
            any(type(v) not in (float, int) or not math.isfinite(v) for v in values)):
        raise ConfigError('identity_embedding_invalid', 502)
    norm = math.sqrt(sum(v*v for v in values))
    if norm < 1e-12:
        raise ConfigError('identity_embedding_invalid', 502)
    signature = (json.dumps(result.get('model'), sort_keys=True), len(values))
    if contract and contract[0] != signature:
        raise ConfigError('identity_embedding_model_changed', 409)
    if not contract:
        contract.append(signature)
    return [v/norm for v in values]


def cosine(a, b):
    return max(-1., min(1., sum(x*y for x, y in zip(a, b))))


def assign_faces(scores):
    """Exact partial one-to-one assignment; <=9 roles, no scipy dependency."""
    if not scores or not scores[0]:
        return {}
    states = {0: (0., {})}
    for face in range(len(scores[0])):
        following = dict(states)
        for mask, (total, mapping) in states.items():
            for role, row in enumerate(scores):
                value = row[face]
                if mask & (1 << role) or value is None:
                    continue
                target = mask | (1 << role)
                if total + value > following.get(target, (-math.inf, {}))[0]:
                    following[target] = (total + value, {**mapping, role: face})
        states = following
    return max(states.values(), key=lambda state: state[0])[1]


def compare_multiple_frames(client, frames, roles, refs, read, threshold, save_reference=None):
    contract, references, baseline = [], [], []
    for index, (role, ref) in enumerate(zip(roles, refs)):
        cropped, selection = select_reference_face(client, read(ref), ref['mime_type'], role['reference_mode'])
        vector = _embedding(client, cropped, contract)
        if vector is None:
            raise ConfigError('identity_reference_unscorable', 422)
        baseline.append(vector)
        label = role.get('name', '').strip() or chr(65 + index)
        record = dict(character_id=role['character_id'], display_name=label,
                      original_reference_media_id=(role.get('source') or {}).get('original_reference_media_id') or ref['id'],
                      selection=selection, model_contract=json.loads(contract[0][0]))
        if save_reference:
            record['reference'] = save_reference(cropped, index)
        references.append(record)

    memory = [deque(maxlen=50) for _ in roles]
    last_seen = [-100 for _ in roles]
    samples = []
    for timestamp, frame in enumerate(frames):
        content = frame.read_bytes()
        faces = _post(client, 'v1/detect', {'image': ('frame.jpg', content, 'image/jpeg')}, {'max_faces': 100})['faces']
        boxes, vectors = [], []
        with Image.open(io.BytesIO(content)) as image:
            for detected in faces:
                box = detected['bbox']['normalized']
                vectors.append(_embedding(client, _crop_face(image, box), contract))
                boxes.append({**box, 'similarity': None, 'matched': False,
                              'character_id': None, 'display_name': 'Unknown'})
        original_scores = [[cosine(base, vector) if vector is not None else None
                            for vector in vectors] for base in baseline]
        scores = []
        for index, row in enumerate(original_scores):
            if timestamp-last_seen[index] > 5:
                memory[index].clear()
            scores.append([None if value is None or value < threshold else
                           .8*value + .2*sum(cosine(vectors[j], v) for v in memory[index])/len(memory[index])
                           if memory[index] else value
                           for j, value in enumerate(row)])
        assignment = assign_faces(scores)
        characters = []
        for index, role in enumerate(roles):
            selected = assignment.get(index)
            value = original_scores[index][selected] if selected is not None else None
            name = references[index]['display_name']
            status = 'matched' if selected is not None else 'no_face' if not boxes else 'unknown'
            if selected is None and boxes and not any(v is not None for v in vectors):
                status = 'unscorable_face'
            if selected is not None:
                boxes[selected].update(similarity=value, matched=True, character_id=role['character_id'], display_name=name)
                other = max((row[selected] for i, row in enumerate(original_scores)
                             if i != index and row[selected] is not None), default=-1.)
                # Ambiguous assignment is never accepted or learned as a stable identity.
                if value-other < .05:
                    status = 'ambiguous'
                    boxes[selected].update(matched=False, character_id=None, display_name='Unknown')
                elif value >= threshold+.1:
                    memory[index].append(vectors[selected])
                    last_seen[index] = timestamp
            characters.append(dict(character_id=role['character_id'], display_name=name,
                                   status=status, similarity=value))
        status = 'matched' if all(c['status'] == 'matched' for c in characters) else 'no_face' if not boxes else 'unknown'
        samples.append(dict(timestamp_seconds=timestamp, status=status, similarity=None,
                            face_boxes=boxes, characters=characters))
    return samples, references


def detect_multiple_identity(media, refs, request, config, job_id):
    video = refs[0]
    with TemporaryDirectory(prefix='prism-multi-identity-') as directory:
        root = Path(directory)
        source = root/'source.mp4'
        source.write_bytes(media.read_verified(video['id'], video['sha256']))
        try:
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *INPUT_OPTIONS, '-i', str(source),
                '-map', '0:v:0', '-vf', 'fps=1:start_time=0:round=up,scale=960:960:force_original_aspect_ratio=decrease',
                '-frames:v', str(math.ceil(video['duration_seconds'])), str(root/'%03d.jpg')],
                check=True, capture_output=True, timeout=max(60, math.ceil(video['duration_seconds']*2)))
        except (OSError, subprocess.SubprocessError):
            raise ConfigError('identity_video_decode_failed', 422) from None
        frames = sorted(root.glob('*.jpg'))
        if not frames:
            raise ConfigError('identity_video_decode_failed', 422)
        with client_for(config) as client:
            samples, references = compare_multiple_frames(client, frames, request['characters'], refs[1:],
                lambda ref: media.read_verified(ref['id'], ref['sha256']), request['threshold'],
                lambda content, index: media.put(content, job_id=job_id, artifact_key='identity-reference-'+str(index)))
        annotated = root/'annotated.mp4'
        _render_annotation(source, annotated, samples, timeout_seconds=max(120, math.ceil(video['duration_seconds']*4)))
        artifact = put_video(media, annotated.read_bytes(), job_id, 'identity_annotation')
        summaries = []
        for index, reference in enumerate(references):
            points = [{'timestamp_seconds': s['timestamp_seconds'], **s['characters'][index]} for s in samples]
            values = [p['similarity'] for p in points if p['status'] == 'matched']
            anomalies = _intervals(points, video['duration_seconds'])
            screenshots = []
            for anomaly in anomalies[:8]:
                stamp = anomaly['start_seconds']
                shot = media.put(frames[stamp].read_bytes(), job_id=job_id,
                    artifact_key=f'identity-evidence-{index}-{stamp}')
                screenshots.append({'timestamp_seconds': stamp, 'status': anomaly['status'],
                                    'media': shot, 'download_url': '/v1/media/'+shot['id']+'/download'})
            summaries.append({**reference, 'matched_samples': len(values), 'total_samples': len(samples),
                'coverage': len(values)/len(samples), 'min_similarity': min(values) if values else None,
                'anomaly_intervals': anomalies, 'screenshots': screenshots,
                'quality': 'PASS' if len(values) == len(samples) else 'REVIEW'})
    return {'schema_version': 2, 'samples': samples, 'characters': summaries,
            'anomaly_intervals': _intervals(samples, video['duration_seconds']),
            'sample_interval_seconds': 1, 'artifacts': [artifact], 'review_required': True,
            'model_config_revision': config['revision'], 'model': config['model'],
            'tracking': {'memory_samples': 50, 'reset_after_missing_seconds': 5,
                         'note': 'Sampled identity association; not continuous per-frame tracking.'}}
