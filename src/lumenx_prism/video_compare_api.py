"""Compose a single three-way preview from two completed Prism jobs."""
from datetime import datetime, timedelta, timezone
from fcntl import flock, LOCK_EX
import logging
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .api import config_operation, console_page, get_jobs, get_media, require_service_auth
from .idv2v import GENERATION, IDV2VJobs
from .model_configs import ConfigError
from .remake import RemakeJobs
from .video_media import probe

router = APIRouter()
logger = logging.getLogger(__name__)
FILENAME = 'prism-video-comparison.mp4'


class ComparisonRequest(BaseModel):
    idv2v_job_id: UUID
    remake_job_id: UUID


@router.get('/tools/video-compare', include_in_schema=False)
def page():
    return console_page('video-compare.html')


def generated_path(job, media, label):
    if job['status'] != 'succeeded':
        raise ConfigError(f'{label}_comparison_job_incomplete', 409)
    for artifact in (job.get('result') or {}).get('artifacts', []):
        if artifact.get('role') == 'generated_video':
            row, path = media.get(artifact['id'])
            if row['kind'] == 'video':
                return path
    raise ConfigError(f'{label}_comparison_output_missing', 409)


def encode_comparison(source, idv2v, remake, output):
    metadata = probe(source)
    width, height = (832, 480) if metadata['width'] >= metadata['height'] else (480, 832)
    normalize = (
        f'setpts=PTS-STARTPTS,fps=24,'
        f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
        f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p'
    )
    # Hold a shorter generated clip on its last frame until the source ends.
    filters = [
        f'[0:v:0]{normalize}[left]',
        f'[1:v:0]{normalize},tpad=stop_mode=clone:stop=-1[middle]',
        f'[2:v:0]{normalize},tpad=stop_mode=clone:stop=-1[right]',
        '[left][middle][right]hstack=inputs=3:shortest=1[comparison]',
    ]
    args = ['ffmpeg', '-nostdin', '-v', 'error', '-filter_complex_threads', '2']
    for path in (source, idv2v, remake):
        args.extend(['-threads', '2', '-i', str(path)])
    args.extend(['-filter_complex', ';'.join(filters), '-map', '[comparison]'])
    if metadata['has_audio']:
        args.extend(['-map', '0:a:0', '-af', 'apad', '-c:a', 'aac', '-shortest'])
    args.extend(['-c:v', 'libx264', '-threads', '2', '-preset', 'fast', '-crf', '18',
                 '-movflags', '+faststart', str(output)])
    try:
        subprocess.run(args, check=True, capture_output=True, timeout=90)
        frame_count = subprocess.check_output([
            'ffprobe', '-v', 'error', '-select_streams', 'v:0',
            '-show_entries', 'stream=nb_frames', '-of', 'csv=p=0', str(output),
        ], timeout=10)
        return int(frame_count)
    except (OSError, ValueError, subprocess.SubprocessError):
        logger.exception('Unable to encode Prism video comparison')
        raise ConfigError('video_comparison_encode_failed', 502) from None


def comparison_file(media, comparison_id):
    return media.root / 'video-comparisons' / str(comparison_id) / FILENAME


def comparison_response(output, row):
    return FileResponse(
        output, media_type='video/mp4', filename=FILENAME,
        headers={
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
            'X-Prism-Video-Frames': str(row['frame_count']),
        },
    )


def compare(payload, collection, media):
    idv2v_id, remake_id = str(payload.idv2v_job_id), str(payload.remake_job_id)
    comparison_id = str(uuid5(NAMESPACE_URL, f'prism:video-compare:{idv2v_id}:{remake_id}'))
    history = collection.database['video_comparisons']
    output = comparison_file(media, comparison_id)
    existing = history.find_one({'_id': comparison_id})
    if existing and output.is_file():
        return comparison_response(output, existing)

    idv2v = IDV2VJobs(collection.database).raw(payload.idv2v_job_id, GENERATION)
    remake = RemakeJobs(collection.database).raw(payload.remake_job_id)
    middle = generated_path(idv2v, media, 'idv2v')
    right = generated_path(remake, media, 'remake')
    source_id = idv2v['request']['source_video_media_id']
    other_id = remake['request']['source_video_media_id']
    source, left = media.get(source_id)
    if source_id != other_id:
        other, _ = media.get(other_id)
        if not source.get('sha256') or source['sha256'] != other.get('sha256'):
            raise ConfigError('video_comparison_source_mismatch', 409)

    output.parent.mkdir(parents=True, exist_ok=True)
    # Serialize encoding across API processes sharing this media directory.
    with output.with_suffix('.lock').open('ab') as lock:
        flock(lock, LOCK_EX)
        row = history.find_one({'_id': comparison_id})
        if row and output.is_file():
            return comparison_response(output, row)
        with TemporaryDirectory(prefix='encode-', dir=output.parent) as folder:
            temporary = Path(folder) / FILENAME
            frame_count = encode_comparison(left, middle, right, temporary)
            os.replace(temporary, output)
        created = datetime.now(timezone.utc)
        history.update_one({'_id': comparison_id}, {
            '$set': {'frame_count': frame_count},
            '$setOnInsert': {
                'id': comparison_id,
                'name': created.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S'),
                'created_at': created,
                'idv2v_job_id': idv2v_id,
                'idv2v_job_name': idv2v['request'].get('name') or idv2v_id,
                'remake_job_id': remake_id,
                'remake_job_name': remake['request'].get('name') or remake_id,
            },
        }, upsert=True)
    return comparison_response(output, {'frame_count': frame_count})


@router.post('/v1/video-compare', response_class=FileResponse,
             responses={200: {'content': {'video/mp4': {'schema': {'type': 'string', 'format': 'binary'}}}}},
             dependencies=[Depends(require_service_auth)])
def create_comparison(payload: ComparisonRequest, jobs=Depends(get_jobs), media=Depends(get_media)):
    return config_operation(lambda: compare(payload, jobs.collection, media))


def list_history(collection, search, limit, offset):
    query = {'$or': [
        {'idv2v_job_id': {'$regex': search.lower()}},
        {'remake_job_id': {'$regex': search.lower()}},
    ]} if search else {}
    rows = list(collection.find(query, {'_id': 0}).sort([('created_at', -1), ('id', -1)])
                .skip(offset).limit(limit + 1))
    return {'items': rows[:limit], 'has_more': len(rows) > limit}


@router.get('/v1/video-compare/history', dependencies=[Depends(require_service_auth)])
def comparison_history(
    response: Response,
    search: str = Query('', max_length=36, pattern=r'^[0-9a-fA-F-]*$'),
    limit: int = Query(10, ge=1, le=50),
    offset: int = Query(0, ge=0),
    jobs=Depends(get_jobs),
):
    response.headers['Cache-Control'] = 'no-store'
    history = jobs.collection.database['video_comparisons']
    return config_operation(lambda: list_history(history, search, limit, offset))


def load_comparison(history, media, comparison_id):
    row = history.find_one({'_id': str(comparison_id)})
    if row is None:
        raise ConfigError('video_comparison_not_found', 404)
    output = comparison_file(media, comparison_id)
    if not output.is_file():
        raise ConfigError('video_comparison_file_unavailable', 404)
    return comparison_response(output, row)


@router.get('/v1/video-compare/history/{comparison_id}/video', response_class=FileResponse,
            responses={200: {'content': {'video/mp4': {'schema': {'type': 'string', 'format': 'binary'}}}}},
            dependencies=[Depends(require_service_auth)])
def comparison_video(comparison_id: UUID, jobs=Depends(get_jobs), media=Depends(get_media)):
    history = jobs.collection.database['video_comparisons']
    return config_operation(lambda: load_comparison(history, media, comparison_id))
