# LumenX Prism 接口文档

新增专题：2026-11-20 [单视频多角色一致性检测 后端接入](2026-11-20-identity-multirole-backend-api.md)，覆盖角色参考图上传与自动裁脸、`/v2/` 检测任务、报告解析及媒体下载。

更新日期：**2026-11-12**。核对依据：当前 `src/lumenx_prism/api.py`、Pydantic请求模型与既有专题文档；包含已部署的H3 Standalone三模式和ComfyUI服务配置接口。本文件是统一入口；参数清单由当前OpenAPI与模型Schema生成，避免沿用旧文档中的能力限制。

新增专题：2026-11-19 [视频抽帧与切分 API｜前端对接](2026-11-19-video-frames-api.md)，覆盖视频查询、上传、精确抽帧、场景检测、后台切分及下载；该能力的最新契约以专题和运行服务 `/openapi.json` 为准。

## 目录

- [1. 地址、职责和能力范围](#overview)
- [2. 通用调用约定](#conventions)
- [3. 常用调用示例](#examples)
- [4. 完整接口目录与参数](#endpoints)
- [5. 请求与嵌套数据结构](#schemas)
- [6. 错误与排队处理](#errors)
- [7. 数据保存和兼容性](#storage)
- [8. 页面与专题索引](#references)

<a id="overview"></a>
## 1. 地址、职责和能力范围

| 项目 | 地址／说明 |
|---|---|
| 231测试环境 | `http://192.168.8.231:17178` |
| 本机开发默认 | `http://127.0.0.1:17178`；以实际启动端口为准 |
| 在线交互文档 | [Swagger UI](http://192.168.8.231:17178/docs) |
| 在线机器定义 | [OpenAPI JSON](http://192.168.8.231:17178/openapi.json) |
| 本次机器定义快照 | [prism-openapi.json](prism-openapi.json) |

Prism为独立AI服务。LumenX经HTTP提交任务、查询状态并下载结果，负责正式项目、权限、正式资产与审批。Prism保存推理任务、输入快照、实验制作数据和媒体，不导入LumenX源码，不使用业务数据库。筛选作品或project_id不是权限校验。

当前可执行：实体提取、分集和制作规划、图片描述润色、Qwen-Image2.1图片生成、分镜文本规划、H3 T2V／FL2VA／图片音频视频参考Ref2VA，同一镜头方案内的视频合并，以及人物一致性检测和单人物校准候选。模型配置可保存text/audio/image/video，并不表示任意模型或独立TTS均已实现。

H3新独立模式使用Standalone标准节点链；按分镜生成和旧独立Ref2VA仍使用原Director模板。新模式实测覆盖T2V、仅首帧、首尾帧以及图片＋视频＋视频原声＋独立音频组合。页面地址`/tools/*`是操作界面，不是生成API。

<a id="conventions"></a>
## 2. 通用调用约定

### 2.1 鉴权与模型凭据

启用服务鉴权并配置服务密钥时，请求头使用：

```http
Authorization: Bearer <Prism服务token>
```

开发环境可通过服务配置关闭鉴权，调用方仍应支持该Header。该token不是OpenAI／模型供应商API key。生成请求不接收供应商密钥或ComfyUI地址；模型来自MongoDB `model_comfigs`，ComfyUI连接和调度策略来自`comfyui_api_config`。配置管理接口用于维护配置，普通生成调用方无需修改它们。配置读取仅返回api_key_set，不回显密钥。

### 2.2 异步任务与幂等

推荐流程：**持久化输入及幂等键 → POST提交 → 保存任务id → 每5秒查询 → 成功后下载结果**。创建任务通常返回202和`Location: /v1/jobs/{id}`；202仅表示受理。批量图片接口返回批次对象，不是一个可以直接轮询的ai_jobs任务；详情见下文。

```http
Content-Type: application/json
Idempotency-Key: <本次逻辑请求唯一标识，建议UUID，1～128字符>
```

同一逻辑请求发生网络超时或响应丢失时，使用原始输入与原key重放。相同key与不同输入返回409；不要换key盲目重提，以免重复生成。真正新的一次生成使用新key。key在任务集合中唯一，不应跨能力或业务操作复用。上传、查询、保存确认等接口是否需要key以完整参数表为准，并非所有POST都要求。

| status | 含义 | 推荐动作 |
|---|---|---|
| queued | 等待执行，可能因GPU、显存、全局暂停或单任务暂缓等待 | 保留id，继续轮询 |
| running | 已领取处理，phase反映当前阶段 | 等待，不重复提交 |
| succeeded | 成功 | 读取result并下载媒体 |
| failed | 失败 | 检查error_code；区分失败、超时和结果未知 |

暂停不是第五种status：`scheduling_paused=true`表示单任务暂缓；全局暂停由GPU控制状态反映。`waiting_reason`和`memory_wait`描述资源等待。不要只看status判断是否已真正开始ComfyUI推理。

独立H3的“重试”和“更新”都保留任务ID和created_at。重试只处理失败视频；更新允许保存新输入版本，运行中先暂存，当前执行完成并释放资源后应用。更新需`X-Input-Revision`，同任务不能跨新旧引擎或跨模式。历史版本保存旧输入与结果，不能把原ID的旧结果当作更新后输入的结果。

### 2.3 返回、媒体与版本

- UUID均传字符串。E01代表一集，C01代表一个场次，S01代表一个镜头，它们不是可混用的数据库UUID。
- 列表接口的过滤／分页各不相同，以对应参数表为准。通用任务列表返回摘要；完整输入、提示词与result请查`GET /v1/jobs/{id}`。
- 生成成功通常在`result.artifacts[]`返回媒体元数据和download_url。分析类任务返回content、suggestion等结构化结果，不保证都有artifacts。
- download_url可能相对或绝对。使用已知Prism Base URL与`/v1/media/{id}/download`也可下载；鉴权开启时下载同样带服务token。
- `execution_timing`为ComfyUI工作流开始至结束的耗时，含模型加载、生成和保存，不含排队；没有上游记录时为空，不用租约时间代替推理耗时。
- revision用于镜头方案、制作规划、模型及服务配置的并发控制；input_revision用于独立H3输入版本。它们属于不同对象，不可相互代替。
- 多数请求模型拒绝额外字段；OpenAPI未表达的跨字段业务校验仍会返回422，例如模式／素材类型不匹配、尺寸乘积超限和镜头时长不匹配。

<a id="examples"></a>
## 3. 常用调用示例

示例JSON中的UUID占位值需要换为真实对象。以下POST会创建真实任务；仅查看文档不会执行它们。

### 3.1 独立提示词生图

`POST /v1/images/generate/jobs`，带Idempotency-Key：

```json
{"prompt_mode":"raw","asset_type":"image","generation_type":"image","name":"雨夜街道","prompt":"雨夜城市街道，霓虹倒影，无人物。","negative_prompt":"人物、文字、水印","width":1344,"height":768,"seed":0,"batch_size":4}
```

raw模式原样使用提示词，不额外加入资产模板或自动润色。API batch_size默认1，页面默认4，建议显式传入。最大4张；尺寸各256～2048、32倍数、总像素≤2097152；最多4张参考图。不能在raw模式同时设置非空description、style或character_card。steps／cfg来自模型配置，不作为此生成请求字段。

资产模式使用`prompt_mode=asset`，asset_type为character／scene／prop，generation_type可为full_body、headshot、three_view、reference_sheet等；三视图需要参考图。完整角色字段见ImageRequest、CharacterCard。

### 3.2 三种H3 Standalone

公共提交：`POST /v1/videos/h3/{mode}/jobs`，mode为t2v／fl2va／ref2va，带Idempotency-Key。通用T2V示例：

```json
{"engine":"standalone","mode":"t2v","name":"清晨办公室","prompt":"integrated_multimodal_description: [Shot 1] A quiet office in warm morning light. The camera slowly pushes in.\noverall_soundscape: Audio: quiet room ambience.\nnon_diegetic_music: N/A","width":1344,"height":768,"duration_seconds":5,"seed":0,"steps":20,"generate_audio":true}
```

| 模式 | 追加字段 | 入口与权重 |
|---|---|---|
| t2v | 不接收任何参考素材 | MiniMaxH3ImageToVideo；Ref2VA UNET |
| fl2va | first_frame_media_id必填，last_frame_media_id可选；均为图片UUID | MiniMaxH3ImageToVideo；专用FL2VA UNET |
| ref2va | 图片、视频、音频至少一种，见下例 | MiniMaxH3ReferenceToVideo；Ref2VA UNET；audio_vae始终连接 |

```json
{"engine":"standalone","mode":"ref2va","prompt":"Use <Picture 1> for identity, <Video 1> for motion, <Audio 1> for sound character.","reference_media_ids":["00000000-0000-4000-8000-000000000001"],"video_references":[{"media_id":"00000000-0000-4000-8000-000000000002","use_audio":false}],"reference_audio_media_ids":["00000000-0000-4000-8000-000000000003"],"width":1344,"height":768,"duration_seconds":5,"steps":20,"seed":0,"generate_audio":true,"ref_image_size":"match"}
```

尺寸为32倍数，总像素≤2,000,000（与图片接口上限不同）；时长4～15秒；种子0～2^53−1；步数1～50。固定24fps、res_multistep、simple、denoise=1。帧数n向上对齐17k+5：5秒→124帧（约5.17秒）、4秒→107帧（约4.46秒）。generate_audio=false输出静音。

Ref2VA最多9张图片、3段视频、3段独立音频。视频use_audio默认false；开启时要求有音轨。图片独立编号Picture，视频独立编号Video；Audio先按启用的视频原声编号，再编号独立音频。输入参考声音用于模型条件生成，不承诺原音频逐字或原样复制。详细六段提示词格式见[H3专题](h3-standalone-api.md)。

FL2VA只给首帧即首帧引导；首尾帧位置固定，不作为Ref2VA的普通参考图列表。

### 3.3 上传参考素材

```bash
curl -sS -F 'file=@reference.png' 'http://192.168.8.231:17178/v1/media'
curl -sS -F 'file=@voice.wav' 'http://192.168.8.231:17178/v1/media/references/audio'
curl -sS -F 'file=@clip.mp4' 'http://192.168.8.231:17178/v1/media/references/video'
```

| 素材 | 限制与处理 |
|---|---|
| 图片 | 单帧PNG/JPEG/WebP，API≤32MiB，独立H3页面≤20MB |
| 音频参考 | ≤32MiB、0.2～15秒；解码后保存32kHz双声道PCM WAV |
| 视频参考 | ≤128MiB、2～15秒；解码后保存24fps H.264 MP4，保留可用音轨，长边≤1344 |

上传返回id及元数据；将id传入生成请求，不能传本机磁盘路径。ffprobe验证流与时长，ffmpeg实际解码并标准化；网络播放列表不作为输入。原文件和推理文件分别留存并记哈希，后续下载默认读取标准化文件。

### 3.4 查询、下载、重试与更新

```bash
curl -sS 'http://192.168.8.231:17178/v1/jobs/<job_id>'
curl -sS 'http://192.168.8.231:17178/v1/media/<media_id>/download' -o result.mp4
curl -sS -X POST -H 'Idempotency-Key: <重试操作唯一标识>' \
  'http://192.168.8.231:17178/v1/jobs/<job_id>/retry-video'
```

更新Standalone输入：`POST /v1/videos/h3/{mode}/jobs/{job_id}/update`，带新的Idempotency-Key、`X-Input-Revision: <当前版本>`，body为完整模式输入；不是局部PATCH。查询版本：`GET /v1/videos/h3/{mode}/jobs/{job_id}/versions`。

常用任务历史过滤：

```http
GET /v1/jobs?type=image_generation&prompt_mode=raw
GET /v1/jobs?type=video_generation&prompt_mode=raw&video_mode=t2v
GET /v1/jobs?type=video_generation&video_mode=fl2va
GET /v1/jobs?type=video_generation&video_mode=ref2va
GET /v1/jobs?type=video_generation&video_mode=director_ref2va
GET /v1/jobs?type=video_generation&status=queued&scheduling_paused=true
GET /v1/gpu/jobs/history?type=video_generation&status=succeeded&name_query=测试
```

raw是提示词模式，不等于H3引擎类型；区分新旧及三种独立模式需用video_mode。不传mode时沿用通用列表范围。图片资产历史可结合work_id、edition_id、episode_ids、asset_type和name_query过滤；旧无关联任务不猜测归属。

### 3.5 作品制作流程

1. `POST /v1/works`保存命名原文（novel／script／story，见WorkCreate）。文本文件由页面读取后传text，不存在作品文件上传API。
2. `POST /v1/works/{id}/breakdown/jobs`建议分集／简报／风格；成功后人工确认，`POST /v1/works/{id}/editions`保存版本。小说章节不自动等同于一集。
3. 选择已确认作品＋方案＋一集，`POST /v1/scripts/plan/jobs`规划场次；成功后`POST /v1/script-plans`确认。集时长预算可修改，内容估时不是实际成片时长。
4. 选一集或多集，`POST /v1/works/{id}/entities/jobs`联合提取，成功后`/entities/confirm`确认身份及外观复用关系。规划和实体提取可以基于同一分集版本迭代，不需要先为每集造一套重复角色。
5. `POST /v1/works/{id}/image-batches`只补缺失资产；批次内部执行自动润色和4候选生成、首张暂选。`GET /v1/works/{id}/image-batches`读取批次；用其中polish_job_id／image_job_id再查通用任务。
6. `POST /v1/script-plans/{plan_id}/scenes/{scene_id}/storyboard/jobs`按场生成分镜；绑定素材并冻结来源上下文。成功后`POST /v1/storyboards`确认镜头方案。
7. `POST /v1/videos/generate/jobs`提交draft_id、revision和shot_id，生成单镜头视频。当前流程仍用Director；新Standalone是独立入口，未自动替换旧镜头生成链。
8. `POST /v1/videos/assemble/jobs`按同一镜头方案合并。selected模式提供按镜头顺序排列的全部video_job_ids；latest_succeeded模式不传候选ID，服务器逐镜头取最新成功候选。

确认类结构应取成功任务的result.content，编辑允许字段后提交；不要手写脱离来源的原文行号或跨作品引用。按场最多180秒／36镜，单镜头4～15秒；无scene_context的独立分镜入口最多45秒／6镜。total_duration须在4×shot_count至15×shot_count之间。客户端应使用按场接口，由服务器构造可信来源上下文。

当前合并只针对同一份镜头方案，要求完整覆盖该方案全部镜头，2～36条，保留音轨；不是任意视频拼接或跨场整集合并，静音候选不满足现有合并接口的音轨要求。合并由CPU worker执行，不受GPU暂停开关影响。

### 3.6 模型和ComfyUI服务配置

普通生成使用默认绑定或model_config_id。实例地址、认证、资源组、启用状态、关联实例、HTTP/执行超时和显存策略放在`comfyui_api_config`；模型的`comfyui_api_config_id`引用它。ComfyUI模型配置不需要重复维护连接信息。文本模型仍在model_comfigs中维护OpenAI兼容连接。

创建服务：`POST /v1/comfyui-api-configs`，详见ComfyApiInput。当前H3门槛空闲30720MiB（30GiB），队首每30秒复查；这是实例配置，不作为生成请求参数。停用服务不会自动停止其ComfyUI进程。

创建／修改模型：`POST/PUT /v1/model-configs[/{id}]`；parameters的字典内容受provider和kind二次校验，见补充结构ChatParameters／ImageParameters／VideoParameters。模型名称不是任意可执行provider的保证；当前ComfyUI图片适配qwen-image-2.1，视频适配现有H3配置。

PUT配置时带当前revision。API key更新留空保留原值；读取接口不回显原文。配置变化可能使已冻结任务报model_config_changed或workflow_changed，应在无相关在途任务时维护，不让调用方自动改配置绕过失败。

GPU管理先暂停领取，再等在途任务和资源锁释放，最后请求/free。单实例释放只检查目标ComfyUI队列，其他离线实例不阻塞它；批量释放仍校验全部已启用实例与关联队列。释放请求成功不代表显存立即回收，需刷新状态。操作不清空队列、不调用interrupt、不删除权重、任务或结果，不因显存充足自动解除单任务暂缓。

<a id="endpoints"></a>
## 4. 完整接口目录与参数

以下覆盖当前OpenAPI中的全部业务API及健康检查。HTTP成功码为正常返回；401/404/409/422/503等运行时错误可能未完整写进OpenAPI responses，见错误章节。响应结构未声明严格Schema的接口，不能据此推断为空响应。

### 4.1 服务与配置摘要

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/health` | 服务健康检查（不代表模型或所有推理实例可用） | 200 |
| GET | `/v1/test-console/config` | 实体提取工具的当前配置摘要 | 200 |

#### `GET /health`

服务健康检查（不代表模型或所有推理实例可用）。

#### `GET /v1/test-console/config`

实体提取工具的当前配置摘要。

### 4.2 通用任务与恢复

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/jobs` | 通用任务列表：摘要、过滤和分页 | 200 |
| GET | `/v1/gpu/jobs/history` | 图片／视频成功和失败历史，排除活动任务 | 200 |
| GET | `/v1/jobs/{job_id}` | 任务详情、原输入、结果和下载链接 | 200 |
| POST | `/v1/jobs/{job_id}/retry-video` | 失败视频原编号重试：先核对旧执行，再恢复或重排 | 200 |
| POST | `/v1/jobs/{job_id}/recover-video` | 恢复失败且结果可能仍在上游的视频查询，不是新建任务 | 200 |
| POST | `/v1/jobs/{job_id}/recover-storyboard` | 复用已保存模型输出重新校验失败分镜，不重新调用模型 | 200 |
| POST | `/v1/jobs/{job_id}/pause` | 暂缓一个queued图片／视频任务，保留编号与顺序 | 200 |
| POST | `/v1/jobs/{job_id}/resume` | 解除单任务暂缓，仍服从全局暂停和资源门槛 | 200 |

#### `GET /v1/jobs`

通用任务列表：摘要、过滤和分页。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `limit` | query | 否 | integer | ≥1；≤100；默认 20 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |
| `status` | query | 否 | enum ["queued", "running", "succeeded", "failed"] / null | — |
| `type` | query | 否 | enum ["entity_extraction", "image_generation", "storyboard_generation", "video_generation", "video_assembly", "image_polish", "script_planning", "work_breakdown", "work_entities"] / null | — |
| `draft_id` | query | 否 | string (uuid) / null | — |
| `revision` | query | 否 | integer / null | — |
| `work_id` | query | 否 | string (uuid) / null | — |
| `edition_id` | query | 否 | string (uuid) / null | — |
| `episode_id` | query | 否 | string / null | — |
| `episode_ids` | query | 否 | string / null | — |
| `asset_type` | query | 否 | enum ["character", "scene", "prop", "image"] / null | — |
| `name_query` | query | 否 | string / null | — |
| `prompt_mode` | query | 否 | enum ["asset", "raw"] / null | — |
| `video_mode` | query | 否 | enum ["t2v", "fl2va", "ref2va", "director_ref2va"] / null | — |
| `scheduling_paused` | query | 否 | boolean / null | — |

#### `GET /v1/gpu/jobs/history`

图片／视频成功和失败历史，排除活动任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `limit` | query | 否 | integer | ≥1；≤100；默认 20 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |
| `status` | query | 否 | enum ["succeeded", "failed"] / null | — |
| `type` | query | 否 | enum ["image_generation", "video_generation"] / null | — |
| `name_query` | query | 否 | string / null | — |

#### `GET /v1/jobs/{job_id}`

任务详情、原输入、结果和下载链接。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

#### `POST /v1/jobs/{job_id}/retry-video`

失败视频原编号重试：先核对旧执行，再恢复或重排。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

#### `POST /v1/jobs/{job_id}/recover-video`

恢复失败且结果可能仍在上游的视频查询，不是新建任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

#### `POST /v1/jobs/{job_id}/recover-storyboard`

复用已保存模型输出重新校验失败分镜，不重新调用模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

#### `POST /v1/jobs/{job_id}/pause`

暂缓一个queued图片／视频任务，保留编号与顺序。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

#### `POST /v1/jobs/{job_id}/resume`

解除单任务暂缓，仍服从全局暂停和资源门槛。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

### 4.3 媒体上传与下载

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/media` | 上传并校验单帧图片，multipart file | 201 |
| GET | `/v1/media/{media_id}/download` | 下载图片、视频或音频二进制 | 200 |
| POST | `/v1/media/references/{kind}` | 上传音频／视频参考并标准化，multipart file | 201 |

#### `POST /v1/media`

上传并校验单帧图片，multipart file。

请求体：`multipart/form-data`，必填；结构：[Body_upload_image_v1_media_post](#schema-body_upload_image_v1_media_post)。

#### `GET /v1/media/{media_id}/download`

下载图片、视频或音频二进制。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `media_id` | path | 是 | string (uuid) | — |

#### `POST /v1/media/references/{kind}`

上传音频／视频参考并标准化，multipart file。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `kind` | path | 是 | enum ["audio", "video"] | — |

请求体：`multipart/form-data`，必填；结构：[Body_upload_h3_reference_v1_media_references__kind__post](#schema-body_upload_h3_reference_v1_media_references__kind__post)。

### 4.4 独立图片与润色

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/images/generate/jobs` | 提交资产模板图片或原始提示词图片任务 | 202 |
| POST | `/v1/images/preview` | 预览实际提示词，不推理、不创建生成任务 | 200 |
| POST | `/v1/images/polish/jobs` | 提交图片描述润色文本任务 | 202 |

#### `POST /v1/images/generate/jobs`

提交资产模板图片或原始提示词图片任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[ImageRequest](#schema-imagerequest)。

#### `POST /v1/images/preview`

预览实际提示词，不推理、不创建生成任务。

请求体：`application/json`，必填；结构：[ImageRequest](#schema-imagerequest)。

#### `POST /v1/images/polish/jobs`

提交图片描述润色文本任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[ImagePolishInput](#schema-imagepolishinput)。

### 4.5 H3 Standalone 三模式

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/videos/h3/{mode}/jobs` | Standalone T2V／FL2VA／Ref2VA，mode须与请求一致 | 202 |
| POST | `/v1/videos/h3/{mode}/jobs/{job_id}/update` | 同模式原编号更新并运行；不能跨新旧引擎／模式 | 200 |
| GET | `/v1/videos/h3/{mode}/jobs/{job_id}/versions` | 当前Standalone任务的输入版本和历史结果 | 200 |

#### `POST /v1/videos/h3/{mode}/jobs`

Standalone T2V／FL2VA／Ref2VA，mode须与请求一致。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `mode` | path | 是 | enum ["t2v", "fl2va", "ref2va"] | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[H3StandaloneInput](#schema-h3standaloneinput)。

#### `POST /v1/videos/h3/{mode}/jobs/{job_id}/update`

同模式原编号更新并运行；不能跨新旧引擎／模式。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `mode` | path | 是 | enum ["t2v", "fl2va", "ref2va"] | — |
| `job_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |
| `X-Input-Revision` | header | 是 | integer | ≥1 |

请求体：`application/json`，必填；结构：[H3StandaloneInput](#schema-h3standaloneinput)。

#### `GET /v1/videos/h3/{mode}/jobs/{job_id}/versions`

当前Standalone任务的输入版本和历史结果。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `mode` | path | 是 | enum ["t2v", "fl2va", "ref2va"] | — |
| `job_id` | path | 是 | string (uuid) | — |

### 4.6 旧版 H3 Ref2VA

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/videos/h3-ref2va-v1/jobs` | 旧独立Ref2VA：Director模板，图片参考 | 202 |
| POST | `/v1/videos/h3-ref2va-v1/jobs/{job_id}/update` | 旧Ref2VA原编号保存新输入版本并运行 | 200 |
| GET | `/v1/videos/h3-ref2va-v1/jobs/{job_id}/versions` | 旧Ref2VA输入版本及历史结果 | 200 |

#### `POST /v1/videos/h3-ref2va-v1/jobs`

旧独立Ref2VA：Director模板，图片参考。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[H3ReferenceInput](#schema-h3referenceinput)。

#### `POST /v1/videos/h3-ref2va-v1/jobs/{job_id}/update`

旧Ref2VA原编号保存新输入版本并运行。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |
| `X-Input-Revision` | header | 是 | integer | ≥1 |

请求体：`application/json`，必填；结构：[H3ReferenceInput](#schema-h3referenceinput)。

#### `GET /v1/videos/h3-ref2va-v1/jobs/{job_id}/versions`

旧Ref2VA输入版本及历史结果。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `job_id` | path | 是 | string (uuid) | — |

### 4.7 作品库与分集

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/works` | 分页查询命名的小说／剧本／故事 | 200 |
| POST | `/v1/works` | 保存命名原文，不直接推理 | 201 |
| GET | `/v1/works/{work_id}` | 读取作品原文 | 200 |
| PATCH | `/v1/works/{work_id}` | 修改作品显示名，不改原文 | 200 |
| POST | `/v1/works/{work_id}/breakdown/jobs` | AI建议分集、项目简报和风格，可手动确认 | 202 |
| GET | `/v1/works/{work_id}/breakdown/jobs` | 作品分集分析记录（最近100条） | 200 |
| GET | `/v1/works/{work_id}/editions` | 列出已确认分集方案 | 200 |
| POST | `/v1/works/{work_id}/editions` | 确认一份成功分集结果，保存不可变分集版本 | 201 |
| GET | `/v1/works/{work_id}/editions/{edition_id}` | 读取某份已确认分集方案 | 200 |
| GET | `/v1/works/{work_id}/editions/{edition_id}/episodes/{episode_id}` | 读取已确认方案中一集的原文与上下文 | 200 |

#### `GET /v1/works`

分页查询命名的小说／剧本／故事。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `limit` | query | 否 | integer | ≥1；≤100；默认 50 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |

#### `POST /v1/works`

保存命名原文，不直接推理。

请求体：`application/json`，必填；结构：[WorkCreate](#schema-workcreate)。

#### `GET /v1/works/{work_id}`

读取作品原文。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

#### `PATCH /v1/works/{work_id}`

修改作品显示名，不改原文。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[WorkRename](#schema-workrename)。

#### `POST /v1/works/{work_id}/breakdown/jobs`

AI建议分集、项目简报和风格，可手动确认。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[BreakdownOptions](#schema-breakdownoptions)。

#### `GET /v1/works/{work_id}/breakdown/jobs`

作品分集分析记录（最近100条）。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

#### `GET /v1/works/{work_id}/editions`

列出已确认分集方案。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

#### `POST /v1/works/{work_id}/editions`

确认一份成功分集结果，保存不可变分集版本。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[EditionConfirm](#schema-editionconfirm)。

#### `GET /v1/works/{work_id}/editions/{edition_id}`

读取某份已确认分集方案。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `edition_id` | path | 是 | string (uuid) | — |

#### `GET /v1/works/{work_id}/editions/{edition_id}/episodes/{episode_id}`

读取已确认方案中一集的原文与上下文。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `edition_id` | path | 是 | string (uuid) | — |
| `episode_id` | path | 是 | string | — |

### 4.8 作品实体与图片批次

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/works/{work_id}/entities/jobs` | 所选多集联合实体提取，参考作品已有实体 | 202 |
| GET | `/v1/works/{work_id}/entities/jobs` | 读取作品的联合提取记录 | 200 |
| POST | `/v1/works/{work_id}/entities/confirm` | 人工确认身份／外观复用关系并写作品素材目录 | 200 |
| GET | `/v1/works/{work_id}/assets` | 查询作品实体外观及跨集出现关系 | 200 |
| POST | `/v1/works/{work_id}/image-batches` | 只补缺失资产：先润色，再每项生成4张，首张暂选 | 202 |
| GET | `/v1/works/{work_id}/image-batches` | 查询作品图片批次（最近50条） | 200 |
| PUT | `/v1/works/{work_id}/assets/{variant_id}/candidate` | 选择某外观的图片候选，携带revision | 200 |
| GET | `/v1/works/{work_id}/production` | 读取本集规划、镜头方案和素材的制作概览 | 200 |

#### `POST /v1/works/{work_id}/entities/jobs`

所选多集联合实体提取，参考作品已有实体。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[EpisodeSelection](#schema-episodeselection)。

#### `GET /v1/works/{work_id}/entities/jobs`

读取作品的联合提取记录。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `edition_id` | query | 否 | string (uuid) / null | — |
| `episode_ids` | query | 否 | string | 默认 "" |

#### `POST /v1/works/{work_id}/entities/confirm`

人工确认身份／外观复用关系并写作品素材目录。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[ConfirmEntities](#schema-confirmentities)。

#### `GET /v1/works/{work_id}/assets`

查询作品实体外观及跨集出现关系。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `edition_id` | query | 否 | string (uuid) / null | — |
| `episode_ids` | query | 否 | string | 默认 "" |

#### `POST /v1/works/{work_id}/image-batches`

只补缺失资产：先润色，再每项生成4张，首张暂选。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[BatchRequest](#schema-batchrequest)。

#### `GET /v1/works/{work_id}/image-batches`

查询作品图片批次（最近50条）。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/works/{work_id}/assets/{variant_id}/candidate`

选择某外观的图片候选，携带revision。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `variant_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[SelectCandidate](#schema-selectcandidate)。

#### `GET /v1/works/{work_id}/production`

读取本集规划、镜头方案和素材的制作概览。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | path | 是 | string (uuid) | — |
| `edition_id` | query | 是 | string (uuid) | — |
| `episode_id` | query | 是 | string | — |

### 4.9 剧本制作规划与按场分镜

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/scripts/plan/jobs` | 分析剧本，生成集／场规划及估时建议 | 202 |
| GET | `/v1/script-plans` | 按作品、分集方案和集查询已保存制作规划 | 200 |
| POST | `/v1/script-plans` | 确认保存成功的制作规划 | 201 |
| GET | `/v1/script-plans/{plan_id}` | 读取制作规划及参考素材检查 | 200 |
| PUT | `/v1/script-plans/{plan_id}` | 修改制作规划，要求revision，旧版留档 | 200 |
| GET | `/v1/script-plans/{plan_id}/scene-jobs` | 查询指定规划版次的按场分镜任务 | 200 |
| POST | `/v1/script-plans/{plan_id}/scenes/{scene_id}/storyboard/jobs` | 按确认规划的某场生成分镜，服务器构造来源上下文 | 202 |

#### `POST /v1/scripts/plan/jobs`

分析剧本，生成集／场规划及估时建议。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[PlanInput](#schema-planinput)。

#### `GET /v1/script-plans`

按作品、分集方案和集查询已保存制作规划。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `work_id` | query | 否 | string (uuid) / null | — |
| `edition_id` | query | 否 | string (uuid) / null | — |
| `episode_id` | query | 否 | string / null | — |

#### `POST /v1/script-plans`

确认保存成功的制作规划。

请求体：`application/json`，必填；结构：[PlanSave](#schema-plansave)。

#### `GET /v1/script-plans/{plan_id}`

读取制作规划及参考素材检查。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `plan_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/script-plans/{plan_id}`

修改制作规划，要求revision，旧版留档。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `plan_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[PlanSave](#schema-plansave)。

#### `GET /v1/script-plans/{plan_id}/scene-jobs`

查询指定规划版次的按场分镜任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `plan_id` | path | 是 | string (uuid) | — |
| `revision` | query | 是 | integer | ≥1 |

#### `POST /v1/script-plans/{plan_id}/scenes/{scene_id}/storyboard/jobs`

按确认规划的某场生成分镜，服务器构造来源上下文。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `plan_id` | path | 是 | string (uuid) | — |
| `scene_id` | path | 是 | string | — |
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[SceneBoardInput](#schema-sceneboardinput)。

### 4.10 镜头方案、视频生成与合并

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| POST | `/v1/storyboards/generate/jobs` | 提交独立短片分镜规划；长剧本推荐按场入口 | 202 |
| POST | `/v1/videos/generate/jobs` | 按已保存镜头方案生成单个镜头视频（旧Director链） | 202 |
| POST | `/v1/videos/assemble/jobs` | 合并同一镜头方案内的全部镜头视频 | 202 |
| GET | `/v1/storyboards` | 查询已保存镜头方案 | 200 |
| POST | `/v1/storyboards` | 从成功分镜任务保存镜头方案 | 201 |
| GET | `/v1/storyboards/{draft_id}` | 读取镜头方案和版次 | 200 |
| PUT | `/v1/storyboards/{draft_id}` | 更新镜头方案并增加版次 | 200 |
| GET | `/v1/storyboards/{draft_id}/shots/{shot_id}/prompt` | 预览指定镜头的H3提示词和参考顺序 | 200 |

#### `POST /v1/storyboards/generate/jobs`

提交独立短片分镜规划；长剧本推荐按场入口。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[BoardInput](#schema-boardinput)。

#### `POST /v1/videos/generate/jobs`

按已保存镜头方案生成单个镜头视频（旧Director链）。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[VideoInput](#schema-videoinput)。

#### `POST /v1/videos/assemble/jobs`

合并同一镜头方案内的全部镜头视频。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[AssemblyInput](#schema-assemblyinput)。

#### `GET /v1/storyboards`

查询已保存镜头方案。

#### `POST /v1/storyboards`

从成功分镜任务保存镜头方案。

请求体：`application/json`，必填；结构：[DraftInput](#schema-draftinput)。

#### `GET /v1/storyboards/{draft_id}`

读取镜头方案和版次。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `draft_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/storyboards/{draft_id}`

更新镜头方案并增加版次。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `draft_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[DraftInput](#schema-draftinput)。

#### `GET /v1/storyboards/{draft_id}/shots/{shot_id}/prompt`

预览指定镜头的H3提示词和参考顺序。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `draft_id` | path | 是 | string (uuid) | — |
| `shot_id` | path | 是 | string | — |

### 4.11 模型配置与绑定

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/model-configs` | 分页查询模型配置与默认绑定 | 200 |
| POST | `/v1/model-configs` | 创建模型配置 | 201 |
| GET | `/v1/model-configs/{config_id}` | 读取模型配置，密钥不回显 | 200 |
| PUT | `/v1/model-configs/{config_id}` | 更新模型配置，携带当前 revision | 200 |
| PUT | `/v1/model-configs/{config_id}/entity-extraction` | 设为实体提取默认模型 | 200 |
| PUT | `/v1/model-configs/{config_id}/image-generation` | 设为图片生成默认模型 | 200 |
| PUT | `/v1/model-configs/{config_id}/storyboard-generation` | 设为分镜／制作规划默认文本模型 | 200 |
| PUT | `/v1/model-configs/{config_id}/video-generation` | 设为视频生成默认模型 | 200 |
| PUT | `/v1/model-configs/{config_id}/image-polish` | 设为图片描述润色默认模型 | 200 |

#### `GET /v1/model-configs`

分页查询模型配置与默认绑定。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `limit` | query | 否 | integer | ≥1；≤100；默认 50 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |

#### `POST /v1/model-configs`

创建模型配置。

请求体：`application/json`，必填；结构：[ModelConfigInput](#schema-modelconfiginput)。

#### `GET /v1/model-configs/{config_id}`

读取模型配置，密钥不回显。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/model-configs/{config_id}`

更新模型配置，携带当前 revision。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[ModelConfigInput](#schema-modelconfiginput)。

#### `PUT /v1/model-configs/{config_id}/entity-extraction`

设为实体提取默认模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/model-configs/{config_id}/image-generation`

设为图片生成默认模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/model-configs/{config_id}/storyboard-generation`

设为分镜／制作规划默认文本模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/model-configs/{config_id}/video-generation`

设为视频生成默认模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/model-configs/{config_id}/image-polish`

设为图片描述润色默认模型。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

### 4.12 ComfyUI 实例与GPU调度

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/comfyui-api-configs` | 读取所有ComfyUI服务配置（包括停用），密钥不回显 | 200 |
| POST | `/v1/comfyui-api-configs` | 登记ComfyUI服务与资源／显存策略 | 201 |
| GET | `/v1/comfyui-api-configs/{config_id}` | 读取一个ComfyUI服务配置 | 200 |
| PUT | `/v1/comfyui-api-configs/{config_id}` | 按revision更新服务；在途任务占用时禁止移动地址／资源组或停用 | 200 |
| GET | `/v1/comfyui/status` | Prism调度、各ComfyUI实际队列、任务来源和显存 | 200 |
| POST | `/v1/gpu/pause` | 暂停领取新的GPU任务，在途任务继续 | 200 |
| POST | `/v1/gpu/resume` | 恢复全局GPU调度，不解除单任务暂缓 | 200 |
| POST | `/v1/comfyui/free` | 所有已启用实例队列空闲后释放缓存，GPU队列须暂停 | 200 |
| POST | `/v1/comfyui/{config_id}/free` | 目标实例队列空闲后释放该进程缓存，GPU队列须暂停 | 200 |

#### `GET /v1/comfyui-api-configs`

读取所有ComfyUI服务配置（包括停用），密钥不回显。

#### `POST /v1/comfyui-api-configs`

登记ComfyUI服务与资源／显存策略。

请求体：`application/json`，必填；结构：[ComfyApiInput](#schema-comfyapiinput)。

#### `GET /v1/comfyui-api-configs/{config_id}`

读取一个ComfyUI服务配置。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

#### `PUT /v1/comfyui-api-configs/{config_id}`

按revision更新服务；在途任务占用时禁止移动地址／资源组或停用。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

请求体：`application/json`，必填；结构：[ComfyApiInput](#schema-comfyapiinput)。

#### `GET /v1/comfyui/status`

Prism调度、各ComfyUI实际队列、任务来源和显存。

#### `POST /v1/gpu/pause`

暂停领取新的GPU任务，在途任务继续。

#### `POST /v1/gpu/resume`

恢复全局GPU调度，不解除单任务暂缓。

#### `POST /v1/comfyui/free`

所有已启用实例队列空闲后释放缓存，GPU队列须暂停。

#### `POST /v1/comfyui/{config_id}/free`

目标实例队列空闲后释放该进程缓存，GPU队列须暂停。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `config_id` | path | 是 | string (uuid) | — |

### 4.13 独立实体提取与审计

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/scripts/extract-entities/history` | 同步实体提取审计历史 | 200 |
| GET | `/v1/scripts/extract-entities/history/{record_id}` | 读取实体提取审计详情 | 200 |
| POST | `/v1/scripts/extract-entities` | 同步实体提取；耗时请求，优先使用异步接口 | 200 |
| POST | `/v1/scripts/extract-entities/jobs` | 提交独立实体提取任务 | 202 |

#### `GET /v1/scripts/extract-entities/history`

同步实体提取审计历史。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `limit` | query | 否 | integer | ≥1；≤100；默认 20 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |
| `status` | query | 否 | enum ["running", "succeeded", "failed"] / null | — |

#### `GET /v1/scripts/extract-entities/history/{record_id}`

读取实体提取审计详情。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `record_id` | path | 是 | string (uuid) | — |

#### `POST /v1/scripts/extract-entities`

同步实体提取；耗时请求，优先使用异步接口。

请求体：`application/json`，必填；结构：[EntityExtractionRequest](#schema-entityextractionrequest)。

声明的成功响应结构：200 [EntityExtractionResult](#schema-entityextractionresult)。

#### `POST /v1/scripts/extract-entities/jobs`

提交独立实体提取任务。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `idempotency-key` | header | 是 | string | 字符≥1；字符≤128 |

请求体：`application/json`，必填；结构：[EntityExtractionRequest](#schema-entityextractionrequest)。

### 4.14 测试样本

| 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|
| GET | `/v1/image-samples` | 按类型、分类或名称查询测试样本 | 200 |
| GET | `/v1/image-samples/{sample_id}` | 读取样本请求和参考素材信息 | 200 |

#### `GET /v1/image-samples`

按类型、分类或名称查询测试样本。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `kind` | query | 否 | enum ["style", "character", "scene", "prop"] / null | — |
| `limit` | query | 否 | integer | ≥1；≤100；默认 100 |
| `offset` | query | 否 | integer | ≥0；≤10000；默认 0 |

#### `GET /v1/image-samples/{sample_id}`

读取样本请求和参考素材信息。

| 参数 | 位置 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|---|
| `sample_id` | path | 是 | string (uuid) | — |


### 作品素材库（2026-11-06）

页面：`/tools/assets`。无需先运行实体提取或确认分集。复用现有作品、资产、外观和媒体集合；作品素材导入不创建虚假的生图任务。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/v1/works/{work_id}/asset-library` | 作品素材分页，kind/q/limit/offset/grouped |
| POST | `/v1/works/{work_id}/assets` | 手动登记资产／外观，必传Idempotency-Key |
| GET / PUT | `/v1/works/{work_id}/assets/{variant_id}/library` | 详情／按revision编辑说明 |
| POST | `/v1/works/{work_id}/assets/{variant_id}/references` | 绑定已上传media_id，带revision、role、label、source_label、select |
| PUT | `/v1/works/{work_id}/assets/{variant_id}/references/selected` | 按revision改选当前图片 |

素材详情增加 generation_input，提供原始raw提示词或明确的描述回退值及作品素材上下文；新任务从提示词生图提交。GET /v1/jobs新增可选variant_id，可与work_id联合筛选同一素材。

图片、音视频沿用现有媒体上传接口；音视频仅作为参考保存，当前封面选图必须是图片。当前选图与原有图像流程兼容，旧任务快照不变。字段与约束见OpenAPI快照及[作品素材库说明](prism-asset-management.md)。

<a id="schemas"></a>
## 5. 请求与嵌套数据结构

此处与上方接口参数配合使用。required来自当前Schema；default_factory产生的空数组／字典等默认值有时不出现在OpenAPI中，不能当成必填。业务跨字段校验见调用示例和专题说明。

<a id="schema-assemblyinput"></a>
### AssemblyInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `draft_id` | 是 | string (uuid) | — |
| `revision` | 是 | integer | ≥1.0 |
| `video_job_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤36 |
| `selection_mode` | 否 | enum ["selected", "latest_succeeded"] | 默认 "selected" |

不接受未定义字段。

<a id="schema-asset"></a>
### Asset

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `kind` | 是 | enum ["character", "scene", "prop"] | — |
| `media_id` | 是 | string (uuid) | — |
| `description` | 否 | string | 字符≤2000；默认 "" |

不接受未定义字段。

<a id="schema-assetneed"></a>
### AssetNeed

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `kind` | 是 | string | 正则^(character\|scene\|prop)$ |
| `description` | 否 | string | 字符≤1000；默认 "" |

不接受未定义字段。

<a id="schema-batchrequest"></a>
### BatchRequest

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `edition_id` | 是 | string (uuid) | — |
| `episode_ids` | 是 | array&lt;string&gt; | 项数≥1；项数≤100 |
| `variant_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤200 |

不接受未定义字段。

<a id="schema-beat"></a>
### Beat

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `start` | 是 | number | ≥0.0；≤15.0 |
| `end` | 是 | number | ≤15.0；>0.0 |
| `action` | 是 | string | 字符≥1；字符≤600 |
| `camera` | 是 | string | 字符≥1；字符≤300 |
| `spatial` | 是 | string | 字符≥1；字符≤500 |
| `audio` | 是 | string | 字符≥1；字符≤500 |
| `handoff` | 是 | string | 字符≥1；字符≤400 |

不接受未定义字段。

<a id="schema-boardcontent"></a>
### BoardContent

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `shots` | 是 | array&lt;[Shot](#schema-shot)&gt; | 项数≥2；项数≤36 |

不接受未定义字段。

<a id="schema-boardinput"></a>
### BoardInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `title` | 否 | string | 字符≥1；字符≤150；默认 "短片实验" |
| `script` | 是 | string | 字符≥1；字符≤30000 |
| `source_entity_job_id` | 否 | string (uuid) / null | — |
| `assets` | 是 | array&lt;[Asset](#schema-asset)&gt; | 项数≥1；项数≤20 |
| `style` | 否 | string | 字符≤2000；默认 "" |
| `aspect_ratio` | 否 | enum ["16:9", "9:16"] | 默认 "16:9" |
| `total_duration` | 否 | integer | ≥8.0；≤180.0；默认 15 |
| `shot_count` | 否 | integer | ≥2.0；≤36.0；默认 3 |
| `scene_context` | 否 | object / null | — |
| `audio` | 否 | 固定 "chinese_dialogue_environment_no_music" | 默认 "chinese_dialogue_environment_no_music" |

不接受未定义字段。

<a id="schema-body_upload_h3_reference_v1_media_references__kind__post"></a>
### Body_upload_h3_reference_v1_media_references__kind__post

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `file` | 是 | string | — |

<a id="schema-body_upload_image_v1_media_post"></a>
### Body_upload_image_v1_media_post

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `file` | 是 | string | — |

<a id="schema-breakdown"></a>
### Breakdown

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `title_suggestions` | 是 | array&lt;string&gt; | 项数≥1；项数≤3 |
| `brief` | 是 | string | 字符≥1；字符≤4000 |
| `story_outline` | 是 | string | 字符≥1；字符≤6000 |
| `shared_context` | 是 | string | 字符≥1；字符≤6000 |
| `style_recommendations` | 是 | array&lt;[StyleSuggestion](#schema-stylesuggestion)&gt; | 项数≥1；项数≤3 |
| `selected_style` | 否 | string | 字符≤2000；默认 "" |
| `episodes` | 是 | array&lt;[EpisodeOutline](#schema-episodeoutline)&gt; | 项数≥1；项数≤100 |
| `warnings` | 否 | array&lt;string&gt; | 项数≤30 |

不接受未定义字段。

<a id="schema-breakdownoptions"></a>
### BreakdownOptions

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `aspect_ratio` | 否 | enum ["16:9", "9:16"] | 默认 "16:9" |
| `episode_duration` | 否 | integer / null | — |
| `style` | 否 | string | 字符≤2000；默认 "" |
| `instructions` | 否 | string | 字符≤3000；默认 "" |

不接受未定义字段。

<a id="schema-charactercard"></a>
### CharacterCard

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `role` | 否 | string | 字符≤200；默认 "" |
| `age_range` | 否 | string | 字符≤100；默认 "" |
| `body_type` | 否 | string | 字符≤300；默认 "" |
| `hairstyle` | 否 | string | 字符≤300；默认 "" |
| `costume` | 否 | string | 字符≤1500；默认 "" |
| `props` | 否 | array&lt;string&gt; | 项数≤12 |
| `immutable_traits` | 是 | array&lt;string&gt; | 项数≥1；项数≤20 |
| `expressions` | 否 | array&lt;string&gt; | 项数≥1；项数≤6 |

不接受未定义字段。

<a id="schema-chatparameters"></a>
### ChatParameters

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `temperature` | 否 | number / null | 默认 null |
| `top_p` | 否 | number / null | 默认 null |
| `max_tokens` | 否 | integer / null | 默认 null |
| `max_completion_tokens` | 否 | integer / null | 默认 null |
| `seed` | 否 | integer / null | 默认 null |
| `response_format` | 否 | object / null | 默认 null |
| `extra_body` | 否 | object / null | 默认 null |

不接受未定义字段。

<a id="schema-comfyapiinput"></a>
### ComfyApiInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `base_url` | 是 | string (uri) | 字符≥1 |
| `resource_group` | 是 | string | 字符≥1；字符≤100；正则^[a-zA-Z0-9_.:-]+$ |
| `enabled` | 否 | boolean | 默认 true |
| `api_key` | 否 | string (password) / null | — |
| `peer_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤8 |
| `optional_peer_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤8 |
| `min_free_vram_mb` | 是 | integer | ≥0.0；≤200000.0 |
| `memory_check_seconds` | 是 | integer | ≥1.0；≤3600.0 |
| `queue_retry_seconds` | 是 | integer | ≥1.0；≤3600.0 |
| `http_timeout_seconds` | 是 | integer | ≥1.0；≤600.0 |
| `poll_seconds` | 是 | number | ≥0.05；≤30.0 |
| `execution_timeout_seconds` | 是 | integer | ≥30.0；≤10800.0 |
| `notes` | 否 | string | 字符≤2000；默认 "" |
| `revision` | 否 | integer / null | — |

不接受未定义字段。

<a id="schema-confirmentities"></a>
### ConfirmEntities

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `source_job_id` | 是 | string (uuid) | — |
| `content` | 是 | [EntityProposals](#schema-entityproposals) | — |

不接受未定义字段。

<a id="schema-dialogue"></a>
### Dialogue

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `delivery` | 否 | enum ["on_screen", "off_screen", "narration"] | 默认 "on_screen" |
| `speaker` | 是 | string | 字符≥1；字符≤100 |
| `text` | 是 | string | 字符≥1；字符≤200 |
| `start` | 是 | number | ≥0.0；≤15.0 |
| `end` | 是 | number | ≤15.0；>0.0 |
| `tone` | 否 | string | 字符≤200；默认 "natural" |

不接受未定义字段。

<a id="schema-draftcharacter"></a>
### DraftCharacter

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 否 | string | 字符≤100；默认 "" |
| `role` | 否 | string | 字符≤200；默认 "" |
| `age_range` | 否 | string | 字符≤100；默认 "" |
| `body_type` | 否 | string | 字符≤300；默认 "" |
| `hairstyle` | 否 | string | 字符≤300；默认 "" |
| `costume` | 否 | string | 字符≤1500；默认 "" |
| `props` | 否 | array&lt;string&gt; | 项数≤12 |
| `immutable_traits` | 否 | array&lt;string&gt; | 项数≤20 |
| `expressions` | 否 | array&lt;string&gt; | 项数≤6 |

不接受未定义字段。

<a id="schema-draftinput"></a>
### DraftInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `source_job_id` | 是 | string (uuid) | — |
| `revision` | 否 | integer / null | — |
| `content` | 是 | [BoardContent](#schema-boardcontent) | — |

不接受未定义字段。

<a id="schema-editionconfirm"></a>
### EditionConfirm

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `source_job_id` | 是 | string (uuid) | — |
| `content` | 是 | [Breakdown](#schema-breakdown) | — |

不接受未定义字段。

<a id="schema-entityextractionrequest"></a>
### EntityExtractionRequest

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `work_context` | 否 | [WorkContext](#schema-workcontext) / null | — |
| `text` | 是 | string | 字符≥1；字符≤80000 |
| `custom_extraction_prompt` | 否 | string | 字符≤30000；默认 "" |

不接受未定义字段。

<a id="schema-entityextractionresult"></a>
### EntityExtractionResult

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `characters` | 是 | array&lt;[ExtractedCharacter](#schema-extractedcharacter)&gt; | — |
| `scenes` | 是 | array&lt;[ExtractedScene](#schema-extractedscene)&gt; | — |
| `props` | 是 | array&lt;[ExtractedEntity](#schema-extractedentity)&gt; | — |

<a id="schema-entityproposal"></a>
### EntityProposal

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `kind` | 是 | enum ["character", "scene", "prop"] | — |
| `name` | 是 | string | 字符≥1；字符≤100 |
| `new_identity_key` | 否 | string | 字符≤100；默认 "" |
| `aliases` | 否 | array&lt;string&gt; | 项数≤20 |
| `description` | 是 | string | 字符≥1；字符≤5000 |
| `identity_traits` | 否 | array&lt;string&gt; | 项数≤20 |
| `costume` | 否 | string | 字符≤1500；默认 "" |
| `variant_name` | 否 | string | 字符≤150；默认 "默认外观" |
| `asset_id` | 否 | string (uuid) / null | — |
| `variant_id` | 否 | string (uuid) / null | — |
| `evidence` | 是 | array&lt;[Evidence](#schema-evidence)&gt; | 项数≥1；项数≤100 |
| `match_reason` | 否 | string | 字符≤1500；默认 "" |

不接受未定义字段。

<a id="schema-entityproposals"></a>
### EntityProposals

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `entities` | 否 | array&lt;[EntityProposal](#schema-entityproposal)&gt; | 项数≤200 |
| `warnings` | 否 | array&lt;string&gt; | 项数≤30 |

不接受未定义字段。

<a id="schema-episode"></a>
### Episode

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 是 | string | 正则^E[0-9]{2,3}$ |
| `title` | 是 | string | 字符≥1；字符≤150 |
| `summary` | 是 | string | 字符≥1；字符≤2000 |
| `target_duration` | 否 | integer / null | — |

不接受未定义字段。

<a id="schema-episodeoutline"></a>
### EpisodeOutline

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 是 | string | 正则^E[0-9]{2,3}$ |
| `title` | 是 | string | 字符≥1；字符≤150 |
| `start_line` | 是 | integer | ≥1.0 |
| `end_line` | 是 | integer | ≥1.0 |
| `summary` | 是 | string | 字符≥1；字符≤3000 |
| `target_duration` | 是 | integer | ≥15.0；≤3600.0 |
| `source_duration` | 否 | integer / null | — |
| `estimated_min` | 否 | integer / null | — |
| `estimated_max` | 否 | integer / null | — |
| `timing_basis` | 否 | string | 字符≤2000；默认 "" |
| `adaptation_notes` | 否 | string | 字符≤3000；默认 "" |

不接受未定义字段。

<a id="schema-episodeselection"></a>
### EpisodeSelection

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `edition_id` | 是 | string (uuid) | — |
| `episode_ids` | 是 | array&lt;string&gt; | 项数≥1；项数≤100 |

不接受未定义字段。

<a id="schema-evidence"></a>
### Evidence

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `episode_id` | 是 | string | — |
| `quote` | 是 | string | 字符≥1；字符≤1000 |

不接受未定义字段。

<a id="schema-extractedcharacter"></a>
### ExtractedCharacter

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 否 | string / null | — |
| `name` | 是 | string | 字符≥1 |
| `description` | 否 | string | 默认 "" |
| `age` | 否 | string / null | — |
| `gender` | 否 | string / null | — |
| `clothing` | 否 | string / null | — |
| `visual_weight` | 否 | integer | ≥1.0；≤5.0；默认 3 |

<a id="schema-extractedentity"></a>
### ExtractedEntity

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 否 | string / null | — |
| `name` | 是 | string | 字符≥1 |
| `description` | 否 | string | 默认 "" |

<a id="schema-extractedscene"></a>
### ExtractedScene

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 否 | string / null | — |
| `name` | 是 | string | 字符≥1 |
| `description` | 否 | string | 默认 "" |
| `time_of_day` | 否 | string / null | — |
| `lighting_mood` | 否 | string / null | — |
| `visual_weight` | 否 | integer | ≥1.0；≤5.0；默认 3 |

<a id="schema-h3referenceinput"></a>
### H3ReferenceInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `prompt_mode` | 否 | 固定 "raw" | 默认 "raw" |
| `name` | 否 | string | 字符≤100；默认 "" |
| `prompt` | 是 | string | 字符≥1；字符≤16000 |
| `reference_media_ids` | 是 | array&lt;string (uuid)&gt; | 项数≥1；项数≤9 |
| `duration_seconds` | 否 | number | ≥4.0；≤15.0；默认 4 |
| `aspect_ratio` | 否 | enum ["auto", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"] | 默认 "16:9" |
| `seed` | 否 | integer | ≥0.0；≤9007199254740991.0；默认 20261016 |
| `steps` | 否 | integer | ≥1.0；≤50.0；默认 20 |
| `output_megapixels` | 否 | number | ≥0.2；≤2.0；默认 1.8 |
| `ref_image_size` | 否 | enum ["匹配输出（推荐）", "最高保真（更慢）"] | 默认 "匹配输出（推荐）" |
| `model_config_id` | 否 | string (uuid) / null | — |

不接受未定义字段。

<a id="schema-h3standaloneinput"></a>
### H3StandaloneInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `engine` | 否 | 固定 "standalone" | 默认 "standalone" |
| `mode` | 是 | enum ["t2v", "fl2va", "ref2va"] | — |
| `prompt_mode` | 否 | 固定 "raw" | 默认 "raw" |
| `name` | 否 | string | 字符≤100；默认 "" |
| `prompt` | 是 | string | 字符≥1；字符≤16000 |
| `width` | 否 | integer | ≥256.0；≤2048.0；默认 1344 |
| `height` | 否 | integer | ≥256.0；≤2048.0；默认 768 |
| `duration_seconds` | 否 | number | ≥4.0；≤15.0；默认 5 |
| `seed` | 否 | integer | ≥0.0；≤9007199254740991.0；默认 0 |
| `steps` | 否 | integer | ≥1.0；≤50.0；默认 20 |
| `generate_audio` | 否 | boolean | 默认 true |
| `first_frame_media_id` | 否 | string (uuid) / null | — |
| `last_frame_media_id` | 否 | string (uuid) / null | — |
| `reference_media_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤9 |
| `reference_audio_media_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤3 |
| `video_references` | 否 | array&lt;[VideoReference](#schema-videoreference)&gt; | 项数≤3 |
| `ref_image_size` | 否 | enum ["match", "max"] | 默认 "match" |
| `model_config_id` | 否 | string (uuid) / null | — |

不接受未定义字段。

<a id="schema-httpvalidationerror"></a>
### HTTPValidationError

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `detail` | 否 | array&lt;[ValidationError](#schema-validationerror)&gt; | — |

<a id="schema-imageparameters"></a>
### ImageParameters

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `workflow` | 否 | 固定 "qwen-image21-v1" | 默认 "qwen-image21-v1" |
| `steps` | 否 | integer | ≥1；≤50；默认 20 |
| `cfg` | 否 | number | ≥1；≤10；默认 1 |
| `resource_group` | 是 | string | 字符≥1；字符≤100；正则^[a-zA-Z0-9_.:-]+$ |
| `peer_base_urls` | 否 | array&lt;string&gt; | 项数≤8 |
| `poll_seconds` | 否 | number | ≥0.05；≤30；默认 2 |
| `queue_retry_seconds` | 否 | integer | ≥1；≤3600；默认 5 |
| `timeout_seconds` | 否 | integer | ≥30；≤7200；默认 1200 |
| `reference_resolution` | 否 | integer | ≥256；≤1536；倍数32；默认 768 |

不接受未定义字段。

<a id="schema-imagepolishinput"></a>
### ImagePolishInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `asset_type` | 是 | enum ["character", "scene", "prop", "image"] | — |
| `name` | 否 | string | 字符≤100；默认 "" |
| `description` | 否 | string | 字符≤6000；默认 "" |
| `style` | 否 | string | 字符≤4000；默认 "" |
| `prompt` | 否 | string | 字符≤12000；默认 "" |
| `character_card` | 否 | [DraftCharacter](#schema-draftcharacter) / null | — |

不接受未定义字段。

<a id="schema-imagerequest"></a>
### ImageRequest

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `prompt_mode` | 否 | enum ["asset", "raw"] | 默认 "asset" |
| `asset_type` | 否 | enum ["character", "scene", "prop", "image"] | 默认 "image" |
| `generation_type` | 否 | enum ["image", "reference_sheet", "full_body", "three_view", "headshot"] | 默认 "image" |
| `name` | 否 | string | 字符≤100；默认 "" |
| `description` | 否 | string | 字符≤6000；默认 "" |
| `prompt` | 否 | string | 字符≤12000；默认 "" |
| `style` | 否 | string | 字符≤4000；默认 "" |
| `negative_prompt` | 否 | string | 字符≤3000；默认 "" |
| `character_card` | 否 | [CharacterCard](#schema-charactercard) / null | — |
| `reference_media_ids` | 否 | array&lt;string (uuid)&gt; | 项数≤4 |
| `model_config_id` | 否 | string (uuid) / null | — |
| `width` | 否 | integer | ≥256.0；≤2048.0；倍数32.0；默认 1344 |
| `height` | 否 | integer | ≥256.0；≤2048.0；倍数32.0；默认 768 |
| `seed` | 否 | integer | ≥0.0；≤9007199254740991.0；默认 0 |
| `batch_size` | 否 | integer | ≥1.0；≤4.0；默认 1 |
| `source_context` | 否 | object&lt;string, string&gt; | 键数≤12 |

不接受未定义字段。

<a id="schema-modelconfiginput"></a>
### ModelConfigInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `kind` | 是 | enum ["text", "speech", "image", "video"] | — |
| `provider` | 是 | string | 字符≥1；字符≤80 |
| `protocol` | 是 | enum ["openai_chat", "openai_audio", "openai_images", "custom_http"] | — |
| `model` | 是 | string | 字符≥1；字符≤200 |
| `base_url` | 否 | string (uri) / null | — |
| `comfyui_api_config_id` | 否 | string (uuid) / null | — |
| `api_key` | 否 | string (password) / null | — |
| `enabled` | 否 | boolean | 默认 true |
| `capabilities` | 否 | array&lt;string&gt; | 项数≤30 |
| `parameters` | 否 | object | — |
| `notes` | 否 | string | 字符≤2000；默认 "" |
| `revision` | 否 | integer / null | — |

不接受未定义字段。

<a id="schema-plancontent"></a>
### PlanContent

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `title` | 是 | string | 字符≥1；字符≤150 |
| `input_kind` | 是 | string | 字符≥1；字符≤100 |
| `style` | 否 | string | 字符≤2000；默认 "" |
| `shared_context` | 是 | string | 字符≥1；字符≤6000 |
| `warnings` | 否 | array&lt;string&gt; | 项数≤30 |
| `asset_catalog` | 否 | array&lt;[AssetNeed](#schema-assetneed)&gt; | 项数≤80 |
| `episodes` | 是 | array&lt;[Episode](#schema-episode)&gt; | 项数≥1；项数≤30 |
| `scenes` | 是 | array&lt;[ScenePlan](#schema-sceneplan)&gt; | 项数≥1；项数≤100 |

不接受未定义字段。

<a id="schema-planinput"></a>
### PlanInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `work_context` | 否 | [WorkContext](#schema-workcontext) / null | — |
| `script` | 是 | string | 字符≥1；字符≤30000 |
| `source_entity_job_id` | 否 | string (uuid) / null | — |
| `style` | 否 | string | 字符≤2000；默认 "" |
| `target_duration` | 否 | integer / null | — |

不接受未定义字段。

<a id="schema-plansave"></a>
### PlanSave

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `source_job_id` | 是 | string (uuid) | — |
| `revision` | 否 | integer / null | — |
| `content` | 是 | [PlanContent](#schema-plancontent) | — |

不接受未定义字段。

<a id="schema-sceneboardinput"></a>
### SceneBoardInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `revision` | 是 | integer | ≥1.0 |
| `assets` | 是 | array&lt;[Asset](#schema-asset)&gt; | 项数≥1；项数≤20 |
| `asset_bindings` | 否 | object&lt;string, string&gt; | 键数≤30 |
| `aspect_ratio` | 否 | string | 正则^(16:9\|9:16)$；默认 "16:9" |

不接受未定义字段。

<a id="schema-sceneplan"></a>
### ScenePlan

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 是 | string | 正则^C[0-9]{2,3}$ |
| `episode_id` | 是 | string | 正则^E[0-9]{2,3}$ |
| `title` | 是 | string | 字符≥1；字符≤150 |
| `start_line` | 是 | integer | ≥1.0 |
| `end_line` | 是 | integer | ≥1.0 |
| `summary` | 是 | string | 字符≥1；字符≤2000 |
| `estimated_duration` | 是 | integer | ≥1.0；≤7200.0 |
| `duration` | 是 | integer | ≥8.0；≤180.0 |
| `shot_count` | 是 | integer | ≥2.0；≤36.0 |
| `timing_basis` | 是 | string | 字符≥1；字符≤1500 |
| `required_assets` | 否 | array&lt;string&gt; | 项数≤30 |
| `screen_contents` | 否 | array&lt;[ScreenContent](#schema-screencontent)&gt; | 项数≤20 |

不接受未定义字段。

<a id="schema-screencontent"></a>
### ScreenContent

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `carrier` | 是 | string | 字符≥1；字符≤100 |
| `description` | 是 | string | 字符≥1；字符≤1000 |
| `source_quote` | 是 | string | 字符≥1；字符≤1500 |
| `overlay_text` | 否 | string | 字符≤500；默认 "" |

不接受未定义字段。

<a id="schema-selectcandidate"></a>
### SelectCandidate

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `job_id` | 是 | string (uuid) | — |
| `media_id` | 是 | string (uuid) | — |
| `revision` | 是 | integer | ≥1.0 |

不接受未定义字段。

<a id="schema-shot"></a>
### Shot

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `id` | 是 | string | 正则^S[0-9]{2,3}$ |
| `title` | 是 | string | 字符≥1；字符≤150 |
| `duration` | 否 | integer | ≥4.0；≤15.0；默认 5 |
| `continuity` | 是 | string | 字符≥1；字符≤1500 |
| `landmarks` | 是 | string | 字符≥1；字符≤1000 |
| `positions` | 是 | string | 字符≥1；字符≤1000 |
| `exited` | 否 | string | 字符≤500；默认 "None" |
| `lighting` | 是 | string | 字符≥1；字符≤500 |
| `hook` | 是 | enum ["visual-joke", "reversal", "suspense", "tender", "chase", "reveal", "callback", "expression-beat"] | — |
| `asset_names` | 是 | array&lt;string&gt; | 项数≥1；项数≤9 |
| `beats` | 是 | array&lt;[Beat](#schema-beat)&gt; | 项数≥1；项数≤30 |
| `dialogue` | 否 | array&lt;[Dialogue](#schema-dialogue)&gt; | 项数≤8 |

不接受未定义字段。

<a id="schema-stylesuggestion"></a>
### StyleSuggestion

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `name` | 是 | string | 字符≥1；字符≤100 |
| `description` | 是 | string | 字符≥1；字符≤1500 |
| `reason` | 是 | string | 字符≥1；字符≤1000 |

不接受未定义字段。

<a id="schema-validationerror"></a>
### ValidationError

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `loc` | 是 | array&lt;string / integer&gt; | — |
| `msg` | 是 | string | — |
| `type` | 是 | string | — |
| `input` | 否 | object | — |
| `ctx` | 否 | object | — |

<a id="schema-videoinput"></a>
### VideoInput

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `draft_id` | 是 | string (uuid) | — |
| `revision` | 是 | integer | ≥1.0 |
| `shot_id` | 是 | string | 正则^S[0-9]{2,3}$ |
| `seed` | 否 | integer | ≥0.0；≤9007199254740991.0；默认 0 |
| `model_config_id` | 否 | string (uuid) / null | — |

不接受未定义字段。

<a id="schema-videoparameters"></a>
### VideoParameters

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `workflow` | 否 | 固定 "h3-ref2va-v1" | 默认 "h3-ref2va-v1" |
| `resource_group` | 是 | string | 字符≥1；字符≤100；正则^[a-zA-Z0-9_.:-]+$ |
| `steps` | 否 | integer | ≥1；≤50；默认 20 |
| `output_megapixels` | 否 | number | ≥0.2；≤2；默认 1.8 |
| `poll_seconds` | 否 | number | ≥0.05；≤30；默认 2 |
| `timeout_seconds` | 否 | integer | ≥30；≤10800；默认 10800 |
| `peer_base_urls` | 否 | array&lt;string&gt; | 项数≤8 |
| `memory_check_seconds` | 否 | integer | ≥1；≤3600；默认 30 |
| `queue_retry_seconds` | 否 | integer | ≥1；≤3600；默认 5 |
| `min_free_vram_mb` | 否 | integer | ≥0；≤200000；默认 24000 |

不接受未定义字段。

<a id="schema-videoreference"></a>
### VideoReference

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `media_id` | 是 | string (uuid) | — |
| `use_audio` | 否 | boolean | 默认 false |

不接受未定义字段。

<a id="schema-workcontext"></a>
### WorkContext

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `work_id` | 是 | string (uuid) | — |
| `edition_id` | 是 | string (uuid) | — |
| `episode_id` | 是 | string | 正则^E[0-9]{2,3}$ |

不接受未定义字段。

<a id="schema-workcreate"></a>
### WorkCreate

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `title` | 是 | string | 字符≥1；字符≤150 |
| `kind` | 是 | enum ["novel", "script", "story"] | — |
| `text` | 是 | string | 字符≥1；字符≤80000 |
| `filename` | 否 | string | 字符≤255；默认 "" |

不接受未定义字段。

<a id="schema-workrename"></a>
### WorkRename

| 字段 | 必填 | 类型／取值 | 默认／约束 |
|---|---|---|---|
| `title` | 是 | string | 字符≥1；字符≤150 |
| `revision` | 是 | integer | ≥1.0 |

不接受未定义字段。

<a id="errors"></a>
## 6. 错误与排队处理

HTTP错误通常为`{"detail":{"code":"错误码"}}`；字段校验为422及detail数组，包含loc/msg/type。个别业务错误带context。异步任务失败仍可通过HTTP200查到任务，须检查status=failed及error_code；HTTP200不是生成成功。

| 现象／错误 | 处理 |
|---|---|
| 401 unauthorized | 核对Prism服务token，不使用模型key代替 |
| 422字段／模式校验 | 核对路径mode与body.mode、UUID、尺寸、素材类型和数量、原文来源 |
| 409 idempotency_conflict | 原key对应另一份输入，先核对客户端持久化记录 |
| input_revision_conflict／storyboard_revision_conflict | 重新读取当前对象版本，审阅后提交，不能盲目覆盖 |
| scene_assets_missing／素材检查错误 | 查询本集素材及规划reference_review，明确绑定物理素材；屏幕内容需绑定显示载体，不必每个电子文档都生成独立道具图 |
| model_not_configured／model_config_disabled | 维护端检查Mongo配置和默认绑定，调用方不自行改.env或复制密钥 |
| model_config_changed／workflow_changed | 原任务冻结配置或模板与当前不一致，维护者审阅后处理，不自动换版本重放 |
| comfy_nodes_missing／comfy_model_missing | 服务实例缺入口节点或模板指定权重，先核对配置与安装 |
| comfy_prompt_rejected／comfy_execution_failed | 查看任务、工作流与上游执行记录，不直接新建大量任务 |
| comfy_execution_timeout／execution_outcome_unknown | 任务可能仍在上游，失败视频用retry-video先核对结果；保留ID，不重复推理 |
| queued＋waiting_for_memory | 显存未满足实例门槛，队首按memory_check_seconds重查；暂停的任务不会自动放行 |
| queued＋scheduling_paused | 人工暂缓，明确恢复单任务后才具备调度资格 |
| GPU全局暂停 | 新图片／视频任务仍可入库排队，文本分析与CPU合并继续 |
| h3_reference_decode_failed／duration_invalid | 核对素材可解码性和时长；不只修改扩展名 |
| 503 job_store_unavailable／model_config_unavailable | 可能为数据库或配置不可用；恢复后先重试GET，POST沿用原幂等键 |

服务端的所有错误码并非上述有限列表。保留完整HTTP响应、任务ID、输入版本和时间供排查。调用方本地等待超时不取消任务，也不自动恢复GPU、重启服务或修改模型配置。

<a id="storage"></a>
## 7. 数据保存和兼容性

| 存储 | 用途 |
|---|---|
| ai_jobs | 任务输入、状态、提示词、配置／工作流快照、上游prompt_id、执行耗时、结果 |
| ai_media＋Prism媒体目录 | 媒体元数据、哈希；文件本地保存，不把媒体二进制塞入任务文档 |
| ai_job_input_versions | 独立H3不可变输入版本、旧结果及待应用更新 |
| entity_extraction_runs | 既有同步提取和任务镜像审计；不代替ai_jobs任务状态 |
| model_comfigs | 模型配置及默认绑定，沿用既有集合拼写 |
| comfyui_api_config | ComfyUI连接、认证、资源组、启用与超时／显存策略 |
| ai_runtime_controls／ai_resources | 持久化暂停／维护状态及物理GPU资源锁 |
| prism_works／prism_work_editions | 命名原文和已确认分集方案 |
| prism_work_assets／prism_work_variants／prism_entity_confirmations | 作品实验身份、外观／服装、素材选择、跨集复用与确认记录 |
| prism_image_batches | 只补缺失资产的批次和子任务关联 |
| script_plans／script_plan_revisions | 确认制作规划及修改留档 |
| storyboard_drafts | 已保存镜头方案与版次 |

以上位于Prism自己的lumenx_prism库，不是LumenX正式资产库。外部业务方应保存任务ID并回收需要的媒体文件。暂无统一删除、取消推理、任意任务重跑、跨场整集合并或独立TTS生成接口；不能根据页面文案自行拼出此类URL。

旧实体提取同步接口、旧图片资产接口、旧Director Ref2VA均保留。新旧H3历史可按video_mode分开；不自动迁移旧任务到Standalone。现有LumenX进程内AI兼容代码不属于本项目接口迁移范围。

<a id="references"></a>
## 8. 页面与专题索引

| 页面路径 | 用途 |
|---|---|
| /tools/works | 作品库、原文与分集确认 |
| /tools/assets | 作品素材库、上传导入、视角／服装及选图历史 |
| /tools/scripts | 剧本制作规划 |
| /tools/entities | 素材／实体提取与确认 |
| /tools/images | 作品资产图像制作 |
| /tools/prompt-images | 独立提示词生图 |
| /tools/storyboards | 按场分镜制作 |
| /tools/videos | 按镜头生成视频 |
| /tools/h3-t2v | Standalone T2V |
| /tools/h3-fl2va | Standalone首帧／首尾帧 |
| /tools/h3-ref2va | Standalone图片／视频／音频参考 |
| /tools/h3-ref2va-v1 | 旧Director图片参考视频 |
| /tools/identity-detection | 人物一致性检测 |
| /tools/identity-calibration | 单人物校准、节选与参考脸更换 |
| /tools/merges | 同一镜头方案的视频合并 |
| /tools/comfyui | GPU／ComfyUI任务管理 |
| /tools/models | 模型配置与绑定 |

专题文档保留历史背景；当前接口字段、已接入能力和三模式范围以本总文档及在线OpenAPI为准。

- [独立提示词生图](prompt-images-api.md)
- [H3 Standalone三模式](h3-standalone-api.md)
- [旧独立Ref2VA及输入版本](h3-ref2va-v1.md)
- [视频制作与合并](video-production.md)
- [剧本制作规划](script-planning.md)
- [作品库](work-library.md)
- [作品实体和素材制作](work-production.md)
- [图片描述润色](image-polish.md)
- [ComfyUI任务管理](comfyui-control.md)
- [人物一致性检测](identity-detection.md)
- [人物一致性校准](identity-calibration.md)
- [Worker 运行与维护](worker-operations.md)

文档核对：本文件的接口清单应与同目录prism-openapi.json的HTTP路径和方法一一对应；快照未填写真实token、供应商密钥或数据库连接串。在线版本后续变化时，应以部署版本的/openapi.json与对应代码重新生成字段清单，并复核手写业务规则。

## 人物一致性检测（开发测试）

测试页为 `/tools/identity-detection`。先用模型配置接口登记已运行的 InsightFace Server，配置 `kind=video`、`provider=insightface`、`protocol=custom_http`、服务 Base URL 和 InsightFace 服务 API key。测试页从下拉列表选择已启用的模型，供应商密钥保存在模型配置中。

`POST /v1/videos/identity-detection/jobs` 返回 202，要求 `Idempotency-Key`。请求包含 `video_media_id`、`reference_media_id`、`model_config_id` 和可选 `threshold`（0～1，默认 0.4）。已有视频媒体支持最长 150 秒（标准化后的容器/音轨舍入允许 0.05 秒误差）。测试页手动上传使用独立 `POST /v1/videos/identity-detection/media`，请求为 multipart `file`，要求服务鉴权，视频 2～150 秒、最多 128 MB，返回 201 和媒体信息。标准化时保留整段时长，不截断为 15 秒；原 H3 参考视频入口仍保留 2～15 秒规则。也可直接使用 H3 Ref2VA 已生成的视频。参考图有多张脸时，按 `center_largest` 选取面积减去两倍中心距离平方得分最高的一张。结果中的 `reference_selection` 记录检出数量和选中框。

由独立 identity-worker 每秒抽样一帧，通过 InsightFace `/v1/detect` 和 `/v1/compare` 判断。用 `GET /v1/jobs/{job_id}` 查询结果。`samples` 为抽样点和相似度，`anomaly_intervals` 为抽样估算区间，采样状态为 matched、suspected_mismatch、no_face 或 unscorable_face；多脸通过 face_boxes 逐张记录。多人样本逐张比对，只有达到阈值的最高分人脸标绿。成功结果的 `artifacts` 包含带框 MP4，页面并排展示送检原片和标注视频。框按采样时间生成，区间精度受采样间隔限制。此接口提供人物一致性校准流程的检测结果。


## 人物一致性校准（第一版）

页面 `/tools/identity-calibration`，先选择成功的检测任务，再确认处理范围和实际参考脸。创建任务仍只使用同一个异步接口：

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/v1/videos/identity-calibration/jobs` | 创建校准候选任务，202，必需 Idempotency-Key |
| GET | `/v1/jobs?type=identity_calibration` | 筛选分页历史 |
| GET | `/v1/jobs/{id}` | 查询状态、阶段、原片/候选和前后检测 |
| GET | `/v1/videos/identity-calibration/jobs/{id}/failure` | 只读诊断失败原因，识别历史任务的显存不足 |
| PUT | `/v1/videos/identity-calibration/jobs/{id}/choice` | 保存 original/candidate 选择 |
| POST | `/v1/media` | 上传新参考脸，multipart file，复用现有媒体接口 |

必填 `source_detection_job_id`、`model_config_id`、`single_subject_confirmed=true`。可选 `clip={start_seconds,end_seconds}` 节选一个 2～150 秒连续片段，可选 `reference_media_id` 更换为已保存的单人参考脸（最多 20 MiB），裁剪时可加 `reference_crop={original_media_id,box}` 保存原图和像素范围。两者均不传则兼容旧整段请求；任一指定时重新检测实际处理视频，再进行 FaceFusion 校准。候选复核始终使用同一实际参考脸、检测模型版本及阈值。

FaceFusion 配置来自 MongoDB `model_comfigs`，`kind=video`、`provider=facefusion`、`protocol=custom_http`；API key 留空，外部调用无鉴权。独立 calibration-worker 编排任务，identity-worker 处理检测子任务。队列间隙可能显示 queued，须结合 `calibration_state.stage` 查看进度；不受 ComfyUI 暂停控制。

结果 `original_video_media_id` 在节选模式指原片节选，`source_video_media_id` 保留完整来源，`source_range` 保存原片起止时间。`baseline_detection_job_id` 指实际比较的原片/片段检测；`reference_media_id` 是实际使用的参考脸，`source_reference_media_id` 是源检测原图。选择候选只保存记录，不覆盖 H3 原片，不自动拼回完整视频。

当前无校准重试和取消接口。等待超时不等于取消外部任务；恢复输入及刷新不会自动提交。人物脸部修复效果须人工验收，任务成功不代表身份校准已合格。

字段、合并请求示例、错误及运维见 [校准说明](identity-calibration.md)，机器定义见 [OpenAPI 快照](prism-openapi.json)。
