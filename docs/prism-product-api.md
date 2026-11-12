# LumenX Prism AI 能力与接口

更新日期 **2026-11-12** ｜ 231 环境 ｜ 服务版本 **0.1.0**

Prism 提供从剧本分析、素材图生成到分镜视频生成的独立 AI 接口。产品可按需调用单项能力，也可按「剧本 → 分集与实体 → 素材 → 分镜 → 视频 → 合成」组织制作流程。分集、实体、分镜和视频候选可由人工确认后用于后续制作。

- [在线接口调试与参数说明](http://192.168.8.231:17178/docs)
- [在线 OpenAPI 定义](http://192.168.8.231:17178/openapi.json)
- [服务存活检查](http://192.168.8.231:17178/health)

以上为内网地址。本文已与 231 在线 OpenAPI 核对接口路径与方法。本次检查覆盖服务存活和接口定义，生成效果和上游模型可用性需通过实际任务确认。

## 1. 剧本与分镜

| 产品能力 | 主要输入与输出 | 提交接口 |
|---|---|---|
| 独立实体提取 | 输入剧本文本，输出人物、场景、道具等结构化提取结果。独立提取用于分析与评审，作品素材登记走单独确认流程。 | `POST /v1/scripts/extract-entities/jobs` |
| 作品分集 | 对已保存的作品原文生成分集建议、项目简报和风格建议。确认后保存为分集方案。 | `POST /v1/works/{work_id}/breakdown/jobs` |
| 跨集实体提取 | 对选中的多集联合提取实体，结合已有作品实体给出复用建议，经人工确认后写入 Prism 作品素材目录。 | `POST /v1/works/{work_id}/entities/jobs` |
| 剧本制作规划 | 从剧本生成集、场的制作规划及估时建议，支持确认保存与后续修改。 | `POST /v1/scripts/plan/jobs` |
| 分镜规划 | 独立短片可直接提交，长剧本可从已保存规划按场生成。结果可保存为镜头方案，供后续视频生成。 | `POST /v1/storyboards/generate/jobs` 或 `POST /v1/script-plans/{plan_id}/scenes/{scene_id}/storyboard/jobs` |

## 2. 图像生成与素材

| 产品能力 | 主要输入与输出 | 接口 |
|---|---|---|
| 图片描述润色 | 输入人物、场景或道具描述，输出可用于生图的文本建议。 | `POST /v1/images/polish/jobs` |
| Qwen-Image2.1 生图 | 支持原始提示词和资产模板两种方式，可带参考图片。单次最多生成 4 张，最多输入 4 张参考图。 | `POST /v1/images/generate/jobs` |
| 提示词预览 | 查看实际用于生图的提示词，无需创建生成任务。 | `POST /v1/images/preview` |
| 作品素材批量补图 | 对缺失图片的资产先润色再生成候选，每项生成 4 张，首张暂选。 | `POST /v1/works/{work_id}/image-batches` |
| 作品素材库 | 按人物、场景、道具管理素材及外观，支持登记和关联媒体、查看候选及选用参考图。 | `GET /v1/works/{work_id}/asset-library` |

## 3. MiniMax H3 视频与合成

| 产品能力 | 主要输入与输出 | 提交接口 |
|---|---|---|
| 文生视频 T2V | 输入文本提示词，生成视频，可选择生成声音。 | `POST /v1/videos/h3/t2v/jobs` |
| 首帧／首尾帧生成 FL2VA | 输入提示词和首帧，可加尾帧约束，生成两端之间的视频内容。 | `POST /v1/videos/h3/fl2va/jobs` |
| 多模态参考生成 Ref2VA | 输入提示词，加图片、视频或音频参考中的至少一种。最多 9 张图片、3 段视频和 3 段独立音频，可选用参考视频原声作为生成条件。 | `POST /v1/videos/h3/ref2va/jobs` |
| 分镜生成视频 | 基于已保存镜头方案生成单个镜头，使用现有 Director 工作流。 | `POST /v1/videos/generate/jobs` |
| 人物一致性检测 | 输入短分镜和角色参考图，输出抽样比对结果、异常区间和带人脸框及相似度的标注视频。 | `POST /v1/videos/identity-detection/jobs` |
| 人物一致性校准候选 | 从成功检测任务恢复素材，支持整段或单片段、新参考脸，输出 FaceFusion 候选及前后检测报告，由人工选择。 | `POST /v1/videos/identity-calibration/jobs` |
| 镜头合成预览 | 合并同一镜头方案内的视频，输出预览成片。 | `POST /v1/videos/assemble/jobs` |

H3 独立接口支持请求时长 4～15 秒，输出固定 24 fps，实际时长因帧数对齐可能略长。参考音频用于条件生成，声音表现以生成结果为准。旧版图片参考接口 `POST /v1/videos/h3-ref2va-v1/jobs` 继续提供 Director 路线。

## 4. 提交、查询与下载

1. **上传参考素材。** 图片用 `POST /v1/media`；人物检测视频用 `POST /v1/videos/identity-detection/media`（2～150 秒、最多 128 MiB）；H3 参考音频和视频用 `POST /v1/media/references/{kind}`，其中 `kind` 为 `audio` 或 `video`。上传使用 multipart 的 `file` 字段，提交任务时引用返回的媒体 ID。
2. **提交生成或分析任务。** Base URL 为 `http://192.168.8.231:17178`。231 开发环境当前可无 token 调用，已通过作品列表接口验证。部署环境启用鉴权时，发送 `Authorization: Bearer <Prism 服务 token>`。按接口要求发送 `Idempotency-Key`，同一次请求在网络超时后用原请求体和原键重试。HTTP 202 表示任务已受理。
3. **查询任务。** 普通异步任务用 `GET /v1/jobs/{job_id}`，可每 5 秒轮询。状态为 `queued`、`running`、`succeeded` 或 `failed`。图片批次走作品图片批次查询接口 `GET /v1/works/{work_id}/image-batches`。
4. **读取结果。** 分析类任务返回结构化结果。生成类任务成功后可从 `result.artifacts` 读取媒体及下载地址，也可用 `GET /v1/media/{media_id}/download`。任务失败时查看任务详情中的 `error_code`。

## 5. 当前能力边界

- **独立语音合成**目前仅支持保存语音模型配置。H3 视频可生成伴随音轨。
- **成片编辑**目前提供首尾帧生成和同一镜头方案的合成。任意时间段的自动替换、插入和音轨处理闭环待开发。
- **成片修复与增强**仍在研发验证范围，包括人脸漂移修复、视频局部重绘、全局换装或改风格、AI 超分、去闪烁和补帧。InsightFace 检测和 FaceFusion 单人物校准候选已接入，可节选和更换参考脸、前后对比及人工选片。真实偏脸修复效果仍待样片验收；多人追踪、自动选片及修复片段拼回原片未实现。
- **系统分工**由 Prism 保存推理任务、输出媒体与 Prism 作品制作数据。正式项目、业务权限与审批由 LumenX 管理。


## 6. 人物一致性工作台

[检测页](http://192.168.8.231:17178/tools/identity-detection) → [校准页](http://192.168.8.231:17178/tools/identity-calibration)。用户确认处理范围与人物，后台检测、生成候选并复核。所有原片、参考脸、片段、任务与选片记录由 Prism 保存；选用候选只保存选择，不覆盖 H3 原结果。

FaceFusion 地址和参数存于 MongoDB `model_comfigs`，对接无鉴权、无需 API key。独立校准 worker 与检测 worker 协作，不使用 ComfyUI 任务队列。详细字段及限制见 [校准使用与接口](identity-calibration.md)、[检测说明](identity-detection.md)及 [Worker 运维](worker-operations.md)。
