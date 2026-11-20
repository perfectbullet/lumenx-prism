# 视频抽帧与切分 API｜前端对接文档

更新日期：2026-11-19。依据当前 `api.py`、`video_frames.py`、`video_split.py` 和页面实现核对。

适用页面：[视频抽帧与切分](http://192.168.8.231:17178/tools/video-frames)。本文覆盖该页面所需的全部接口，不涉及视频生成模型。

## 1. 地址与通用约定

| 项目 | 值 |
|---|---|
| 231 测试环境 Base URL | `http://192.168.8.231:17178` |
| 在线接口定义 | `/openapi.json`，交互调试入口 `/docs` |
| JSON 请求 | `Content-Type: application/json` |
| 服务鉴权 | 启用鉴权且配置密钥时，所有下述接口含下载均要求 `Authorization: Bearer <服务 token>` |
| 时间单位 | 秒，浮点数；相对原视频第一帧归零 |
| 帧号 | 从 **0** 开始的实际解码帧序号，必须传 JSON 整数 |
| ID | UUID 字符串；原生成任务 ID、视频媒体 ID、视频工具任务 ID 是三个不同概念 |
| 缓存 | 正常成功响应设为 `Cache-Control: no-store` |

当前测试环境可关闭鉴权，前端仍须支持服务 token。JSON 请求体禁止未声明的字段。同步上传、抽帧、缩略图请求可能涉及解码，不要设置过短的客户端超时；超长视频先走异步解析。

同源访问可直接请求相对路径。当前服务未配置跨域 CORS 中间件，独立前端域名请经自身后端／开发代理转发这些接口。不要把跨域失败当作任务失败。

## 2. 接口清单与调用顺序

| 方法 | 路径 | 成功状态码 | 用途 |
|---|---|---:|---|
| GET | `/v1/video-tools/videos` | 200 | 搜索与分页选择已有视频 |
| POST | `/v1/video-frames/media` | 201 | 上传本地原视频，返回媒体 ID |
| POST | `/v1/video-tools/jobs` | 202 | 创建解析、检测或精确导出任务 |
| GET | `/v1/video-tools/jobs/{job_id}` | 200 | 查询视频工具任务状态与结果 |
| POST | `/v1/video-tools/context` | 200 | 查询切点附近的连续帧缩略图 |
| POST | `/v1/video-tools/previews` | 200 | 查询指定帧缩略图，可用于片段首帧 |
| POST | `/v1/video-frames/extract` | 201 | 按指定帧号抽取原尺寸 PNG |
| GET | `/v1/media/{media_id}/download` | 200 | 获取原视频、PNG、片段 MP4 或 ZIP 二进制 |

推荐顺序：

1. 选择已有视频，或上传得到 `video_media_id`。
2. 提交 `action: "inspect"`，轮询至成功，读取 `result.video`，加载原视频。
3. 提交 `action: "detect"`，轮询至成功，取得候选切点和片段信息。也可跳过独立 inspect，直接 detect；detect/export 都会先解析。
4. 前端维护 `cuts` 数组；通过 context 检查边界、previews 获取片段缩略图、extract 获取原尺寸图。
5. 用户确认后提交 `action: "export"` 与最终 `cuts`，轮询成功，再预览／下载片段和 ZIP。

**新增、删除、移动切点以及“更新所选切点”均为前端状态修改，没有单独的保存切点接口。** 导出时一次性提交最终数组。前端若需要刷新恢复，应自行保存源媒体 ID、切点、任务 ID 与提交幂等键。

## 3. 数据类型与帧边界规则

下列 TypeScript 描述前端依赖的字段；服务可能返回额外字段，读取方应忽略不使用的字段。

```ts
type UUID = string;
type VideoSource = 'upload' | 'video_generation' | 'video_assembly'
  | 'identity_detection' | 'identity_calibration' | 'video_split';

interface VideoInfo {
  id: UUID;                    // 原视频媒体 ID
  sha256: string;
  width: number;
  height: number;
  fps: string;                 // 有理数字符串，如 "24/1"；不是 number
  frame_count: number;
  frame_times: number[];       // 长度 frame_count + 1；最后一项是视频结束边界
  time_base: string;           // 如 "1/12288"
  first_pts: number;           // 源第一帧 PTS，音画同步使用；界面一般不需要
  duration_seconds: number;   // 等于 frame_times[frame_count]
  has_audio: boolean;
  audio_sample_rate: number | null;
  audio_channels: number | null;
  download_url: string;
}

interface Segment {
  index: number;              // 片段编号，从 1 开始
  start_frame: number;        // 包含
  end_frame: number;          // 不包含；可等于原视频 frame_count
  frame_count: number;        // end_frame - start_frame
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
}

interface FrameThumbnail {
  frame_index: number;
  timestamp_seconds: number;
  download_url: string;       // 约 240px 宽缩略图，不能用作原尺寸导出
}

interface MediaResource {
  id: UUID;
  kind: 'video' | 'image' | 'archive';
  mime_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;         // ISO 8601 时间字符串
  download_url: string;
}
interface UploadedVideo extends MediaResource {
  kind: 'video';
  width: number;
  height: number;
  fps: string;
  duration_seconds: number;
  frame_count: number;
  // 上传响应没有 has_audio、frame_times；应再读取 inspect 结果。
}
interface ExtractedFrame extends MediaResource {
  kind: 'image';
  width: number;
  height: number;
  video_media_id: UUID;
  frame_index: number;
  timestamp_seconds: number;
}
interface ClipArtifact extends MediaResource {
  kind: 'video';
  width: number;
  height: number;
  fps: string;
  duration_seconds: number;
  has_audio: boolean;
  audio_channels: number | null;
  frame_count: number;
  source_video_media_id: UUID;
  source_sha256: string;
  source_type: 'video_split';
  job_id: UUID;               // 本次视频工具导出任务 ID
  display_name: string;       // 如 clip_001.mp4
  clip: Segment;
}
```

帧区间采用 **`[start_frame, end_frame)`**：`end_frame` 不包含在片段内。切点帧归后一段，作为后一段首帧。页面如展示含首尾范围，应显示 `start_frame ～ end_frame - 1`。

以 345 帧的 S12 为例，`cuts: [49,125,194,310]`：

| 片段 | 接口帧区间 | 页面帧范围 | 帧数 |
|---|---|---|---:|
| 1 | `[0,49)` | 0～48 | 49 |
| 2 | `[49,125)` | 49～124 | 76 |
| 3 | `[125,194)` | 125～193 | 69 |
| 4 | `[194,310)` | 194～309 | 116 |
| 5 | `[310,345)` | 310～344 | 35 |

界面定位和时长计算使用 `frame_times`，不要用 `frame_index / fps` 替代真实时间表；变帧率视频尤其如此。`video.currentTime` 仅供浏览器预览，精确 PNG 和切分以服务端解码为准。

## 4. 选择已有视频

```http
GET /v1/video-tools/videos?q=5417f17a-ff25-40ef-82eb-a93682c4042a&limit=20&offset=0
```

| Query 参数 | 类型 | 默认值／限制 |
|---|---|---|
| `q` | string | 默认空串，最多200字符；按标题、媒体 ID、关联任务 ID 查询，不区分大小写，按普通文本匹配 |
| `source` | VideoSource | 可选；查询全部时**省略此参数**，不要传空串 |
| `limit` | integer | 默认20，1～100 |
| `offset` | integer | 默认0，0～10000 |

`source` 含义：upload 上传素材；video_generation 视频生成；video_assembly 视频合成；identity_detection 检测结果；identity_calibration 校准候选；video_split 切分片段。

响应结构：

```ts
interface VideoListItem {
  id: UUID;                  // 选中后作为 video_media_id 提交
  title: string;
  source: string;            // 当前筛选值如上；读取时允许后续新增来源
  job_id?: UUID | null;      // 上传素材可能没有关联任务
  created_at?: string;
  width?: number;
  height?: number;
  duration_seconds?: number;
  fps?: string;
  has_audio?: boolean;
}
interface VideoListResponse {
  items: VideoListItem[];
  total: number;
  has_more: boolean;
}
```

按创建时间倒序。列表中的尺寸、音轨等字段可能缺失，选中后以 inspect 的结果为准。列表不返回 `download_url`；通过 inspect 结果取得，或按媒体 ID 请求统一下载接口。

## 5. 上传本地视频

```http
POST /v1/video-frames/media
Content-Type: multipart/form-data; boundary=<浏览器自动生成>
```

表单只有 `file` 文件字段。浏览器使用 `FormData`，**不要手动设置 Content-Type**。

```ts
const form = new FormData();
form.append('file', file);
const uploaded = await request<UploadedVideo>('/v1/video-frames/media', {
  method: 'POST', body: form,
});
// uploaded.id 即 video_media_id；随后提交 inspect。
```

限制与行为：

- 页面支持 MP4／MOV／WebM；后端检查可解码视频与容器，不能仅按文件名判断。
- 非空文件，最多 **128 MiB（134217728 字节）**、120秒、20000帧。
- 分辨率实现限制为像素总数 `width * height <= 4096 * 4096`。
- 保留上传的原视频字节，不执行 H3 输入转换；响应为 `UploadedVideo`，201。
- 此接口不要求幂等键；重复上传会创建新媒体。

已有媒体的异步工具处理上限另为 **1 GiB、720秒、20000帧、上述像素总数限制**；不能用已有媒体上限放宽本地上传限制。

## 6. 创建后台任务：解析／检测／导出

```http
POST /v1/video-tools/jobs
Content-Type: application/json
Idempotency-Key: <本次逻辑操作的唯一键，建议随机 UUID>
```

| Body 字段 | 类型 | 规则 |
|---|---|---|
| `video_media_id` | UUID | 必填，Prism 托管的视频媒体 ID |
| `action` | string | 必填：`inspect`／`detect`／`export` |
| `threshold` | number | 默认0.28，`0 < 值 <= 1`，须为有限数；检测时生效，越小越敏感 |
| `min_segment_seconds` | number | 默认0.3，0～30，须为有限数；检测时生效 |
| `cuts` | integer[] | 默认 `[]`，最多100项；只在 export 时允许非空 |

`cuts` 必须严格递增、不重复，所有元素为 JSON 整数且大于0、小于20000，执行时还会校验小于视频实际 `frame_count`。不要传时间、首帧0或片尾帧数。`cuts: []` 导出一段完整视频。

最简请求示例，以下源媒体为已验收 S12，实际可用性以测试库数据为准：

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "action": "inspect"
}
```

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "action": "detect",
  "threshold": 0.28,
  "min_segment_seconds": 0.3
}
```

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "action": "export",
  "cuts": [49, 125, 194, 310]
}
```

### 6.1 受理与幂等

成功返回202，响应头 `Location: /v1/video-tools/jobs/{id}`。Body 为第7节的任务对象；新任务一般为 `status: "queued", phase: "queued"`，此时可能还没有 `result`、`error_code` 和 `finished_at`。

新任务的受理响应示例（ID 与时间为示意值）：

```json
{
  "id": "11111111-1111-4111-8111-111111111111",
  "status": "queued",
  "phase": "queued",
  "created_at": "2026-11-19T08:00:00Z",
  "request": {
    "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
    "action": "detect",
    "threshold": 0.28,
    "min_segment_seconds": 0.3,
    "cuts": []
  },
  "source_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "fingerprint": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
}
```

`Idempotency-Key` 必填，1～128字符。相同键、相同规范化请求和源哈希返回同一任务；不同请求返回409 `idempotency_conflict`。键在视频工具任务集合内全局唯一，不要按用户／动作假定隔离。

网络超时或响应丢失时，保留原输入和原键重发。用户主动重新检测、改变参数、改变切点或重新执行失败任务时，创建新键。重放已失败任务只会返回原失败任务，不会重新执行。

### 6.2 执行与能力边界

任务由现有 text worker 执行，API 受理不等于处理完成。worker 未运行时任务保持 queued。API 重启、页面刷新或关闭不会取消后台任务；运行中 CPU 任务租约过期后可恢复执行。

导出按实际帧序号截取，H.264 CRF18 重编码、MP4封装，保留源尺寸和帧时间关系；有原音轨时截取对应区间并编码AAC，无音轨时不新增音轨。仅保留第一路视频和第一路音频。**精确 MP4 导出要求宽高均为偶数**，奇数尺寸可解析、检测和抽帧，但导出会失败。不调用视频生成模型，不自动为长镜头添加重叠窗口。

## 7. 查询任务与读取结果

```http
GET /v1/video-tools/jobs/{job_id}
```

**必须使用上述路径，不使用通用 `/v1/jobs/{job_id}`。** 没有视频工具任务列表、取消、暂停、进度百分比或独立重试接口。

```ts
type VideoAction = 'inspect' | 'detect' | 'export';
interface VideoToolRequest {
  video_media_id: UUID;
  action: VideoAction;
  threshold?: number;
  min_segment_seconds?: number;
  cuts?: number[];
}
interface InspectResult { video: VideoInfo; }
interface DetectResult extends InspectResult {
  cuts: number[];               // 实际采用、排序后的切点
  proposed_cuts: number[];      // 场景检测原始候选
  filtered_cuts: number[];      // 因最短片段限制被排除的候选
  segments: Segment[];
  threshold: number;
  min_segment_seconds: number;
}
interface ExportResult extends InspectResult {
  cuts: number[];
  segments: Segment[];
  artifacts: ClipArtifact[];    // 与片段顺序一致
  archive: MediaResource & {
    kind: 'archive';
    mime_type: 'application/zip';
    source_type: 'video_split';
    job_id: UUID;
  };
}
interface VideoToolJob<R = InspectResult | DetectResult | ExportResult> {
  id: UUID;
  status: 'queued' | 'running' | 'succeeded' | 'failed';
  phase: string;
  created_at: string;
  request: Required<VideoToolRequest>;  // 保存默认值后的请求
  source_sha256: string;
  fingerprint: string;                // 内部请求指纹，前端不需计算
  result?: R | null;
  error_code?: string | null;
  finished_at?: string;
}
```

| status | 界面行为 |
|---|---|
| queued | 已受理、等待处理，继续轮询 |
| running | 处理中，按 phase 展示阶段，继续轮询 |
| succeeded | 终态；读取 result，停止轮询 |
| failed | 终态；展示 error_code，停止轮询 |

当前 phase 包括 `queued`、`inspecting`、`detecting_scenes`、`exporting_1_of_5` 等 `exporting_{序号}_of_{总数}`、`saving_archive`、`finished`、`failed`。阶段文案应兼容未知新值；解析／检测阶段没有百分比。

建议每1～2秒轮询，页面隐藏时可降频；网络异常与 HTTP 503 应退避重试，不能据此把远端任务标记为 failed。刷新后从持久化的任务 ID 继续查询即可。不要因等待超时立即用新键重复提交。

### 7.1 各动作 result

- inspect：`{ video: VideoInfo }`，`frame_times` 长度为总帧数加1。
- detect：`{ video, cuts, proposed_cuts, filtered_cuts, segments, threshold, min_segment_seconds }`。
- export：`{ video, cuts, segments, artifacts, archive }`。

失败任务查询仍返回 **HTTP 200**，但 `status: "failed"`、`phase: "failed"`、`result: null`、`error_code: "具体错误码"`。不能只用 HTTP 状态判断后台执行成功。

导出成功后，`artifacts[i].download_url` 是各段 MP4；`archive.download_url` 是 ZIP，包含 `clip_001.mp4` 等文件和 `manifest.json`。清单包含 `source_video_media_id`、`source_sha256`、总 `frame_count`、`cuts`、`segments`、`artifacts` 及 `end_frame_exclusive: true`。

失败导出可能保留部分已生成媒体，但不得把它们当作本次完整成功结果。仅在任务 succeeded 后展示完整下载入口。

## 8. 检查切点前后帧

```http
POST /v1/video-tools/context
```

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "frame_index": 49,
  "radius": 3
}
```

- `frame_index`：必填严格整数，Schema 接受0～20000，实际必须小于总帧数。
- `radius`：仅允许3或12，默认3。
- 必须先成功完成该视频的 inspect／detect／export，建立有效解析缓存，否则409 `video_inspection_required`；源文件变化后需要重新解析。

响应：`{ frame_index: number, frames: FrameThumbnail[] }`，按原帧号顺序。

**取帧范围为 `[max(0,n-radius), min(frame_count,n+radius))`。** 切点本身计入后侧，因此正常返回6／24帧，不是7／25帧；靠近首尾时数量减少。

例如 `frame_index:49, radius:3` 返回 **46、47、48、49、50、51**：46～48属于切点前侧，49～51属于后侧。切点49是下一段首帧。点击缩略图放大时调用第10节精确抽帧接口，不要仅拉伸缩略图。

## 9. 指定帧缩略图／片段首帧

```http
POST /v1/video-tools/previews
```

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "frames": [0, 49, 125, 194, 310]
}
```

`frames` 必填，长度1～101，元素必须为 JSON 整数，范围为 `[0,frame_count)`。服务端去重并按帧号升序返回，**不要按请求数组位置关联图片，应按返回的 frame_index 关联**。

响应：`{ frames: FrameThumbnail[] }`。与 context 一样要求已有解析缓存，未解析返回409。

## 10. 原尺寸精确 PNG 抽帧

```http
POST /v1/video-frames/extract
```

```json
{
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "frame_index": 49
}
```

帧号必填、严格整数，Schema 范围0～20000，实际须小于总帧数。支持已有托管视频和本页上传视频，不要求必须先调用 inspect；前端正常流程仍建议先解析再定位。

201 返回 `ExtractedFrame`：原尺寸 PNG 的媒体字段，以及 `video_media_id`、`frame_index`、`timestamp_seconds`、`download_url`。返回的 `id` 为 **PNG 媒体 ID**，不是视频媒体 ID。原视频不变，重复抽帧会创建新图片媒体。

此操作同步完成，无需轮询。`timestamp_seconds` 为实际解码帧时间；画面可保持到下次抽取，并独立标出帧号，避免与原片当前播放位置混淆。

## 11. 媒体预览与下载

```http
GET /v1/media/{media_id}/download
Authorization: Bearer <服务 token>
```

返回二进制，Content-Type 对应 `video/mp4`、`video/webm`、`image/png` 或 `application/zip` 等实际媒体类型。下载链接通常为相对路径，请相对 API Base URL 解析；不要相对独立前端域名解析。

启用鉴权时，`<video src>`、`<img src>` 和直接 `<a href>` 不会自动携带服务 Bearer Header。当前页面采用：带鉴权 fetch → Blob → Object URL，再赋给播放器、图片或下载链接。替换资源和页面退出时调用 `URL.revokeObjectURL()` 释放内存。也可由同源后端代理处理鉴权。不要把 token 拼到 URL。

前端自行设置 `<a download="clip_001.mp4">` 等文件名；不能依赖此接口提供附件文件名。

## 12. 错误处理

同步业务错误示例：

```json
{"detail":{"code":"video_inspection_required"}}
```

请求参数错误返回422，结构与业务错误不同：

```json
{
  "detail": [
    {"type":"missing","loc":["header","idempotency-key"],"msg":"Field required","input":null}
  ]
}
```

参数错误条目的附加字段可能变化，应主要读取 `loc`、`msg`，不要假定始终存在 `detail.code`。

| 同步 HTTP／场景 | error code | 前端处理 |
|---|---|---|
| 401 | `unauthorized` | 检查服务 token |
| 404 | `media_not_found`、`media_file_unavailable` | 视频／文件不可用，提示重新选择 |
| 404 | `video_tool_job_not_found` | 保存的工具任务不存在，停止轮询并提示 |
| 409 | `idempotency_conflict` | 同一键提交了不同输入；核对当前逻辑请求 |
| 409 | `video_inspection_required` | 先提交 inspect 并等待成功 |
| 409 | `media_content_changed` | 源内容变化，重新选择／解析后再执行 |
| 413 | `media_size_invalid` | 上传为空或超过128 MiB |
| 422 | `frame_video_limits_exceeded` | 上传时长／帧数／像素数超限 |
| 422 | `frame_video_format_invalid`、`frame_video_decode_failed` | 上传格式不支持或无法解码 |
| 422 | `frame_tool_video_required`、`video_media_required` | 输入不是视频媒体 |
| 422 | `frame_index_out_of_range` | 修正帧号 |
| 422 | `frame_extraction_failed` | 抽帧／缩略图失败，可提示检查源视频 |
| 503 | `media_disk_full` | 存储不足，提示联系服务维护人员 |
| 503 | `model_database_not_configured`、`history_configuration_error`、`model_config_unavailable` | 服务／存储暂不可用，保留当前输入与任务 ID |

以下通常在后台执行时暴露，表现为 **任务 failed + error_code，查询仍为200**；其中有些也可能由同步抽帧内部解析触发：

| error_code | 含义／建议 |
|---|---|
| `video_tool_size_exceeded` | 已有视频超过1 GiB |
| `video_tool_limits_exceeded` | 总时长或像素数超过工具上限 |
| `video_timestamps_invalid` | 无有效帧、帧数超过20000或时间戳不满足要求 |
| `video_too_many_cuts` | 候选切点超过100，提高阈值或最短片段时长 |
| `video_cut_out_of_range` | 导出切点超出实际帧范围或不符合顺序规则 |
| `video_even_dimensions_required` | MP4 导出要求偶数宽高 |
| `video_split_frame_count_mismatch` | 导出帧数校验失败 |
| `video_split_duration_mismatch` | 导出视频时长校验失败 |
| `video_split_audio_mismatch` | 导出音轨时长或同步校验失败 |
| `video_file_invalid` | 导出媒体检查失败 |
| `media_content_changed`、`media_file_unavailable`、`media_disk_full` | 源内容变化、文件丢失或存储不足 |
| `video_tool_processing_failed` | 后台处理异常，需结合服务日志排查 |

不要仅按本表穷举拦截；对未知错误显示通用失败提示，并保留原始错误码便于排查。

## 13. TypeScript 调用示例

以下为同源／开发代理场景，可直接配合前文类型使用。独立域名场景把路径代理到 Prism；token 由已有登录／服务接入机制提供。

```ts
let serviceToken = ''; // 从调用方已有配置取得，不写死到源码

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (serviceToken) headers.set('Authorization', `Bearer ${serviceToken}`);
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json');
  const response = await fetch(path, {
    ...init, headers, cache: 'no-store', credentials: 'omit',
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = Array.isArray(detail)
      ? detail.map((e: {loc?: unknown[]; msg?: string}) =>
          `${e.loc?.join('.')}: ${e.msg}`).join('; ')
      : detail?.code || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return response;
}
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await raw(path, init)).json() as Promise<T>;
}
async function submit<R>(body: VideoToolRequest, key: string) {
  return request<VideoToolJob<R>>('/v1/video-tools/jobs', {
    method: 'POST', headers: {'Idempotency-Key': key}, body: JSON.stringify(body),
  });
}
const wait = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));
async function poll<R>(id: UUID, signal: AbortSignal): Promise<R> {
  let failures = 0;
  while (!signal.aborted) {
    let job: VideoToolJob<R>;
    try {
      job = await request<VideoToolJob<R>>(`/v1/video-tools/jobs/${id}`, {signal});
      failures = 0;
    } catch (error) {
      if (signal.aborted) throw error;
      // 示例：短暂请求失败做有限退避；抛错后调用方保留 id，可继续恢复查询。
      if (++failures > 3) throw error;
      await wait(1000 * 2 ** failures);
      continue;
    }
    if (job.status === 'failed') throw new Error(job.error_code || 'video_tool_failed');
    if (job.status === 'succeeded') {
      if (!job.result) throw new Error('video_tool_result_missing');
      return job.result;
    }
    await wait(1500);
  }
  throw new DOMException('Polling stopped', 'AbortError');
}

// 检测：提交前持久化 {body, key}，拿到任务后再保存 job.id。
const body: VideoToolRequest = {
  video_media_id: 'c80c1746-e24f-5c65-88e3-3713b9f85890',
  action: 'detect', threshold: 0.28, min_segment_seconds: 0.3,
};
const key = crypto.randomUUID(); // 此次逻辑请求重放时必须复用此 key
const job = await submit<DetectResult>(body, key);
const controller = new AbortController();
const detected = await poll<DetectResult>(job.id, controller.signal);
// controller.abort() 只停止浏览器轮询，不取消远端任务。

// 原视频预览（取得后在组件卸载／更换源时 revoke）。
const videoURL = URL.createObjectURL(await (await raw(detected.video.download_url)).blob());
// videoElement.src = videoURL;
// URL.revokeObjectURL(videoURL);

// 用户调整 cuts 后导出，使用新的幂等键。
const editedCuts = [...detected.cuts];
const exportJob = await submit<ExportResult>({
  video_media_id: body.video_media_id, action: 'export', cuts: editedCuts,
}, crypto.randomUUID());
const exported = await poll<ExportResult>(exportJob.id, controller.signal);
// exported.artifacts[i].download_url：片段预览／下载
// exported.archive.download_url：ZIP 下载
```

后端不接收调用方磁盘路径或任意网络视频 URL；输入始终为 Prism 已有视频媒体 ID 或上传文件。页面和片段结果不会自动写入业务作品资产，也不会自动发起生成。

## 14. 联调检查清单

- 通过完整生成任务 ID 搜索已有视频，提交时改用选中项的媒体 `id`。
- 覆盖上传、无切点、首尾附近切点、重复切点和变帧率视频。
- 确认 radius3／12 的6／24帧规则，切点帧属于后一段。
- 未选切点时禁用“更新所选切点”；删除所选切点后清空选中状态。
- 修改 cuts 后清除旧导出展示，防止旧文件与新边界混用。
- 快速切换原视频或连续请求缩略图时，忽略过期响应，释放旧 Object URL。
- 以任务状态判断成功；验证 failed、刷新恢复和网络断开后的恢复。
- 导出后校验片段数为 `cuts.length + 1`，片段帧数之和等于原视频帧数。

实现入口：[`api.py`](../src/lumenx_prism/api.py)、[`video_frames.py`](../src/lumenx_prism/video_frames.py)、[`video_split.py`](../src/lumenx_prism/video_split.py)。页面实现：[`video-frames.js`](../src/lumenx_prism/static/video-frames.js)。功能与运行说明见 [video-frames.md](video-frames.md)。
