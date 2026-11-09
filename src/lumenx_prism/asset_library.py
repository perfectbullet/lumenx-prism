"""Work-owned asset imports over the existing asset/variant/media collections.

Uploaded files and generated candidates share references. Binding never rewrites a
file or a generation job; optimistic revisions protect deliberate selections.
"""
import hashlib
import re
import unicodedata
from pymongo.errors import DuplicateKeyError
from typing import Literal
from uuid import UUID
from pydantic import Field
from .works import Strict, Works
from .work_assets import WorkAssets, stable
from .jobs import utcnow
from .model_configs import ConfigError


class AssetCreate(Strict):
    kind: Literal['character', 'scene', 'prop']
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=5000)
    asset_id: UUID | None = None
    variant_name: str = Field(default='默认外观', min_length=1, max_length=150)
    identity_traits: list[str] = Field(default_factory=list, max_length=20)
    costume: str = Field(default='', max_length=1500)
    tags: list[str] = Field(default_factory=list, max_length=20)
    source_label: str = Field(default='', max_length=300)


class AssetEdit(Strict):
    revision: int = Field(ge=1)
    description: str = Field(default='', max_length=5000)
    variant_name: str = Field(min_length=1, max_length=150)
    identity_traits: list[str] = Field(default_factory=list, max_length=20)
    costume: str = Field(default='', max_length=1500)
    tags: list[str] = Field(default_factory=list, max_length=20)


class ReferenceImport(Strict):
    revision: int = Field(ge=1)
    media_id: UUID
    role: Literal['identity', 'costume', 'scene_view', 'prop_detail', 'audio', 'video', 'other'] = 'identity'
    label: str = Field(default='', max_length=150)
    source_label: str = Field(default='', max_length=300)
    select: bool = False


class ReferenceSelect(Strict):
    revision: int = Field(ge=1)
    media_id: UUID


class AssetLibrary:
    def __init__(self, db, media):
        self.db, self.media = db, media
        self.store = WorkAssets(db)

    def row(self, work_id, variant_id):
        Works(self.db).get(work_id)
        row = self.store.variants.find_one({'_id': str(variant_id), 'work_id': str(work_id)})
        if not row:
            raise ConfigError('work_asset_not_found', 404)
        return row

    def list(self, work_id, *, kind=None, q='', limit=24, offset=0, grouped=False):
        Works(self.db).get(work_id)
        query = {'work_id': str(work_id)}
        if kind:
            query['kind'] = kind
        if q.strip():
            regex = {'$regex': re.escape(q.strip()), '$options': 'i'}
            query['$or'] = [{field: regex} for field in ('name', 'variant_name', 'description', 'tags')]
        if grouped:
            # Group BEFORE pagination, so a costume cannot reappear as another person
            # on the next page. Searches find identities; all their views stay reachable.
            pipeline = [{'$match': query}, {'$sort': {'kind':1, 'name':1, 'created_at':1, '_id':1}},
                {'$group': {'_id': {'$ifNull':['$asset_id','$_id']}, 'name':{'$first':'$name'}, 'kind':{'$first':'$kind'}}},
                {'$sort': {'kind':1, 'name':1, '_id':1}}, {'$facet': {
                    'page':[{'$skip':offset},{'$limit':limit}], 'count':[{'$count':'total'}]}}]
            result = list(self.store.variants.aggregate(pipeline))[0]
            total = result['count'][0]['total'] if result['count'] else 0
            items = []
            for identity in result['page']:
                variants = list(self.store.variants.find({'work_id':str(work_id), '$or':[
                    {'asset_id':identity['_id']}, {'_id':identity['_id']}]}).sort([('created_at',1),('_id',1)]))
                representative = next((v for v in variants if v.get('selected')), variants[0])
                item = self.store.public(representative)
                item.update(variants=[self.store.public(v) for v in variants], variant_count=len(variants))
                items.append(item)
            return {'items':items, 'total':total, 'has_more':offset+limit<total, 'grouped':True}
        total = self.store.variants.count_documents(query)
        rows = self.store.variants.find(query).sort([('kind', 1), ('name', 1), ('created_at', 1), ('_id', 1)]).skip(offset).limit(limit)
        return {'items': [self.store.public(r) for r in rows], 'total': total, 'has_more': offset + limit < total}

    @staticmethod
    def name_key(value):
        return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()

    def _identity_name_available(self, work_id, kind, name, asset_id):
        key = self.name_key(name)
        for asset in self.store.assets.find({'work_id':str(work_id), 'kind':kind}):
            if asset['_id'] != asset_id and self.name_key(asset['name']) == key:
                raise ConfigError('asset_name_exists',409)

    def _variant_name_available(self, row, name, exclude=None):
        for other in self.store.variants.find({'work_id':row['work_id'], 'asset_id':row['asset_id']}):
            if other['_id'] != exclude and self.name_key(other['variant_name']) == self.name_key(name):
                raise ConfigError('asset_variant_name_exists',409)

    def _name_indexes(self):
        # Partial indexes protect concurrent NEW manual imports. Existing AI catalogs
        # retain their identity IDs and are checked above, without rewriting history.
        self.store.assets.create_index([('work_id',1),('kind',1),('library_name_key',1)],
            unique=True, partialFilterExpression={'library_name_key':{'$type':'string'}}, name='library_identity_name')
        self.store.variants.create_index([('work_id',1),('asset_id',1),('library_variant_key',1)],
            unique=True, partialFilterExpression={'library_variant_key':{'$type':'string'}}, name='library_variant_name')

    def create(self, work_id, payload, key):
        Works(self.db).get(work_id)
        fingerprint = hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
        variant_id = stable('asset-library:' + str(work_id) + ':' + key)
        old = self.store.variants.find_one({'_id': variant_id})
        if old:
            if old.get('import_fingerprint') != fingerprint:
                raise ConfigError('idempotency_conflict', 409)
            return self.store.public(old)
        asset_id = str(payload.asset_id) if payload.asset_id else stable(variant_id + ':identity')
        self._name_indexes()
        self._variant_name_available({'work_id':str(work_id),'asset_id':asset_id},payload.variant_name)
        if payload.asset_id:
            asset = self.store.assets.find_one({'_id': asset_id, 'work_id': str(work_id), 'kind': payload.kind})
            if not asset or asset['name'] != payload.name:
                raise ConfigError('asset_identity_mismatch', 422)
        else:
            self._identity_name_available(work_id,payload.kind,payload.name,asset_id)
            try:
                self.store.assets.update_one({'_id': asset_id}, {'$setOnInsert': {
                    'work_id': str(work_id), 'kind': payload.kind, 'name': payload.name,
                    'library_name_key':self.name_key(payload.name),
                    'aliases': [payload.name], 'created_at': utcnow(), 'source': 'asset_library'}}, upsert=True)
            except DuplicateKeyError:
                raise ConfigError('asset_name_exists',409) from None
        row = {'_id': variant_id, 'work_id': str(work_id), 'asset_id': asset_id,
               **payload.model_dump(mode='json', exclude={'asset_id'}), 'aliases': [],
               'appearances': [], 'sources': [], 'selected': None, 'active_batch': None,
               'revision': 1, 'media_references': [], 'selection_history': [],
               'created_at': utcnow(), 'import_fingerprint': fingerprint,
               'library_variant_key':self.name_key(payload.variant_name)}
        try:
            self.store.variants.update_one({'_id': variant_id}, {'$setOnInsert': row}, upsert=True)
        except DuplicateKeyError:
            raise ConfigError('asset_variant_name_exists',409) from None
        saved = self.store.variants.find_one({'_id': variant_id})
        if saved.get('import_fingerprint') != fingerprint:
            raise ConfigError('idempotency_conflict', 409)
        return self.store.public(saved)

    def edit(self, work_id, variant_id, payload):
        row=self.row(work_id, variant_id)
        self._variant_name_available(row,payload.variant_name,exclude=str(variant_id))
        self._name_indexes()
        try:
            self._update(variant_id, payload.revision, {
                '$set': {**payload.model_dump(exclude={'revision'}), 'library_variant_key':self.name_key(payload.variant_name), 'updated_at': utcnow()}})
        except DuplicateKeyError:
            raise ConfigError('asset_variant_name_exists',409) from None
        return self.store.public(self.row(work_id, variant_id))

    def _update(self, variant_id, revision, update):
        update['$inc'] = {'revision': 1}
        if not self.store.variants.update_one({'_id': str(variant_id), 'revision': revision}, update).matched_count:
            raise ConfigError('asset_revision_conflict', 409)

    def detail(self, work_id, variant_id):
        row = self.row(work_id, variant_id)
        refs = list(row.get('media_references', []))
        known = {r['media']['id'] for r in refs}
        selected = row.get('selected')
        # Older successful image jobs remain visible without copying their records.
        jobs = self.db.ai_jobs.find({'type': 'image_generation', 'status': 'succeeded',
            'request.source_context.work_id': str(work_id),
            'request.source_context.variant_id': str(variant_id)}).sort('created_at', -1).limit(100)
        for job in jobs:
            for artifact in (job.get('result') or {}).get('artifacts', []):
                if artifact['id'] not in known:
                    refs.append({'id': stable(str(variant_id)+':'+artifact['id']), 'media': artifact,
                                 'role': 'identity' if row['kind'] == 'character' else 'scene_view' if row['kind'] == 'scene' else 'prop_detail',
                                 'label': '生成候选', 'source_label': '图像制作台',
                                 'source_job_id': job['_id'], 'source': 'generation', 'created_at': job['created_at']})
                    known.add(artifact['id'])
        if selected and selected['media']['id'] not in known:
            refs.append({'id': stable(str(variant_id)+':selected'), 'media': selected['media'],
                         'role': 'other', 'label': '已有选图', 'source_job_id': selected.get('job_id')})
        return {'variant': self.store.public(row), 'references': refs,
                'selection_history': row.get('selection_history', []),
                'generation_input': self.generation_input(row),
                'variants': [{'id':v['_id'],'variant_name':v.get('variant_name','默认外观')} for v in self.store.variants.find(
                    {'work_id':str(work_id),'asset_id':row.get('asset_id')}).sort([('created_at',1),('_id',1)])]}

    def generation_input(self, row):
        """Prefer the selected file's actual raw generation, including imported copies.

        SHA-256 matches identify bytes, not names or a guessed character identity.
        The returned prompt is a starting point only; it does not resubmit the old
        job or copy its model routing into a new generation request.
        """
        selected = (row.get('selected') or {}).get('media', {})
        base = {'type': 'image_generation', 'status': 'succeeded', 'request.prompt_mode': 'raw'}
        job = None
        if selected.get('sha256'):
            job = self.db.ai_jobs.find_one({**base, 'result.artifacts.sha256': selected['sha256']}, sort=[('created_at', -1)])
        if not job:
            job = self.db.ai_jobs.find_one({**base, 'request.source_context.work_id': row['work_id'],
                'request.source_context.variant_id': row['_id']}, sort=[('created_at', -1)])
        request = (job or {}).get('request', {})
        return {'name': (row['name']+' · '+row.get('variant_name','默认外观'))[:100],
                'prompt': request.get('prompt') or row.get('description',''),
                'negative_prompt': request.get('negative_prompt',''),
                'width': request.get('width',1344), 'height': request.get('height',768),
                'seed': request.get('seed',0), 'batch_size': 4,
                'source_job_id': job['_id'] if job else None,
                'source_kind': 'original_prompt' if job else 'asset_description',
                'source_context': {'work_id':row['work_id'], 'asset_id':row['asset_id'], 'variant_id':row['_id']}}

    def attach(self, work_id, variant_id, payload):
        row = self.row(work_id, variant_id)
        record, _ = self.media.get(str(payload.media_id))
        self.media.read_verified(str(payload.media_id), record['sha256'])
        kind = record['kind']
        if payload.role == 'audio' and kind != 'audio' or payload.role == 'video' and kind != 'video':
            raise ConfigError('asset_reference_kind_mismatch', 422)
        if payload.role in ('identity', 'costume', 'scene_view', 'prop_detail') and kind != 'image':
            raise ConfigError('asset_reference_kind_mismatch', 422)
        if payload.select and kind != 'image':
            raise ConfigError('asset_primary_image_required', 422)
        references = row.get('media_references', [])
        ref_id = stable(str(variant_id)+':media:'+str(payload.media_id)+':'+payload.role)
        old = next((r for r in references if r['id'] == ref_id), None)
        # A repeated upload/bind after a timeout must not undo a later selection.
        if old:
            if old['label'] != payload.label or old.get('source_label', '') != payload.source_label:
                raise ConfigError('asset_reference_conflict', 409)
            return self.store.public(row)
        if len(references) >= 200:
            raise ConfigError('asset_reference_limit', 422)
        ref = {'id': ref_id, 'media': self.media.public(record), 'role': payload.role,
               'label': payload.label, 'source_label': payload.source_label,
               'source_job_id': record.get('job_id'), 'source': 'import', 'created_at': utcnow()}
        update = {'$push': {'media_references': ref}, '$set': {'updated_at': utcnow()}}
        if payload.select:
            update['$set']['selected'] = self._selected(ref)
            update['$push']['selection_history'] = {'$each': [self._event(row, ref)], '$slice': -100}
        self._update(variant_id, payload.revision, update)
        return self.store.public(self.row(work_id, variant_id))

    @staticmethod
    def _selected(ref):
        return {'job_id': ref.get('source_job_id') if ref.get('source') == 'generation' else None,
                'source_job_id': ref.get('source_job_id'), 'media': ref['media'], 'automatic': False,
                'reference_id': ref['id'], 'source': 'asset_library'}

    @staticmethod
    def _event(row, ref):
        return {'at': utcnow(), 'previous_media_id': (row.get('selected') or {}).get('media', {}).get('id'),
                'media_id': ref['media']['id'], 'revision': row['revision'] + 1}

    def select(self, work_id, variant_id, payload):
        row = self.row(work_id, variant_id)
        refs = self.detail(work_id, variant_id)['references']
        ref = next((r for r in refs if r['media']['id'] == str(payload.media_id)), None)
        if not ref:
            raise ConfigError('asset_candidate_invalid', 422)
        record, _ = self.media.get(str(payload.media_id))
        self.media.read_verified(str(payload.media_id), record['sha256'])
        if record['kind'] != 'image':
            raise ConfigError('asset_primary_image_required', 422)
        self._update(variant_id, payload.revision, {'$set': {'selected': self._selected(ref), 'updated_at': utcnow()},
            '$push': {'selection_history': {'$each': [self._event(row, ref)], '$slice': -100}}})
        return self.store.public(self.row(work_id, variant_id))
