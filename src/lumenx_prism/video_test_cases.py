"""Video experiment inputs and human preparation checks, independent of AI jobs."""
from datetime import datetime, timezone
import hashlib
import math
import re
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field
from .model_configs import ConfigError


class PreparationReview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    segment_checked: bool = False
    reference_checked: bool = False
    intent_checked: bool = False
    notes: str = Field('', max_length=6000)


class CaseEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=180)
    goal: str = Field('', max_length=12000)
    preserve: str = Field('', max_length=12000)
    idv2v_prompt: str = Field('', max_length=30000)
    remake_prompt: str = Field('', max_length=30000)
    ltx_prompt: str = Field('', max_length=30000)
    review: PreparationReview = Field(default_factory=PreparationReview)


class CaseCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=180)
    goal: str = Field('', max_length=12000)
    preserve: str = Field('', max_length=12000)
    original_prompt: str = Field('', max_length=30000)
    source_media_id: UUID
    reference_media_id: UUID | None = None
    suite: Literal['basic', 'extended'] = 'basic'


class CaseReference(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)
    media_id: UUID


class VideoTestCases:
    def __init__(self, database):
        self.collection = database['video_test_cases']

    def indexes(self):
        self.collection.create_index([('project', 1), ('suite', 1), ('sort_order', 1)])
        self.collection.create_index('source_sha256')

    def public(self, row):
        result = {'id': row['_id'], **{k: v for k, v in row.items() if k not in ('_id', 'review_history')}}
        gaps = []
        if row.get('suite') == 'showcase':
            gaps.append('这是并排展示素材，需要独立原片及对应风格首帧。')
        else:
            if not row.get('source_media'):
                gaps.append('缺少可播放的独立原片。')
            if not any(r.get('role') == 'first_frame' for r in row.get('references', [])):
                gaps.append('缺少与片段起点对应的风格首帧。')
            if not row.get('goal', '').strip():
                gaps.append('需要明确允许修改的内容。')
            if not row.get('preserve', '').strip():
                gaps.append('需要明确必须保留的内容。')
            for name, label in [('idv2v', 'ID-V2V'), ('remake', 'Remake')]:
                if not row.get('prompts', {}).get(name, '').strip():
                    gaps.append(f'{label}实际提示词尚未准备。')
        review = row.get('review') or {}
        checks = [('segment_checked', '片段边界与内容'), ('reference_checked', '参考帧与目标外观'),
                  ('intent_checked', '修改目标、保留项及各模型提示词')]
        pending = [label for key, label in checks if not review.get(key)]
        result.update(data_gaps=gaps, pending_checks=pending,
                      preparation_status='needs_data' if gaps else ('needs_review' if pending else 'ready'),
                      review_count=len(row.get('review_history', [])))
        source = row.get('source_media') or {}
        count, fps = source.get('frame_count'), source.get('fps')
        remake = '需要独立源片；按当前工作流适配24fps及17n+5窗口（90～345帧）。'
        if fps == '24/1' and count:
            padded = 90 + 17 * math.ceil(max(0, count - 90) / 17)
            remake = (f'24fps；建议补至{padded}计算帧，输出裁回{count}帧。' if padded <= 345 else
                      '超过当前345帧窗口，需另行分窗并检查衔接。')
        elif source:
            remake = '先明确重采样到24fps的方案，再计算17n+5窗口（90～345帧）；不将重复帧当作新增运动。'
        result['model_preparation'] = [
            {'model': 'TeleStyle Video', 'instructions': '使用源片与风格首帧、固定文本嵌入；记录社区节点内部补帧并裁回。'},
            {'model': 'Viggle Remake', 'instructions': remake},
            {'model': 'ID-V2V', 'instructions': '准备人物控制；复用已验证的81帧重叠窗口编排，逐镜头重置参考；81帧不是模型绝对上限。'}]
        # New input workflow follows per-style selections, independently of legacy checks.
        plans = list(self.collection.database.video_test_style_plans.find({'case_id': row['_id']}))
        selected = [p for p in plans if p.get('selected_frame') and
                    p.get('source_video', {}).get('id') == source.get('id')]
        state = ('needs_source' if not source or row.get('suite') == 'showcase' else
                 'needs_style' if not plans else 'ready' if selected else 'needs_frame')
        result.update(input_status=state, style_plan_count=len(plans), selected_plan_count=len(selected))
        return result

    def list(self, *, project=None, suite=None, q='', status=None, input_status=None, limit=50, offset=0):
        query = {}
        if project: query['project'] = project
        if suite: query['suite'] = suite
        if q:
            query['$or'] = [{key: {'$regex': re.escape(q), '$options': 'i'}}
                            for key in ('title', 'key', 'category', 'goal', 'original_prompt')]
        # This fixture catalog is deliberately bounded; derived readiness uses the same rules as detail.
        docs = [self.public(r) for r in self.collection.find(query).sort([('sort_order', 1), ('_id', 1)])]
        if status: docs = [r for r in docs if r['preparation_status'] == status]
        if input_status: docs = [r for r in docs if r['input_status'] == input_status]
        counts = {key: sum(r['preparation_status'] == key for r in docs)
                  for key in ('needs_data', 'needs_review', 'ready')}
        input_counts = {k: sum(r['input_status'] == k for r in docs)
                        for k in ('needs_source', 'needs_style', 'needs_frame', 'ready')}
        return {'items': docs[offset:offset + limit], 'total': len(docs), 'counts': counts, 'input_counts': input_counts,
                'unique_sources': len({r['source_sha256'] for r in docs if r.get('source_sha256')}),
                'has_more': len(docs) > offset + limit, 'limit': limit, 'offset': offset}

    def get(self, case_id):
        row = self.collection.find_one({'_id': case_id})
        if row is None: raise ConfigError('video_test_case_not_found', 404)
        return self.public(row)

    def seed(self, key, **content):
        case_id = str(uuid5(NAMESPACE_URL, 'prism:video-test-case:' + key))
        now = datetime.now(timezone.utc)
        row = dict(_id=case_id, key=key, schema_version=1, revision=1, created_at=now,
                   updated_at=now, review=PreparationReview().model_dump(), **content)
        self.collection.update_one({'_id': case_id}, {'$setOnInsert': row}, upsert=True)
        return self.get(case_id)

    def create(self, payload, media):
        source = media.get(str(payload.source_media_id))[0]
        if source['kind'] != 'video': raise ConfigError('video_test_source_invalid', 422)
        refs = []
        if payload.reference_media_id:
            ref = media.get(str(payload.reference_media_id))[0]
            if ref['kind'] != 'image': raise ConfigError('video_test_reference_invalid', 422)
            refs = [{'label': '风格化首帧（待检查）', 'role': 'first_frame', 'media': media.public(ref)}]
        from .video_frames import extract_frame, FrameRequest
        first = extract_frame(media, FrameRequest(video_media_id=source['id'], frame_index=0))
        return self.seed('manual:' + str(uuid4()), title=payload.title, project='manual', category='restylization',
                         suite=payload.suite, sort_order=900,
                         source_media=media.public(source) | {'frame_count': source.get('frame_count')},
                         source_sha256=source['sha256'], references=refs, demonstrations=[],
                         first_frame=first, goal=payload.goal, preserve=payload.preserve,
                         original_prompt=payload.original_prompt,
                         original_prompt_sha256=hashlib.sha256(payload.original_prompt.encode()).hexdigest(),
                         prompts={'idv2v': payload.original_prompt, 'remake': '', 'ltx': ''},
                         provenance={'type': 'manual_upload'}, notes=[])

    def edit(self, case_id, payload):
        now = datetime.now(timezone.utc)
        values = {'title': payload.title, 'goal': payload.goal, 'preserve': payload.preserve,
                  'prompts': {'idv2v': payload.idv2v_prompt, 'remake': payload.remake_prompt, 'ltx': payload.ltx_prompt},
                  'review': payload.review.model_dump(), 'updated_at': now}
        result = self.collection.update_one({'_id': case_id, 'revision': payload.expected_revision},
                    {'$set': values, '$inc': {'revision': 1},
                     '$push': {'review_history': {'at': now, 'revision': payload.expected_revision + 1,
                                                  'changes': values}}})
        if result.matched_count != 1:
            self.get(case_id)
            raise ConfigError('video_test_case_revision_conflict', 409)
        return self.get(case_id)

    def attach_reference(self, case_id, payload, media):
        ref = media.get(str(payload.media_id))[0]
        if ref['kind'] != 'image': raise ConfigError('video_test_reference_invalid', 422)
        row = self.get(case_id)
        references = [r for r in row.get('references', []) if r.get('role') != 'first_frame']
        references.insert(0, {'label': '补充风格首帧（待检查）', 'role': 'first_frame', 'media': media.public(ref)})
        result = self.collection.update_one({'_id': case_id, 'revision': payload.expected_revision},
                    {'$set': {'references': references, 'review.reference_checked': False,
                              'review.intent_checked': False, 'updated_at': datetime.now(timezone.utc)},
                     '$inc': {'revision': 1},
                     '$push': {'review_history': {'action': 'replace_first_frame',
                                                  'previous_references': row.get('references', []),
                                                  'media_id': str(payload.media_id)}}})
        if result.matched_count != 1: raise ConfigError('video_test_case_revision_conflict', 409)
        return self.get(case_id)
