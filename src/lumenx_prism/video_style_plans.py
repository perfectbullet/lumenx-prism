"""Per-video style proposals. Existing AI jobs remain the only execution state."""
from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field
from .model_configs import ConfigError
from .image_samples import ImageSamples
from .image_jobs import ImageJobs
from .image_schemas import ImageRequest
from .video_test_cases import VideoTestCases

# Rendering vocabulary only. LumenX scene examples are deliberately not copied.
EDIT_STYLES = {
    'cinematic_realism': 'cinematic photorealism, natural proportions, realistic materials, subtle film grain, restrained film color grading',
    'classic_film_noir': 'classic black-and-white film noir rendering, monochrome palette, strong chiaroscuro, film grain',
    'japanese_film_look': 'Japanese film photography, soft restrained contrast, delicate film grain, natural skin and material rendering, subtle muted colors',
    'hong_kong_cinema': 'Hong Kong cinema aesthetic, rich cinematic color separation, expressive contrast, film grain, natural human proportions',
    'symmetric_pastel_cinema': 'pastel colors, finely crafted surfaces, storybook cinema aesthetic; retain the source composition instead of imposing symmetry',
    'warm_hand_drawn_anime': 'warm hand-drawn 2D animation, delicate linework, soft painted textures and restrained cel shading',
    'modern_cel_anime': 'modern cinematic 2D anime, clean fine linework, controlled cel shading, detailed painted surfaces, recognizable facial proportions',
    '80s_90s_urban_anime': '1980s and 1990s hand-drawn anime, ink outlines, analog cel colors, painted backgrounds and subtle film grain',
    'fashion_battle_anime': 'stylish action anime rendering, precise bold linework, graphic cel shading, expressive color contrast; preserve source clothing and props',
    'stylized_3d_animation': 'high-quality stylized 3D animated feature rendering, crafted materials, softened forms and detailed surfaces without changing subject proportions',
    'graphic_novel': 'graphic novel ink rendering, bold contour lines, controlled crosshatching, graphic shadow shapes and limited color palette',
    'painterly_3d_series': 'painterly 3D animation aesthetic, visible brush textures, layered painted materials, graphic highlights and rich color harmony',
    'dark_fantasy': 'dark fantasy illustration rendering, intricate painted texture, subdued colors and rich shadows; do not invent fantasy creatures or objects',
    'chinese_ink_fantasy': 'Chinese ink wash illustration, expressive ink edges, layered tonal washes and delicate brushwork; retain all source subjects and their positions',
    'clay_stop_motion': 'handmade clay stop-motion appearance, tactile clay surfaces, subtle sculpted texture and miniature material rendering',
}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class PlanCreate(Strict):
    style_sample_id: UUID
    frame_index: int = Field(default=0, ge=0, le=20000)


class VideoPrompts(Strict):
    idv2v: str = Field('', max_length=30000)
    remake: str = Field('', max_length=30000)
    ltx: str = Field('', max_length=30000)


class PlanEdit(Strict):
    expected_revision: int = Field(ge=1)
    image_prompt: str = Field(min_length=1, max_length=12000)
    negative_prompt: str = Field('', max_length=3000)
    reference_mode: Literal['source_only', 'source_and_style'] = 'source_only'
    video_prompts: VideoPrompts


class ImageGenerate(Strict):
    expected_revision: int = Field(ge=1)
    seed: int = Field(default=42, ge=0, le=2**53-1)
    batch_size: int = Field(default=1, ge=1, le=4)
    model_config_id: UUID | None = None


class CandidateSelect(Strict):
    expected_revision: int = Field(ge=1)
    image_job_id: UUID
    media_id: UUID
    aligned: Literal[True]


class VideoGenerate(Strict):
    expected_revision: int = Field(ge=1)
    seed: int = Field(default=42, ge=0, le=2**53-1)


class ResultImport(Strict):
    model: Literal['telestyle', 'idv2v', 'remake', 'ltx']
    video_media_id: UUID
    quality_status: Literal['pending_review', 'accepted', 'rejected'] = 'pending_review'
    model_prompt: str = Field('', max_length=30000)
    configuration_notes: str = Field('', max_length=6000)
    expected_revision: int = Field(ge=1)


def style_library(db):
    rows = ImageSamples(db).list('style')['items']
    for row in rows:
        preset = row.get('source', {}).get('preset_id')
        row['edit_style_prompt'] = EDIT_STYLES.get(preset, row.get('positive_prompt', ''))
        row['video_validation'] = 'not_evaluated'
    return {'items': rows}


def draft_prompt(style):
    return ('Edit the FIRST image as a single movie frame. The FIRST image is the sole authority for '
            'content, person count, identities, body positions, scale, poses, head angles, gaze, mouth state, '
            'hairstyles, clothing design, props, background geometry, camera framing, crop and occlusion. '
            'Keep people cropped at the frame edge cropped; do not recenter, zoom out or complete cropped bodies. '
            'Change only the visual rendering: ' + style['edit_style_prompt'] + '. '
            'Retain the source lighting direction unless the selected style explicitly requires a different tonal treatment. '
            'If a SECOND reference image is supplied, use it ONLY for linework, brushwork, materials and palette. '
            'Do not copy its people, poses, costumes, objects, scene, framing or layout. '
            'Do not add people, props, text, borders, panels or character-sheet views. '
            'Return one full-bleed frame with the source aspect ratio.')


def video_drafts(style):
    common = ('Restyle the source shot into '+style['edit_style_prompt']+'. '
              'Match the approved edited first frame. Preserve source identities, person count, expressions, '
              'gaze, mouth timing, body movement, framing, occlusion and duration. Do not invent props or people.')
    return {'idv2v': common,
            'remake': 'subject_definitions:\n<Video 1> supplies source content, motion and timing.\n'
                      '<Picture 1> is the approved style first frame.\n\nsummary:\n[video editing] '+common+
                      '\n\nretention_analysis:\nRetain all source performance, framing and occlusion. '
                      'Picture 1 supplies rendering style and matching appearance only.\n\ndetailed_description:\n'+common+
                      '\n\noverall_soundscape:\nRetain the source soundtrack when present.\n\nnon_diegetic_music:\nNo added music.'}


def image_size(width, height):
    scale = min(1, 1536 / max(width, height), math.sqrt(2000000 / (width * height)))
    w,h=max(256, math.floor(width*scale/32)*32), max(256, math.floor(height*scale/32)*32)
    if abs((w/h)/(width/height)-1)>.06:
        raise ConfigError('style_frame_aspect_unsupported',422)
    return w,h


class StylePlans:
    def __init__(self, db, media):
        self.db, self.media = db, media
        self.collection = db['video_test_style_plans']
        self.runs = db['video_test_style_runs']

    def indexes(self):
        self.collection.create_index([('case_id', 1), ('created_at', 1)])
        self.runs.create_index([('plan_id', 1), ('created_at', 1)])

    def raw(self, plan_id):
        row = self.collection.find_one({'_id': str(plan_id)})
        if row is None: raise ConfigError('style_plan_not_found', 404)
        return row

    def public(self, row):
        result = {'id': row['_id'], **{k:v for k,v in row.items() if k not in ('_id', 'selection_history')}}
        image_jobs = list(self.db.ai_jobs.find({'type':'image_generation', 'request.source_context.style_plan_id':row['_id']}).sort('created_at', -1))
        result['image_jobs'] = [{'id':j['_id'], 'status':j['status'], 'error_code':j.get('error_code'),
            'created_at':j.get('created_at'), 'prompt':j.get('effective_prompt'),
            'negative_prompt':j.get('negative_prompt'), 'plan_revision':j['request']['source_context'].get('plan_revision'),
            'artifacts':(j.get('result') or {}).get('artifacts', []),
            'seed':j['request'].get('seed'), 'model':(j.get('model_config') or {}).get('name')} for j in image_jobs]
        from .style_transfer import StyleJobs, KIND
        videos = list(self.db.ai_jobs.find({'type':{'$in':[KIND,'idv2v_video_generation','remake_video_generation']}, 'request.context.style_plan_id':row['_id']}).sort('created_at', -1))
        result['video_runs'] = [{'id':j['_id'], 'origin':'prism_job', 'model':'remake' if j['type']=='remake_video_generation' else 'idv2v' if j['type']=='idv2v_video_generation' else 'telestyle', 'status':j['status'],
            'quality_status':j.get('quality_status','pending_review'), 'error_code':j.get('error_code'),
            'artifacts':(j.get('result') or {}).get('artifacts',[]), 'created_at':j.get('created_at'),
            'selected_frame_snapshot':j.get('reference_snapshot',[]), 'review_notes':j.get('review_notes',''),
            'plan_revision':j['request']['context'].get('plan_revision'),
            'source_video_media_id':j['request'].get('source_video_media_id'),
            'selected_frame_media_id':j['request'].get('stylized_first_frame_media_id'),
            'duration_ms':j.get('duration_ms'), 'execution_timing':j.get('execution_timing'),
            'resource_usage':j.get('resource_usage')}
            for j in videos]
        result['video_runs'] += [{'id':r['_id'], **{k:v for k,v in r.items() if k!='_id'}}
                                 for r in self.runs.find({'plan_id':row['_id']}).sort('created_at', -1)]
        return result

    def get(self, plan_id): return self.public(self.raw(plan_id))

    def list(self, case_id):
        VideoTestCases(self.db).get(str(case_id))
        return {'items':[self.public(r) for r in self.collection.find({'case_id':str(case_id)}).sort('created_at',1)]}

    def create(self, case_id, payload):
        self.indexes()
        case = VideoTestCases(self.db).get(str(case_id))
        if case['suite']=='showcase' or not case.get('source_media'):
            raise ConfigError('style_plan_requires_source_video',422)
        style = next((s for s in style_library(self.db)['items'] if s['id']==str(payload.style_sample_id)), None)
        if style is None: raise ConfigError('style_sample_not_found',404)
        if not style.get('original_media_id'): raise ConfigError('style_sample_image_missing',422)
        # Creating a draft only extracts a frame; no model invocation occurs.
        if payload.frame_index==0 and case.get('first_frame'):
            frame = self.media.public(self.media.get(case['first_frame']['id'])[0])
        else:
            from .video_frames import extract_frame, FrameRequest
            frame = extract_frame(self.media, FrameRequest(video_media_id=case['source_media']['id'],frame_index=payload.frame_index))
        source = self.media.snapshot([case['source_media']['id']])[0]
        key = str(uuid5(NAMESPACE_URL, f"prism:style-plan:{case_id}:{style['id']}:{payload.frame_index}:{frame['sha256']}"))
        now = datetime.now(timezone.utc)
        row = dict(_id=key, case_id=str(case_id), case_title=case['title'], revision=1,
            created_at=now, updated_at=now, frame_index=payload.frame_index, source_frame=frame,
            source_video=source, style_sample_id=style['id'], style_snapshot=style,
            image_prompt=draft_prompt(style), negative_prompt='extra people, missing people, changed framing, recentered composition, extra limbs, collage, triptych, text, watermark',
            reference_mode='source_only', video_prompts=video_drafts(style), selected_frame=None)
        self.collection.update_one({'_id':key},{'$setOnInsert':row},upsert=True)
        return self.get(key)

    def edit(self, plan_id, payload):
        row=self.raw(plan_id)
        updates=payload.model_dump(exclude={'expected_revision'})
        # Old clients/records may still carry a retired model prompt. Do not erase it on UI saves.
        if 'ltx' not in payload.video_prompts.model_fields_set:
            updates['video_prompts']['ltx']=row.get('video_prompts',{}).get('ltx','')
        if any(row[k]!=updates[k] for k in ('image_prompt','negative_prompt','reference_mode')):
            updates['selected_frame']=None
        updates['updated_at']=datetime.now(timezone.utc)
        changed=self.collection.update_one({'_id':row['_id'],'revision':payload.expected_revision},
            {'$set':updates,'$inc':{'revision':1}})
        if changed.matched_count!=1:raise ConfigError('style_plan_revision_conflict',409)
        return self.get(plan_id)

    def generate(self, plan_id, payload, key, configs):
        request_hash=fingerprint(payload.model_dump(mode='json'))
        old=self.db.ai_jobs.find_one({'idempotency_key':key})
        if old:
            context=old.get('request',{}).get('source_context',{})
            if old['type']!='image_generation' or context.get('style_plan_id')!=str(plan_id) or context.get('generation_fingerprint')!=request_hash:
                raise ConfigError('idempotency_conflict',409)
            return ImageJobs(self.db).public(old)
        row=self.raw(plan_id)
        if row['revision']!=payload.expected_revision: raise ConfigError('style_plan_revision_conflict',409)
        config=configs.resolve_image_model(payload.model_config_id)
        if config.get('model')!='qwen-image-2.1' or config.get('provider')!='comfyui':
            raise ConfigError('style_plan_requires_qwen_image21',422)
        refs=[row['source_frame']['id']]
        if row['reference_mode']=='source_and_style':refs.append(row['style_snapshot']['original_media_id'])
        for media_id in refs:self.media.read_verified(media_id)
        width,height=image_size(row['source_frame']['width'],row['source_frame']['height'])
        request=ImageRequest(prompt_mode='raw',name=(row['case_title']+' · '+row['style_snapshot']['name'])[:100],
            prompt=row['image_prompt'],negative_prompt=row['negative_prompt'],reference_media_ids=refs,
            width=width,height=height,seed=payload.seed,batch_size=payload.batch_size,model_config_id=config['_id'],
            source_context={'style_plan_id':row['_id'],'video_case_id':row['case_id'],
                            'style_sample_id':row['style_sample_id'],'plan_revision':str(row['revision']),
                            'generation_fingerprint':request_hash})
        return ImageJobs(self.db).submit_image(request,key,config,self.media)

    def select(self, plan_id, payload):
        row=self.raw(plan_id)
        job=self.db.ai_jobs.find_one({'_id':str(payload.image_job_id),'type':'image_generation',
                                     'request.source_context.style_plan_id':row['_id'],'status':'succeeded'})
        if job is None:raise ConfigError('style_candidate_job_invalid',422)
        context=job['request']['source_context']
        if (job.get('effective_prompt')!=row['image_prompt'] or job.get('negative_prompt')!=row['negative_prompt'] or
                [r['id'] for r in job.get('reference_snapshot',[])] != [row['source_frame']['id']]+(
                    [row['style_snapshot']['original_media_id']] if row['reference_mode']=='source_and_style' else [])):
            raise ConfigError('style_candidate_inputs_changed',409)
        artifact=next((a for a in (job.get('result') or {}).get('artifacts',[]) if a['id']==str(payload.media_id)),None)
        if artifact is None:raise ConfigError('style_candidate_not_found',404)
        self.media.read_verified(artifact['id'],artifact['sha256'])
        selected={'media':artifact,'job_id':job['_id'],'aligned':True,'selected_at':datetime.now(timezone.utc),
                  'image_prompt':job['effective_prompt'],'negative_prompt':job['negative_prompt'],
                  'generated_plan_revision':context.get('plan_revision')}
        changed=self.collection.update_one({'_id':row['_id'],'revision':payload.expected_revision},
            {'$set':{'selected_frame':selected,'updated_at':datetime.now(timezone.utc)},'$inc':{'revision':1},
             '$push':{'selection_history':selected}})
        if changed.matched_count!=1:raise ConfigError('style_plan_revision_conflict',409)
        return self.get(plan_id)

    def generate_video(self, plan_id, payload, key, configs):
        from .style_transfer import StyleJobs, StyleRequest, KIND
        digest=fingerprint(payload.model_dump(mode='json'))
        old=self.db.ai_jobs.find_one({'idempotency_key':key})
        if old:
            context=old.get('request',{}).get('context',{})
            if old['type']!=KIND or context.get('style_plan_id')!=str(plan_id) or context.get('submission_fingerprint')!=digest:
                raise ConfigError('idempotency_conflict',409)
            return StyleJobs(self.db).detail(old['_id'])
        row=self.raw(plan_id)
        if row['revision']!=payload.expected_revision:raise ConfigError('style_plan_revision_conflict',409)
        if not row.get('selected_frame'):raise ConfigError('style_plan_select_frame_first',422)
        if row['frame_index']!=0:raise ConfigError('style_plan_video_requires_first_frame',422)
        request=StyleRequest(name=(row['case_title']+' · '+row['style_snapshot']['name'])[:150],
            source_video_media_id=row['source_video']['id'],stylized_first_frame_media_id=row['selected_frame']['media']['id'],
            first_frame_aligned=True,seed=payload.seed,
            context={'style_plan_id':row['_id'],'video_case_id':row['case_id'],'style_sample_id':row['style_sample_id'],
                     'plan_revision':str(row['revision']),'submission_fingerprint':digest})
        return StyleJobs(self.db).submit_style(request,key,configs,self.media)

    def import_result(self, plan_id, payload):
        row=self.raw(plan_id)
        if row['revision']!=payload.expected_revision:raise ConfigError('style_plan_revision_conflict',409)
        video=self.media.get(str(payload.video_media_id))[0]
        if video['kind']!='video':raise ConfigError('style_result_video_required',422)
        if not row.get('selected_frame'):raise ConfigError('style_plan_select_frame_first',422)
        key=str(uuid5(NAMESPACE_URL,f"prism:style-run:{plan_id}:{row['revision']}:{payload.model}:{video['id']}"))
        digest=fingerprint(payload.model_dump(mode='json'))
        existing=self.runs.find_one({'_id':key})
        if existing and existing.get('import_fingerprint')!=digest:raise ConfigError('style_result_import_conflict',409)
        self.runs.update_one({'_id':key},{'$setOnInsert':dict(plan_id=str(plan_id),case_id=row['case_id'],
            origin='manual_import',model=payload.model,status='succeeded',quality_status=payload.quality_status,
            model_prompt=payload.model_prompt,configuration_notes=payload.configuration_notes,
            source_snapshot=row['source_video'],selected_frame_snapshot=row['selected_frame'],
            plan_revision=row['revision'],import_fingerprint=digest,artifacts=[self.media.public(video)],created_at=datetime.now(timezone.utc))},upsert=True)
        return self.get(plan_id)
