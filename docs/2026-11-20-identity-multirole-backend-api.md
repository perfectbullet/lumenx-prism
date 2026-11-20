# Prism 单视频多角色一致性检测 后端接入文档

更新日期：2026-11-20。适用对象：LumenX 后端开发。范围：一次检测一个视频、每个角色一张参考图，支持自动裁脸、角色联合分配、采样点间身份关联和结果下载。

本文对应当前已部署到 **231 测试环境**的实现。LumenX 通过 HTTP 调用 Prism；Prism 的 identity-worker 调用现有 InsightFace Server，再生成报告和标注视频。调用方无需直接对接 InsightFace Server、FaceFusion 或 Prism 数据库。

## 1. 接入地址与调用流程

| 项目 | 地址 |
|---|---|
| Base URL | `http://192.168.8.231:17178` |
| Swagger | `http://192.168.8.231:17178/docs` |
| OpenAPI | `http://192.168.8.231:17178/openapi.json` |
| 人工联调页面 | `http://192.168.8.231:17178/tools/identity-detection` |

最短调用流程：

1. 获取可用 InsightFace 模型配置 ID。
2. 上传一个视频、每个角色一张图片，分别取得 Prism `media_id`。已存在于同一 Prism 环境中的媒体可直接复用。
3. 可选：调用自动裁脸预览，让用户确认参考脸。
4. 提交多角色检测任务，保存 `job_id` 和本次请求的幂等键。
5. 每 3～5 秒查询任务，直到成功或失败。
6. 成功后读取逐角色报告、待复核区间、证据截图及标注视频；下载媒体并关联回 LumenX 的业务任务。

LumenX 的角色 ID 可作为 `character_id`；Prism `media_id` 必须来自当前 Prism 环境。当前请求不接受图片 URL、视频 URL、本机路径、直接上传文件与检测 JSON 混传，或 LumenX 自己的媒体 ID。LumenX 已有文件应先由后端读取，再上传到 Prism。

## 2. 通用约定

### 2.1 鉴权

服务启用鉴权时，所有业务接口及媒体下载都需要：

```http
Authorization: Bearer <Prism 服务 token>
```

token 由部署维护人单独提供，不是 InsightFace 的上游凭据。LumenX 后端保存并使用服务 token，不放入浏览器 URL。

JSON 请求使用 `Content-Type: application/json`；文件上传使用 `multipart/form-data`，字段名为 `file`。时间戳为 ISO 8601 字符串；结果中的视频时间单位均为秒。

### 2.2 幂等和重试

创建检测任务必须包含：

```http
Idempotency-Key: <本次检测唯一标识，建议 UUID，1～128 字符>
```

- 同一 key、同一原始请求重放：返回原任务，避免重复检测。
- 同一 key、不同请求：HTTP 409，`idempotency_conflict`。
- 该 key 在任务集合中唯一，不跨接口、业务操作复用。
- 提交超时或响应丢失时，使用**原 key 和原请求**重试，不能直接换 key。
- 修改参考图、角色或阈值后重新检测，或者明确重跑失败任务，使用新 key。
- 上传文件、裁脸预览和 GET 查询不要求幂等头；反复上传可能产生新的媒体 ID。

### 2.3 两层版本号

任务外层 `schema_version` 当前为 `1`，多角色报告的 `result.schema_version` 为 `2`。解析多角色结果时检查后者，不要把任务外层版本当作报告版本。

## 3. 接口清单

| 方法 | 路径 | 成功状态 | 用途 |
|---|---|---|---|
| GET | `/v1/model-configs` | 200 | 查模型配置，选择 InsightFace |
| POST | `/v1/media` | 201 | 上传角色参考原图或手动裁脸图 |
| POST | `/v1/videos/identity-detection/media` | 201 | 上传并标准化检测视频 |
| POST | `/v1/videos/identity-detection/reference-face` | 200 | 可选，同步自动裁脸预览 |
| POST | `/v2/videos/identity-detection/jobs` | 202 | 创建单视频多角色检测任务 |
| GET | `/v1/jobs/{job_id}` | 200 | 查询任务与完整结果 |
| GET | `/v1/jobs?type=identity_detection` | 200 | 查询检测任务历史，包含旧单人任务 |
| GET | `/v1/media/{media_id}/download` | 200 | 下载图片或视频二进制 |

旧 `/v1/videos/identity-detection/jobs` 是单人物请求格式。本次多角色接入使用 `/v2/` 创建任务，上传、查询和下载仍复用 `/v1/`。

## 4. 获取模型配置

```http
GET /v1/model-configs?limit=100&offset=0
```

列表返回 `items`、`has_more`、`limit`、`offset` 等字段。`limit` 为 1～100；有下一页时继续增加 `offset`。调用方从 `items` 中筛选：

```json
{
  "enabled": true,
  "kind": "video",
  "provider": "insightface",
  "protocol": "custom_http"
}
```

所选记录的 `id` 即 `model_config_id`。示例：

```json
{
  "id": "bd6c1694-46a3-4baa-a26d-dfe76cd7b340",
  "name": "InsightFace 201",
  "kind": "video",
  "provider": "insightface",
  "protocol": "custom_http",
  "model": "buffalo_l",
  "enabled": true,
  "revision": 1
}
```

以上为字段节选。建议由部署配置指定模型 ID，并在接入时验证其仍可用；不要按列表首项选择或把测试环境 UUID 固定到所有环境。普通检测调用方无需修改模型配置。

## 5. 上传输入媒体

### 5.1 角色参考图

```http
POST /v1/media
Content-Type: multipart/form-data
```

`file`：PNG、JPEG 或静态 WebP；最大 32 MiB。每次上传一张，每个角色分别上传。一张三视图卡应属于同一角色；自动选脸按脸框面积选择大脸特写，不按图片左中右固定切分。

成功返回媒体对象，保存其 `id`：

```json
{
  "id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
  "kind": "image",
  "mime_type": "image/png",
  "size_bytes": 1598063,
  "sha256": "<文件 SHA256>",
  "width": 1344,
  "height": 768,
  "created_at": "2026-11-20T10:00:00+00:00",
  "download_url": "/v1/media/0c21bc1a-fe15-4527-a989-03f12db2f727/download"
}
```

### 5.2 检测视频

```http
POST /v1/videos/identity-detection/media
Content-Type: multipart/form-data
```

`file`：最大 128 MiB，上传视频时长为 **2～150 秒**。推荐 MP4；服务会解码校验，并标准化为 MP4、H.264、24 fps、最长边不超过 1344 像素，存在音轨时保留为 AAC；原始文件同时保留。

接口同步处理上传和转码，客户端超时应覆盖该阶段，建议联调先设为 660 秒。该建议不是完成时限保证。

返回媒体对象包含 `id`、`kind=video`、`mime_type=video/mp4`、`width`、`height`、`duration_seconds`、`fps`、`has_audio`、`size_bytes`、`sha256`、`source_sha256`、`created_at`、`download_url`。检测使用返回 ID 对应的标准化视频。

不要使用 H3 视频生成参考素材的上传接口替代此接口，二者时长限制不同。复用 Prism 已有视频时，任务提交校验媒体类型及不超过 150 秒的时长，允许最多 0.05 秒的容器舍入误差。

## 6. 自动裁脸预览

该步骤可选，供人工确认参考脸；直接创建 `auto` 模式任务也会自动裁脸。

```http
POST /v1/videos/identity-detection/reference-face
```

```json
{
  "reference_media_id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
  "model_config_id": "bd6c1694-46a3-4baa-a26d-dfe76cd7b340"
}
```

返回示例（媒体元数据节选）：

```json
{
  "original_media_id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
  "reference": {
    "id": "b594f6dd-e37f-5e9f-9790-6b26c90bb14c",
    "kind": "image",
    "mime_type": "image/jpeg",
    "width": 339,
    "height": 407
  },
  "selection": {
    "strategy": "largest_face",
    "detected_faces": 2,
    "face_box": {"left": 0.1, "top": 0.17, "width": 0.2, "height": 0.4}
  },
  "name": "王天微",
  "model_config_revision": 1
}
```

`reference.id` 是裁脸图片 ID，可经下载接口展示；`selection.face_box` 是相对于原图的归一化检测框，实际裁脸会留边。`name` 仅在 Prism 能从关联角色资产记录确认时返回，否则为空，不保证上传文件能自动取得姓名。

此接口同步调用模型并保存预览图，不创建视频检测任务。**创建 `auto` 任务仍传原图 ID**；worker 会独立重新裁脸及提取特征，预览不是可直接提交的 embedding 缓存。以最终报告的 `characters[].reference` 为实际使用的参考脸。

## 7. 创建多角色检测任务

```http
POST /v2/videos/identity-detection/jobs
Content-Type: application/json
Idempotency-Key: <UUID>
```

```json
{
  "name": "EP02 S12 双角色检测",
  "video_media_id": "c80c1746-e24f-5c65-88e3-3713b9f85890",
  "model_config_id": "bd6c1694-46a3-4baa-a26d-dfe76cd7b340",
  "threshold": 0.4,
  "characters": [
    {
      "character_id": "role-1",
      "name": "王天微",
      "reference_media_id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
      "reference_mode": "auto"
    },
    {
      "character_id": "role-2",
      "name": "苏黎",
      "reference_media_id": "eb753629-bfe1-40e1-9e12-f43e4f7db679",
      "reference_mode": "auto"
    }
  ]
}
```

### 7.1 请求字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `video_media_id` | UUID 字符串 | 是 | 一个 Prism 视频 ID |
| `model_config_id` | UUID 字符串 | 是 | 可用 InsightFace 配置 ID |
| `characters` | 数组 | 是 | 1～9 个角色，数组顺序决定默认字母名称 |
| `threshold` | number | 否 | 默认 0.4，范围 0～1，作用于参考脸余弦相似度 |
| `name` | string | 否 | 任务名称，默认空，最多 100 字符 |

`characters[]`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `character_id` | string | 是 | 非空，最多 100 字符；同一任务内唯一，建议用业务角色 ID |
| `name` | string | 否 | 默认空，最多 100 字符；用于报告及视频框标签 |
| `reference_media_id` | UUID 字符串 | 是 | `auto` 传原图；`manual` 传已上传的手动裁脸图 |
| `reference_mode` | string | 否 | 默认 `auto`，可取 `auto`、`manual` |
| `source` | object/null | 否 | 原图及裁剪溯源，见下一节 |

各角色的 `character_id` 与 `reference_media_id` 分别不能重复。请求及角色对象拒绝未定义字段；当前每个角色只接收一张图，不支持参考图数组。

名称规则：优先使用传入的非空 `name`；为空时尝试从 Prism 角色资产记录获取，仍为空时按数组位置使用 A、B、C。外部 LumenX 接入建议明确传入业务姓名。`character_id` 用于数据关联，`display_name` 用于展示，不按姓名反查角色。

### 7.2 手动裁脸与原图保存

`auto` 会从整张图的所有检测脸中选择最大脸。三视图通常适用；真实多人合照可能选错人，应让用户确认或改用 `manual`。

手动模式流程：上传原图 → 从原图裁出目标脸 → 上传裁脸图 → 将裁脸图 ID 填入角色 `reference_media_id`，并设置 `reference_mode=manual`。worker 仍会检测并留边裁剪；该输入必须恰好检出一张脸。

为恢复原图和裁剪位置，可为该角色增加：

```json
{
  "origin": "upload",
  "original_reference_media_id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
  "character_name": "王天微",
  "crop_box": {"x": 100, "y": 80, "width": 300, "height": 400}
}
```

以上为 `source` 对象；`crop_box` 是原图像素坐标，左上角为原点。`x/y >= 0`、`width/height > 0`，不得越界；上传裁图的尺寸必须与 `round(width)`、`round(height)` 一致。不要把第 6 节的归一化 `face_box` 直接填入此处。不记录框时可省略 `crop_box`，仍建议保存 `original_reference_media_id`。顶层角色 `name` 才是显示名输入，`source.character_name` 作为溯源信息。

外部 LumenX 文件可省略 `source`，或使用 `origin=upload`。`origin=h3` 专用于 Prism 自身 Standalone Ref2VA 版本溯源，需要真实 `h3_job_id`、`input_revision` 及该版本完整有序的 `reference_media_ids`；可附 `picture_number`（从 1 开始）。服务会校验视频和参考归属，不要传入 LumenX 自己的任务 ID。

### 7.3 返回值

HTTP 202，响应头 `Location: /v1/jobs/{job_id}`；响应体为任务对象，示例为字段节选：

```json
{
  "id": "576bb2a2-76a6-4ba8-859a-9ecd4492f55e",
  "type": "identity_detection",
  "schema_version": 1,
  "status": "queued",
  "phase": "queued",
  "result": null,
  "error_code": null
}
```

202 表示已受理，尚未完成。参考图无脸等推理阶段问题可能在后续任务中以 `failed` 返回，不能只检查提交 HTTP 状态。

## 8. 查询任务和历史

```http
GET /v1/jobs/{job_id}
GET /v1/jobs?type=identity_detection&status=succeeded&limit=20&offset=0
```

| `status` | 处理方式 |
|---|---|
| `queued` | 等待 worker，继续轮询 |
| `running` | 检测或渲染中，继续轮询 |
| `succeeded` | 读取 `result`，停止轮询 |
| `failed` | 读取 `error_code`，停止轮询并处理 |
| `cancelled` | 通用任务状态，按终态兼容；本流程不提供取消接口 |

任务还返回 `created_at`、`started_at`、`finished_at`、`duration_ms`、保存的 `request` 等字段。未开始、未完成时相应时间或结果可为空。`phase` 仅辅助展示，不替代 `status`。

历史列表返回 `items`、`total`、`has_more`、`limit`、`offset`；`limit` 为 1～100、`offset` 为 0～10000，可选 `status`。列表是摘要，完整结果查询详情。同一 `type` 包含旧单人物和多角色任务，应结合 `request.characters` 或 `result.schema_version` 区分。

当前通过轮询取结果，没有该流程的回调 URL 字段。任务长时间处于 queued/running 时保留原 ID，联系维护人检查 worker；不要用新 key 持续重复提交。

## 9. 多角色结果结构与业务解释

下例为**字段节选**，采用一个采样点演示结构；完整结果包含全部采样点、全部角色及媒体元数据：

```json
{
  "schema_version": 2,
  "sample_interval_seconds": 1,
  "model": "buffalo_l",
  "model_config_revision": 1,
  "review_required": true,
  "tracking": {
    "memory_samples": 50,
    "reset_after_missing_seconds": 5,
    "note": "Sampled identity association; not continuous per-frame tracking."
  },
  "characters": [
    {
      "character_id": "role-1",
      "display_name": "王天微",
      "original_reference_media_id": "0c21bc1a-fe15-4527-a989-03f12db2f727",
      "selection": {
        "strategy": "largest_face",
        "detected_faces": 2,
        "face_box": {"left": 0.1, "top": 0.17, "width": 0.2, "height": 0.4}
      },
      "reference": {"id": "b594f6dd-e37f-5e9f-9790-6b26c90bb14c", "kind": "image"},
      "matched_samples": 3,
      "total_samples": 15,
      "coverage": 0.2,
      "min_similarity": 0.587,
      "quality": "REVIEW",
      "anomaly_intervals": [{"start_seconds": 0, "end_seconds": 6, "status": "unknown"}],
      "screenshots": [
        {
          "timestamp_seconds": 0,
          "status": "unknown",
          "media": {"id": "6bbf1afd-7bfd-5147-9318-d37b7410afb0", "kind": "image"},
          "download_url": "/v1/media/6bbf1afd-7bfd-5147-9318-d37b7410afb0/download"
        }
      ]
    }
  ],
  "samples": [
    {
      "timestamp_seconds": 6,
      "status": "unknown",
      "similarity": null,
      "face_boxes": [
        {
          "left": 0.1,
          "top": 0.2,
          "width": 0.3,
          "height": 0.25,
          "similarity": 0.77,
          "matched": true,
          "character_id": "role-1",
          "display_name": "王天微"
        }
      ],
      "characters": [
        {"character_id": "role-1", "display_name": "王天微", "status": "matched", "similarity": 0.77},
        {"character_id": "role-2", "display_name": "苏黎", "status": "unknown", "similarity": null}
      ]
    }
  ],
  "anomaly_intervals": [{"start_seconds": 0, "end_seconds": 14.375, "status": "unknown"}],
  "artifacts": [
    {
      "id": "9737abb2-72c0-509c-8884-34057e572d8a",
      "kind": "video",
      "mime_type": "video/mp4",
      "download_url": "/v1/media/9737abb2-72c0-509c-8884-34057e572d8a/download"
    }
  ]
}
```

### 9.1 角色状态

读取 `samples[].characters[]` 得到各角色状态；**不要仅依赖采样点顶层 `status`**。

| 角色 `status` | 含义 | 业务解释 |
|---|---|---|
| `matched` | 达到阈值、完成一对一分配且未判为身份歧义 | 当前采样点有该角色的匹配证据 |
| `unknown` | 画面有脸，但该角色未获得可靠分配 | 可能未出镜、分数不足或发生分配竞争，需复核 |
| `no_face` | 当前采样画面未检测到任何脸 | 背身、遮挡、远景等均可能出现 |
| `unscorable_face` | 检测到脸，但这些脸均未得到可用特征 | 当前证据不足 |
| `ambiguous` | 分配候选对多个角色的分数过近 | 不接受为确定身份，需复核 |

`similarity` 是归一化 embedding 的余弦相似度，理论范围 -1～1，可为 `null`，不是概率或置信百分比。无可靠分配时不会返回该角色所有候选的最高分；不要把 `null` 转成 0。当前歧义规则为所选脸对该角色和其他角色的最高参考分差小于 0.05，即使达到阈值也可能标为 `ambiguous`。

采样点顶层 `status=matched` 要求**所有输入角色在该点都 matched**；没有任何脸时为 `no_face`，其余为 `unknown`。对话切镜时，某角色 matched、另一角色 unknown 很常见，顶层 unknown 不代表整帧崩脸。多角色实现当前不输出旧单人物流程的 `suspected_mismatch`，也不区分“应出镜但缺失”和“本来就未出镜”。

### 9.2 角色汇总

| 字段 | 含义 |
|---|---|
| `matched_samples` / `total_samples` | 该角色 matched 数 / 视频全部采样点数 |
| `coverage` | 上述比例；不是该角色应出镜时段的识别准确率 |
| `min_similarity` | 仅对 matched 点取最低参考相似度；无 matched 时为 null |
| `quality` | 全部采样点 matched 才为 `PASS`，其余为 `REVIEW` |
| `anomaly_intervals` | 该角色非 matched 的连续同状态区间，按 `[start_seconds, end_seconds)` 解释 |
| `screenshots` | 最多前 8 个待复核区间起点的整帧截图，不是每段所有帧，也不保证已画框 |
| `reference` | worker 最终使用的参考裁脸媒体；通过 `id` 下载 |
| `original_reference_media_id` | 可恢复的原始参考图 ID |
| `selection` | 选脸策略、检出脸数及所选归一化框 |
| `model_contract` | 上游模型与特征契约元数据，供诊断，可按不透明对象保存 |

`REVIEW` 是待人工复核，不是判定失败；`PASS` 也不是视频全帧质量保证。`review_required` 当前固定为 true。视频角色分时出镜时，即使各自出镜都识别正常，也可能全部是 REVIEW。LumenX 如需“角色应出镜区间”的验收标准，应在业务侧结合镜头信息处理，当前 API 没有该输入字段。

结果顶层 `anomaly_intervals` 按采样点顶层状态合并，角色分析优先使用各角色自己的区间。区间覆盖的是采样窗口，不是精确异常起止帧。

### 9.3 人脸框和追踪范围

`face_boxes` 中 `left/top/width/height` 均为相对画面尺寸的归一化值；前端按实际显示画面的内容区域换算，需扣除播放器黑边。`matched=false` 的脸显示 Unknown，`character_id` 可为空；身份歧义时也会如此。

当前每秒采样一次，特征记忆辅助采样点间分配，同一采样点一个角色最多分给一张脸、一张脸最多分给一个角色。没有逐帧轨迹 ID、连续坐标预测或镜头切换检测，视频框也不是逐帧跟踪结果。`tracking` 描述当前实现参数，不是请求可调项。

## 10. 下载结果与恢复输入

```http
GET /v1/media/{media_id}/download
```

返回媒体二进制。标注视频取 `result.artifacts[].id`；实际参考脸取 `result.characters[].reference.id`；截图取 `screenshots[].media.id`。`download_url` 可能相对或绝对，调用方应支持两者；嵌套参考脸不保证有 URL，可统一按 ID 构造下载路径。

开启鉴权时，视频播放和图片展示也需要 token。建议由 LumenX 后端带 token 下载或代理，再按 LumenX 自身媒体访问方式提供前端展示。

恢复输入无需新接口：读取详情中的 `request`、`reference_snapshot` 和 `result.characters`，恢复角色 ID、名称、阈值、模型 ID及视频；参考原图优先取 `source.original_reference_media_id`，否则取请求的 `reference_media_id`，实际参考脸取结果中的 `reference.id`。仅恢复与展示不应重新调用检测或裁脸预览。

## 11. 错误处理

业务校验错误通常为：

```json
{"detail": {"code": "identity_reference_no_face"}}
```

字段格式、必填项、额外字段及重复角色等 Pydantic 校验错误为 HTTP 422，`detail` 是数组而非上述对象；调用方需兼容两种结构。异步执行失败时，查询任务本身仍为 HTTP 200，错误写在 `status=failed` 和 `error_code`，而不是 HTTP 错误响应中。

| HTTP 或阶段 | code / 情况 | 处理建议 |
|---|---|---|
| 401 | `unauthorized` | 检查 Prism 服务 token |
| 404 | `model_config_not_found` / `media_not_found` / `media_file_unavailable` / `job_not_found` | 检查环境、对象 ID及文件是否存在 |
| 409 | `idempotency_conflict` | 同 key 不得变更原请求 |
| 409 | `media_content_changed` | 输入文件内容与保存快照不符，重新上传 |
| 413 | `media_size_invalid` | 检查文件非空并压缩至输入上限 |
| 422 | `invalid_image_file` / `video_file_invalid` | 更换合法媒体文件 |
| 422 | `identity_video_duration_invalid` | 上传用 2～150 秒视频，复用媒体不得超过检测上限 |
| 422 | `h3_reference_decode_failed` | 视频上传解码或标准化失败，检查文件编码 |
| 422 | `insightface_config_invalid` | 所选配置需启用且符合 InsightFace 类型约束 |
| 422 | `image_reference_required` / `identity_media_kind_mismatch` | 检查视频和图片 ID 的类型 |
| 422 | `identity_source_mismatch` / `identity_crop_invalid` | 检查来源版本、参考归属、像素坐标与裁图尺寸 |
| 预览 422 或任务失败 | `identity_reference_no_face` | 参考图未检出脸，更换图片或手动裁脸 |
| 任务失败 | `identity_reference_requires_single_face` | manual 输入仍检出多张脸，重新裁剪 |
| 任务失败 | `identity_reference_unscorable` | 参考裁脸无法得到唯一有效 embedding，更换参考图 |
| 任务失败 | `identity_embedding_invalid` / `identity_embedding_model_changed` | 特征异常或上游模型契约变化，联系算法维护人 |
| 任务失败 | `identity_video_decode_failed` / `identity_annotation_render_failed` | 抽帧或标注渲染失败，保留任务 ID 排查 |
| 预览 502 或任务失败 | `insightface_upstream_error` | 上游超时或请求失败，检查 InsightFace 服务 |
| 503 | `model_database_not_configured` / `model_config_unavailable` / `job_store_unavailable` / `media_disk_full` | 配置、存储或资源不可用，联系维护人 |
| 任务失败 | `worker_execution_error` | 未分类执行异常，提供任务 ID 排查 |

表格为常见情况，不穷举全部基础设施错误；不能对所有错误无限重试。新建任务失败后若要重跑，使用新 key；提交结果未知时沿用原 key。

## 12. curl 联调示例

以下变量中的路径、token 和模型 ID 请替换；示例依赖 `curl`、`jq`，执行提交命令会创建真实检测任务。`TOKEN` 从部署方提供的安全配置读取。

```bash
BASE='http://192.168.8.231:17178'
MODEL_ID='<可用 InsightFace 配置 UUID>'

# 查询配置
curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE/v1/model-configs?limit=100&offset=0"

# 上传一个视频和两张角色卡，取得 ID
VIDEO_ID=$(curl -fsS --max-time 660 -H "Authorization: Bearer $TOKEN" \
  -F 'file=@/path/to/video.mp4' "$BASE/v1/videos/identity-detection/media" | jq -er '.id')
REF_A=$(curl -fsS -H "Authorization: Bearer $TOKEN" \
  -F 'file=@/path/to/role-a.png' "$BASE/v1/media" | jq -er '.id')
REF_B=$(curl -fsS -H "Authorization: Bearer $TOKEN" \
  -F 'file=@/path/to/role-b.png' "$BASE/v1/media" | jq -er '.id')

# 生成并保存原始请求；幂等重试时不要重新生成这些输入 ID
jq -n --arg video "$VIDEO_ID" --arg model "$MODEL_ID" --arg a "$REF_A" --arg b "$REF_B" \
  '{video_media_id:$video,model_config_id:$model,threshold:0.4,name:"双角色联调",
    characters:[{character_id:"role-a",name:"角色甲",reference_media_id:$a,reference_mode:"auto"},
                {character_id:"role-b",name:"角色乙",reference_media_id:$b,reference_mode:"auto"}]}' \
  > identity-request.json

# 为这次逻辑请求生成并持久化唯一 key；响应丢失重试时复用它
IDEMPOTENCY_KEY='<本次唯一 UUID>'
curl -fsS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $IDEMPOTENCY_KEY" --data-binary @identity-request.json \
  "$BASE/v2/videos/identity-detection/jobs" > identity-submission.json
JOB_ID=$(jq -er '.id' identity-submission.json)

# 每 3～5 秒查询；遇到终态后停止。以下只执行一次查询
curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE/v1/jobs/$JOB_ID" > identity-job.json
jq '{id,status,error_code,result}' identity-job.json

# 仅在 status=succeeded 后执行下载
if [ "$(jq -r '.status' identity-job.json)" = succeeded ]; then
  ARTIFACT_ID=$(jq -er '.result.artifacts[0].id' identity-job.json)
  curl -fsS -H "Authorization: Bearer $TOKEN" \
    "$BASE/v1/media/$ARTIFACT_ID/download" -o identity-annotated.mp4
fi
```

## 13. 后端交付边界与验收

LumenX 后端负责业务角色及媒体映射、服务 token、上传、任务关联、幂等键持久化、轮询、结果下载和人工复核状态；Prism 负责参考选脸、特征提取、相似度与联合分配、采样关联、报告和标注视频。当前不进行自动换脸，不接受批量多个视频，不提供跨任务持久人物库或逐帧追踪接口。

联调至少验证：

1. 两个角色分别上传参考卡，创建一次单视频检测并拿到 job_id。
2. 同 key 同请求重放得到同 ID；同 key 改阈值返回 409。
3. 轮询成功，按 character_id 关联角色报告，正确处理 null 相似度和 unknown。
4. 能下载标注视频、实际参考脸和截图；角色姓名正确，未命名时按数组位置显示字母。
5. 无脸参考图能展示失败原因；角色分时出镜产生 REVIEW 时不会被自动标为崩脸。
6. 恢复输入能同时显示参考原图和实际裁脸，且不重复创建任务。

已完成的 231 双角色联调样例：`job_id=576bb2a2-76a6-4ba8-859a-9ecd4492f55e`，视频 14.375 秒、15 个采样点，两个角色分别匹配 3、7 个点，均为 REVIEW；它们使用全部采样点作为分母，不等同于识别准确率。该 ID 仅用于当前测试环境查阅，不作为其他环境的固定依赖。

相关说明：[多角色功能说明](identity-multirole.md)、[原单人物检测说明](identity-detection.md)、[统一接口文档](api-reference.md)。
