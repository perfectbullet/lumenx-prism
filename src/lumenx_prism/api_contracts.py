"""Typed public contracts for the video-style API; preserve existing extra fields."""
from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse
from .image_schemas import ImageRequest
from .style_transfer import StyleRequest
from .video_composition import CompositionRequest
from .video_split import VideoToolRequest

class Public(BaseModel):
    # Existing metadata remains visible. Optional fields are not injected into old responses.
    model_config = ConfigDict(extra='allow')

class MediaResource(Public):
    id: str
    kind: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    created_at: datetime | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    fps: str | None = None
    frame_count: int | None = None
    has_audio: bool | None = None
    audio_channels: int | None = None
    role: str | None = None
    download_url: str | None = None
    job_id: str | None = None
    source_video_media_id: str | None = None
    source_sha256: str | None = None

class ExtractedFrame(MediaResource):
    video_media_id: str
    frame_index: int
    timestamp_seconds: float

class VideoInfo(Public):
    id: str
    sha256: str
    width: int
    height: int
    fps: str
    frame_count: int
    frame_times: list[float]
    duration_seconds: float
    time_base: str
    first_pts: float
    has_audio: bool
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    download_url: str

class Segment(Public):
    index: int
    start_frame: int = Field(description='Inclusive decoded frame ordinal, starting at 0')
    end_frame: int = Field(description='Exclusive decoded frame ordinal')
    frame_count: int
    start_seconds: float
    end_seconds: float
    duration_seconds: float

class ClipArtifact(MediaResource):
    clip: Segment

class Thumbnail(Public):
    frame_index: int
    timestamp_seconds: float
    download_url: str

class ThumbnailsResponse(Public):
    frames: list[Thumbnail]
    frame_index: int | None = None

class VideoListItem(Public):
    id: str
    title: str
    source: str
    job_id: str | None = None
    created_at: datetime | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    fps: str | None = None
    has_audio: bool | None = None

class VideoListResponse(Public):
    items: list[VideoListItem]
    total: int
    has_more: bool

class JobResult(Public):
    artifacts: list[MediaResource] | None = None
    review_required: bool | None = None
    report: dict[str, Any] | None = None
    quality_status: str | None = None

class Execution(Public):
    state: str | None = None
    prompt_id: str | None = None
    submission_id: str | None = None

class JobResponse(Public):
    id: str
    status: Literal['queued','running','succeeded','failed','cancelled']
    type: str | None = None
    phase: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | float | None = None
    request: dict[str, Any] | None = None
    result: JobResult | None = None
    error_code: str | None = None
    error_context: dict[str, Any] | None = None
    reference_snapshot: list[MediaResource] | None = None
    workflow_snapshot: dict[str, Any] | None = None

class ImageJobResponse(JobResponse):
    request: ImageRequest | None = None
    effective_prompt: str | None = None
    negative_prompt: str | None = None

class StyleJobResponse(JobResponse):
    request: StyleRequest | None = None
    source_spec: dict[str, Any] | None = None
    effective_parameters: dict[str, Any] | None = None
    resource_usage: dict[str, Any] | None = None
    execution: Execution | None = None
    quality_status: Literal['pending_review','accepted','rejected'] | None = None
    review_notes: str | None = None
    retryable: bool | None = None

class CompositionJobResponse(JobResponse):
    request: CompositionRequest | None = None
    name: str | None = None
    input_snapshot: list[MediaResource] | None = None
    fingerprint: str | None = None

class VideoToolResult(Public):
    video: VideoInfo
    cuts: list[int] | None = None
    proposed_cuts: list[int] | None = None
    filtered_cuts: list[int] | None = None
    segments: list[Segment] | None = None
    artifacts: list[ClipArtifact] | None = None
    archive: MediaResource | None = None
    threshold: float | None = None
    min_segment_seconds: float | None = None

class VideoToolJobResponse(JobResponse):
    request: VideoToolRequest | None = None
    result: VideoToolResult | None = None
    source_sha256: str | None = None
    fingerprint: str | None = None

class JobListResponse(Public):
    items: list[JobResponse]
    total: int
    has_more: bool

class StyleJobListResponse(JobListResponse):
    items: list[StyleJobResponse]

class Profile(Public):
    id: str
    name: str
    status: str
    model_config_id: str
    model_revision: int
    workflow: dict[str, Any]
    width: int
    height: int
    fps: str
    min_frames: int
    max_frames: int
    parameters: dict[str, Any]
    requires_aligned_first_frame: bool
    notes: str | None = None

class ProfilesResponse(Public):
    items: list[Profile]

class RuntimeResponse(Public):
    profile: str
    resource_group: str
    circuit_open: bool
    reason: str | None = None
    job_id: str | None = None

class ResetResponse(Public):
    status: Literal['reset']
    note: str

class StyleSample(Public):
    id: str
    name: str
    description: str | None = None
    category: str | None = None
    category_name: str | None = None
    edit_style_prompt: str | None = None
    original_media_id: str | None = None
    preview_media_id: str | None = None
    video_validation: str | None = None

class ModelChoice(Public):
    id: str
    name: str

class LibraryResponse(Public):
    items: list[StyleSample]
    qwen_models: list[ModelChoice]
    default_image_model_id: str | None = None

class SelectedFrame(Public):
    media: MediaResource
    job_id: str
    aligned: bool
    selected_at: datetime
    image_prompt: str
    negative_prompt: str
    generated_plan_revision: str | int | None = None

class PlanImageRun(Public):
    id: str
    status: str
    artifacts: list[MediaResource]
    error_code: str | None = None
    created_at: datetime | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    seed: int | None = None
    model: str | None = None
    plan_revision: str | int | None = None

class PlanVideoRun(Public):
    id: str
    model: str
    origin: str
    status: str
    quality_status: str
    artifacts: list[MediaResource]
    error_code: str | None = None

class StylePlanResponse(Public):
    id: str
    case_id: str
    case_title: str
    revision: int
    frame_index: int
    source_video: MediaResource
    source_frame: MediaResource
    style_sample_id: str
    style_snapshot: StyleSample
    image_prompt: str
    negative_prompt: str
    reference_mode: Literal['source_only','source_and_style']
    video_prompts: dict[str, str]
    selected_frame: SelectedFrame | None
    image_jobs: list[PlanImageRun]
    video_runs: list[PlanVideoRun]

class StylePlanListResponse(Public):
    items: list[StylePlanResponse]

class CaseResponse(Public):
    id: str
    title: str
    revision: int
    suite: str
    project: str
    source_media: MediaResource | None = None
    first_frame: MediaResource | None = None
    preparation_status: Literal['needs_data','needs_review','ready']
    data_gaps: list[str]
    pending_checks: list[str]

class CaseListResponse(Public):
    items: list[CaseResponse]
    total: int
    has_more: bool
    unique_sources: int
    counts: dict[str, int]

class BusinessErrorDetail(Public):
    code: str
    context: Any = None

class BusinessErrorResponse(BaseModel):
    detail: BusinessErrorDetail

class ValidationIssue(Public):
    loc: list[str | int]
    msg: str
    type: str

class InputErrorResponse(BaseModel):
    detail: BusinessErrorDetail | list[ValidationIssue]

# Stable URLs and operation IDs are retained; only schemas/documentation are added.
ROUTES = {
 ('POST','/v1/media'):(MediaResource,'素材与下载','上传参考图片'),
 ('GET','/v1/media/{media_id}/download'):(None,'素材与下载','下载图片、视频、归档或报告'),
 ('GET','/v1/jobs/{job_id}'):(JobResponse,'首帧图片生成','查询图片等通用任务'),
 ('POST','/v1/images/generate/jobs'):(ImageJobResponse,'首帧图片生成','提交异步图片生成任务'),
 ('POST','/v1/video-frames/media'):(MediaResource,'视频抽帧与切分','上传原视频'),
 ('POST','/v1/video-frames/extract'):(ExtractedFrame,'视频抽帧与切分','抽取原尺寸视频帧'),
 ('GET','/v1/video-tools/videos'):(VideoListResponse,'视频抽帧与切分','检索已有视频'),
 ('POST','/v1/video-tools/jobs'):(VideoToolJobResponse,'视频抽帧与切分','提交解析、检测或切片导出任务'),
 ('GET','/v1/video-tools/jobs/{job_id}'):(VideoToolJobResponse,'视频抽帧与切分','查询CPU视频工具任务'),
 ('POST','/v1/video-tools/context'):(ThumbnailsResponse,'视频抽帧与切分','查看切点附近连续帧'),
 ('POST','/v1/video-tools/previews'):(ThumbnailsResponse,'视频抽帧与切分','查看指定帧缩略图'),
 ('GET','/v1/style-transfer/profiles'):(ProfilesResponse,'TeleStyle风格迁移','查询可用推理档位'),
 ('POST','/v1/style-transfer/media'):(MediaResource,'TeleStyle风格迁移','上传并校验推理视频或首帧'),
 ('POST','/v1/style-transfer/jobs'):(StyleJobResponse,'TeleStyle风格迁移','提交单镜头风格迁移'),
 ('GET','/v1/style-transfer/jobs'):(StyleJobListResponse,'TeleStyle风格迁移','列出风格迁移任务'),
 ('GET','/v1/style-transfer/jobs/{job_id}'):(StyleJobResponse,'TeleStyle风格迁移','查询风格迁移任务与产物'),
 ('PUT','/v1/style-transfer/jobs/{job_id}/review'):(StyleJobResponse,'TeleStyle风格迁移','保存人工效果评审'),
 ('POST','/v1/style-transfer/jobs/{job_id}/recover'):(StyleJobResponse,'TeleStyle风格迁移','恢复原执行查询或结果下载'),
 ('GET','/v1/style-transfer/runtime'):(RuntimeResponse,'TeleStyle风格迁移','查询GPU资源组熔断状态'),
 ('POST','/v1/style-transfer/runtime/reset'):(ResetResponse,'TeleStyle风格迁移','空闲时恢复资源组准入'),
 ('POST','/v1/video-compositions/jobs'):(CompositionJobResponse,'CPU视频合成','提交有序视频合成任务'),
 ('GET','/v1/video-compositions/jobs/{job_id}'):(CompositionJobResponse,'CPU视频合成','查询视频合成任务与报告'),
 ('GET','/v1/video-style-library'):(LibraryResponse,'研发风格方案','查询风格样例与可用图片模型'),
 ('GET','/v1/video-test-cases'):(CaseListResponse,'研发风格方案','列出测试用例及准备情况'),
 ('POST','/v1/video-test-cases'):(CaseResponse,'研发风格方案','创建测试用例'),
 ('GET','/v1/video-test-cases/{case_id}'):(CaseResponse,'研发风格方案','读取测试用例'),
 ('PUT','/v1/video-test-cases/{case_id}'):(CaseResponse,'研发风格方案','修订测试用例'),
 ('POST','/v1/video-test-cases/{case_id}/reference'):(CaseResponse,'研发风格方案','补充测试用例风格首帧'),
 ('GET','/v1/video-test-cases/{case_id}/style-plans'):(StylePlanListResponse,'研发风格方案','列出用例的风格方案'),
 ('POST','/v1/video-test-cases/{case_id}/style-plans'):(StylePlanResponse,'研发风格方案','创建风格方案草稿'),
 ('GET','/v1/video-style-plans/{plan_id}'):(StylePlanResponse,'研发风格方案','读取风格方案与执行记录'),
 ('PUT','/v1/video-style-plans/{plan_id}'):(StylePlanResponse,'研发风格方案','修订首帧制图条件'),
 ('POST','/v1/video-style-plans/{plan_id}/images'):(ImageJobResponse,'研发风格方案','提交方案首帧候选图生成'),
 ('PUT','/v1/video-style-plans/{plan_id}/selection'):(StylePlanResponse,'研发风格方案','人工确认方案候选首帧'),
 ('POST','/v1/video-style-plans/{plan_id}/video'):(StyleJobResponse,'研发风格方案','使用已选首帧提交风格视频'),
 ('POST','/v1/video-style-plans/{plan_id}/results'):(StylePlanResponse,'研发风格方案','导入其他模型对照结果'),
}

ASYNC = {
 ('POST','/v1/images/generate/jobs'), ('POST','/v1/video-tools/jobs'),
 ('POST','/v1/style-transfer/jobs'), ('POST','/v1/video-compositions/jobs'),
 ('POST','/v1/video-style-plans/{plan_id}/images'), ('POST','/v1/video-style-plans/{plan_id}/video'),
}


def contract(method: str, path: str):
    model,tag,summary=ROUTES[(method,path)]
    responses={
        401:{'model':BusinessErrorResponse,'description':'服务鉴权失败'},
        404:{'model':BusinessErrorResponse,'description':'任务、媒体或其他资源不存在'},
        422:{'model':InputErrorResponse,'description':'字段校验失败或素材/规格不支持',
             'content':{'application/json':{'examples':{
                 'business':{'value':{'detail':{'code':'input_spec_invalid'}}},
                 'validation':{'value':{'detail':[{'loc':['body','field'],'msg':'Field required','type':'missing'}]}}
             }}}},
        503:{'model':BusinessErrorResponse,'description':'存储、服务或模型配置暂不可用'},
    }
    if method in ('POST','PUT'):
        responses[409]={'model':BusinessErrorResponse,'description':'幂等键、输入版本、执行或资源状态冲突',
                        'content':{'application/json':{'example':{'detail':{'code':'idempotency_conflict'}}}}}
    if method=='POST' and (path.endswith('/media') or path=='/v1/media'):
        responses[413]={'model':BusinessErrorResponse,'description':'上传文件超出大小限制'}
    if (method,path) in ASYNC:
        responses[202]={'description':'任务已受理；同键重放可返回原任务当前状态',
            'headers':{'Location':{'description':'本任务的查询地址','schema':{'type':'string'}}}}
    if path.endswith('/download'):
        responses[200]={'description':'托管媒体原始内容；以实际Content-Type为准',
            'headers':{'Cache-Control':{'schema':{'type':'string'},'example':'no-store'},
                       'X-Content-Type-Options':{'schema':{'type':'string'},'example':'nosniff'}},
            'content':{mime:{'schema':{'type':'string','format':'binary'}} for mime in (
                'video/mp4','video/webm','image/png','image/jpeg','image/webp','application/zip',
                'application/json','audio/wav','audio/mpeg','audio/ogg','audio/flac','application/octet-stream')}}
        return dict(response_class=FileResponse,responses=responses,tags=[tag],summary=summary)
    return dict(response_model=model,response_model_exclude_unset=True,responses=responses,tags=[tag],summary=summary)
