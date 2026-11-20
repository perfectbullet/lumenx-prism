"""Sample a Prism video and compare single faces through InsightFace REST."""
import io
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from .h3_reference_media import INPUT_OPTIONS
from .model_configs import ConfigError
from .video_media import put_video
from .identity_source import IdentitySource


# AAC/container rounding may add up to one video frame after normalization.
MAX_IDENTITY_SECONDS = 150
IDENTITY_DURATION_TOLERANCE = 0.05


class IdentityDetectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_media_id: UUID
    reference_media_id: UUID
    model_config_id: UUID
    threshold: float = Field(default=0.4, ge=0, le=1)
    source: IdentitySource | None = None


def identity_config(configs, config_id):
    config = configs.get(str(config_id))
    if (config['kind'], config['provider'], config['protocol']) != ('video', 'insightface', 'custom_http'):
        raise ConfigError('insightface_config_invalid', 422)
    if not config.get('enabled') or not config.get('base_url'):
        raise ConfigError('insightface_config_invalid', 422)
    return config


def detect_identity(media, refs, request, config, job_id):
    if request.get('characters'):
        from .identity_multirole import detect_multiple_identity
        return detect_multiple_identity(media, refs, request, config, job_id)
    video, reference = refs
    source = media.read_verified(video['id'], video['sha256'])
    image = media.read_verified(reference['id'], reference['sha256'])
    headers = {'Authorization': f"Bearer {config['api_key']}"} if config.get('api_key') else {}

    with TemporaryDirectory(prefix='prism-identity-') as directory:
        root = Path(directory)
        path = root / 'source'
        path.write_bytes(source)
        try:
            subprocess.run(
                ['ffmpeg', '-nostdin', '-v', 'error', *INPUT_OPTIONS, '-i', str(path),
                 '-map', '0:v:0', '-vf', 'fps=1:start_time=0:round=up,scale=960:960:force_original_aspect_ratio=decrease',
                 '-frames:v', str(math.ceil(video['duration_seconds'])), str(root / '%03d.jpg')],
                check=True, capture_output=True, timeout=max(60, math.ceil(video['duration_seconds'] * 2)),
            )
        except (OSError, subprocess.SubprocessError):
            raise ConfigError('identity_video_decode_failed', 422) from None

        with httpx.Client(base_url=config['base_url'].rstrip('/') + '/', headers=headers, timeout=10) as client:
            samples, reference_selection = _compare_frames(client, sorted(root.glob('*.jpg')), image, reference['mime_type'], request['threshold'])

        annotated = root / 'annotated.mp4'
        _render_annotation(path, annotated, samples, timeout_seconds=max(120, math.ceil(video['duration_seconds'] * 4)))
        artifact = put_video(media, annotated.read_bytes(), job_id, 'identity_annotation')

    return {
        'samples': samples,
        'reference_selection': reference_selection,
        'artifacts': [artifact],
        'anomaly_intervals': _intervals(samples, video['duration_seconds']),
        'sample_interval_seconds': 1,
        'review_required': True,
    }


def _compare_frames(client, frames, image, mime_type, threshold):
    if not frames:
        raise ConfigError('identity_video_decode_failed', 422)
    reference = ('reference', image, mime_type)
    reference_faces = _post(client, 'v1/detect', {'image': reference}, {'max_faces': 100})['faces']
    if not reference_faces:
        raise ConfigError('identity_reference_no_face', 422)
    selected = reference_faces[0]
    if len(reference_faces) > 1:
        with Image.open(io.BytesIO(image)) as source:
            selected = max(reference_faces, key=lambda face: _center_largest_score(face['bbox']['pixels'], source.size))
            reference = ('reference.jpg', _crop_face(source.convert('RGB'), selected['bbox']['normalized']), 'image/jpeg')
    selection = {
        'strategy': 'center_largest',
        'detected_faces': len(reference_faces),
        'face_box': selected['bbox']['normalized'],
    }

    samples = []
    for timestamp, frame in enumerate(frames):
        target = ('frame.jpg', frame.read_bytes(), 'image/jpeg')
        faces = _post(client, 'v1/detect', {'image': target}, {'max_faces': 100})['faces']
        boxes = [dict(face['bbox']['normalized']) for face in faces]
        if len(boxes) == 1:
            boxes[0]['similarity'] = _compare(client, reference, target, threshold)
        elif boxes:
            with Image.open(frame) as source:
                for box in boxes:
                    crop = _crop_face(source, box)
                    box['similarity'] = _compare(client, reference, ('face.jpg', crop, 'image/jpeg'), threshold)

        scored = [box for box in boxes if box['similarity'] is not None]
        best = max(scored, key=lambda box: box['similarity'], default=None)
        similarity = best['similarity'] if best is not None else None
        matched = similarity is not None and similarity >= threshold
        for box in boxes:
            box['matched'] = matched and box is best

        if matched:
            status = 'matched'
        elif not boxes:
            status = 'no_face'
        else:
            status = 'suspected_mismatch' if scored else 'unscorable_face'
        samples.append(dict(timestamp_seconds=timestamp, status=status, similarity=similarity, face_boxes=boxes))
    return samples, selection


def _center_largest_score(box, image_size):
    width, height = image_size
    dx = box['x'] + box['width'] / 2 - width / 2
    dy = box['y'] + box['height'] / 2 - height / 2
    return box['width'] * box['height'] - 2 * (dx * dx + dy * dy)


def _crop_face(source, box):
    width, height = source.size
    # A tight crop isolates the selected face while leaving room for detection landmarks.
    left, top = box['left'], box['top']
    w, h = box['width'], box['height']
    crop = source.crop((
        max(0, int((left - w * 0.15) * width)),
        max(0, int((top - h * 0.15) * height)),
        min(width, round((left + w * 1.15) * width)),
        min(height, round((top + h * 1.15) * height)),
    ))
    buffer = io.BytesIO()
    crop.save(buffer, format='JPEG')
    return buffer.getvalue()


def _compare(client, reference, target, threshold):
    try:
        result = _post(client, 'v1/compare', {'source': reference, 'target': target}, {'threshold': threshold})
    except ConfigError as exc:
        if exc.code == 'insightface_face_not_found':
            return None
        raise
    return float(result['similarity'])


def _render_annotation(source, output, samples, *, timeout_seconds=120):
    filters = []
    for sample_index, sample in enumerate(samples):
        timestamp = sample['timestamp_seconds']
        start, end = max(0, timestamp - 0.5), timestamp + 0.5
        for box_index, box in enumerate(sorted(sample['face_boxes'], key=lambda box: box['matched'])):
            color = '0x22c55e' if box['matched'] else '0xf59e0b'
            left, top = float(box['left']), float(box['top'])
            visible = f"enable='gte(t,{start})*lt(t,{end})'"
            filters.append(
                f"drawbox=x=iw*{left}:y=ih*{top}:"
                f"w=iw*{float(box['width'])}:h=ih*{float(box['height'])}:"
                f"color={color}:t=4:{visible}"
            )
            score = box['similarity']
            label = f'{score:.3f}' if score is not None else 'N/A'
            if box.get('display_name'):
                label = box['display_name'] + ' ' + label
            # User names go through a text file: quotes, %, colons and filter syntax
            # cannot become FFmpeg expressions. Disable drawtext expansion as well.
            label_path = output.parent / f'identity-label-{sample_index}-{box_index}.txt'
            label_path.write_text(label.replace('\n', ' ').replace('\r', ' '), encoding='utf-8')
            font = next((p for p in (
                '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                '/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc',
                '/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc',
                '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
            ) if Path(p).is_file()), None)
            font_option = f"fontfile='{font}':" if font else ''
            filters.append(
                f"drawtext=textfile='{label_path}':expansion=none:{font_option}fontsize=max(14\\,h*0.035):"
                f"x=min(w-tw-4\\,max(4\\,w*{left})):y=max(4\\,h*{top}-th-8):"
                f"fontcolor=black:box=1:boxcolor={color}:boxborderw=3:{visible}"
            )
    command = ['ffmpeg', '-nostdin', '-v', 'error', *INPUT_OPTIONS, '-i', str(source),
               '-map', '0:v:0', '-map', '0:a:0?']
    if filters:
        # Long multi-person clips can exceed the OS per-argument size limit.
        filter_file = output.with_suffix('.filters.txt')
        filter_file.write_text(','.join(filters))
        command += ['-filter_script:v', str(filter_file)]
    command += ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'fast', '-c:a', 'aac',
                '-movflags', '+faststart', str(output)]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=timeout_seconds)
    except (OSError, subprocess.SubprocessError):
        raise ConfigError('identity_annotation_render_failed', 502) from None


def _post(client, path, files, data):
    try:
        response = client.post(path, files=files, data=data)
        if path in ('v1/compare', 'v1/embeddings') and response.status_code == 422:
            code = response.json().get('error', {}).get('code')
            if code == 'face_not_found' or (path == 'v1/embeddings' and code == 'embedding_unavailable'):
                raise ConfigError('insightface_face_not_found', 422)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise ConfigError('insightface_upstream_error', 502) from None


def _intervals(samples, duration):
    intervals = []
    for sample in samples:
        status = sample['status']
        start = sample['timestamp_seconds']
        end = min(start + 1, duration)
        if status == 'matched' or end <= start:
            continue
        if intervals and intervals[-1]['status'] == status and intervals[-1]['end_seconds'] == start:
            intervals[-1]['end_seconds'] = end
        else:
            intervals.append(dict(start_seconds=start, end_seconds=end, status=status))
    return intervals
