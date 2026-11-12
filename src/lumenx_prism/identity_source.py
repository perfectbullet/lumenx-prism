"""Optional, server-verified provenance for detection and calibration inputs."""
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .model_configs import ConfigError


class CropBox(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class IdentitySource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    origin: Literal['upload', 'h3'] = 'upload'
    h3_job_id: UUID | None = None
    input_revision: int | None = Field(default=None, ge=1)
    reference_media_ids: list[UUID] = Field(default_factory=list, max_length=9)
    original_reference_media_id: UUID | None = None
    picture_number: int | None = Field(default=None, ge=1, le=9)
    character_name: str = Field(default='', max_length=100)
    crop_box: CropBox | None = None

    @model_validator(mode='after')
    def complete(self):
        if self.origin == 'h3' and (not self.h3_job_id or not self.input_revision):
            raise ValueError('H3 source requires task and version')
        if self.origin == 'upload' and (self.h3_job_id or self.input_revision or self.picture_number):
            raise ValueError('Manual source cannot claim H3 provenance')
        if self.crop_box and not self.original_reference_media_id:
            raise ValueError('Crop requires original image')
        return self


def validate_identity_source(db, payload, media):
    source = payload.source
    if not source:
        return
    if source.origin == 'h3':
        from .h3_versions import versions
        row = db.ai_jobs.find_one({'_id': str(source.h3_job_id), 'type': 'video_generation',
                                  'request.engine': 'standalone', 'request.mode': 'ref2va'})
        if not row:
            raise ConfigError('identity_source_mismatch', 422)
        version = next((item for item in versions(db, source.h3_job_id)['items'] if item['version'] == source.input_revision), None)
        if (not version or str(payload.video_media_id) not in [a['id'] for a in (version.get('result') or {}).get('artifacts', [])]
                or [str(id) for id in source.reference_media_ids] != version['request'].get('reference_media_ids', [])):
            raise ConfigError('identity_source_mismatch', 422)
        if source.picture_number and (source.picture_number > len(source.reference_media_ids)
                or source.original_reference_media_id != source.reference_media_ids[source.picture_number - 1]):
            raise ConfigError('identity_source_mismatch', 422)
    if source.original_reference_media_id:
        original = media.snapshot([source.original_reference_media_id])[0]
        if original['kind'] != 'image':
            raise ConfigError('image_reference_required', 422)
        media.read_verified(original['id'], original['sha256'])
        box = source.crop_box
        if box and (box.x + box.width > original['width'] + .01 or box.y + box.height > original['height'] + .01):
            raise ConfigError('identity_crop_invalid', 422)
