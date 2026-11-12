# 人物一致性校准：使用与接口

更新：2026-11-12。以下描述当前第一版；页面入口、接口和 worker 已接入 231 测试环境。

## 使用

入口：`/tools/identity-calibration`。在人物一致性检测的成功结果中点击校准入口，或在校准页选择成功的检测任务。

1. 核对原视频、人物参考脸；默认处理整段，也可在视频下方选择“节选片段”。填写起止秒数或用当前播放位置设点，预览后确认处理范围内只出现同一人物。
2. 参考脸默认沿用原检测图片；可上传新的清晰单人脸图片，立即预览，可拖动框选并点击“使用框选人脸”；“重置为原图”还原当前照片，“恢复原检测参考脸”切回源检测图片。换图会清除人物确认，提交时图片保存为 Prism 媒体。选择 FaceFusion 配置与处理参数后提交。
3. 页面受理后即可操作；校准 worker 先保存节选片段并提交独立检测，检查通过后再上传 FaceFusion、查询外部任务、回收候选及再次检测。未换图的整段模式继续复用原检测；换图时整段也必须重新检测。
4. 比较原片与候选、前后报告，下载检查；明确选择保留原片或选用候选。**不会覆盖 H3 原结果**。

恢复输入还原原视频、节选范围、处理参数及本任务实际保存的参考脸，不自动提交，也不会自动勾选人物确认。修改范围会清除人物确认并将目标参考帧重置为 0。处理成功不等于身份改善，抽样评分供辅助判断。

### 何时重新检测

| 处理方式 | 校准前的检测 | 前后比较使用的参考脸 |
|---|---|---|
| 整段＋沿用原图 | 复用源检测结果 | 原检测参考脸 |
| 整段＋更换参考脸 | 使用新图重新检测整段 | 新参考脸 |
| 节选＋沿用原图 | 保存节选后重新检测片段 | 原检测参考脸 |
| 节选＋更换参考脸 | 保存节选后使用新图检测片段 | 新参考脸 |

校准后均对候选再次检测。新检测检查不通过时不会提交 FaceFusion。页面支持直接拖动框选参考人脸。多人照片和三栏卡可在本页裁脸，点击“使用框选人脸”后，下面的预览才是实际送检图片。请选择同一人物的清晰身份参考，不把改发型、换装或完整角色重建作为换脸能力承诺。

## 接口

### 创建校准任务

`POST /v1/videos/identity-calibration/jobs`，必需 `Idempotency-Key`，返回 202 和普通 Prism 任务对象。

```json
{
  "source_detection_job_id": "<成功检测任务 UUID>",
  "model_config_id": "<FaceFusion 配置 UUID>",
  "single_subject_confirmed": true,
  "name": "单人镜头校准",
  "pixel_boost": "512x512",
  "enhance_face": false,
  "reference_frame_number": 0,
  "reference_face_distance": 0.3
}
```

`pixel_boost` 为 256x256 或 512x512；距离 0～1，步长 0.05；默认 `reference_frame_mode=auto`，从检测采样中选择单脸面积最大的一帧，面积相同时优先靠近片段中间；不会固定使用开头的第 0 帧。`manual` 模式使用 `reference_frame_number`，从 0 开始，必须小于处理视频帧数；节选时相对片段计数，而非原视频。后端读取已保存的检测输入、视频/参考脸 SHA 和模型版本。源检测必须成功，配置版本须一致。未换图的整段模式在提交时检查旧报告；节选或换图模式在受理后检查新检测结果。实际参考图多脸、视频采样多脸、无可用目标脸均会停止流程；节选不因范围外的其他人拦截。

网络重试使用原 key 和原请求；创建新的校准候选才使用新 key。失败任务不提供直接重跑接口；另建前先核实外部是否仍在运行。

### 可选更换参考脸

先通过现有 `POST /v1/media` 上传图片（multipart `file`），再在校准请求中传 `reference_media_id`。本功能只接收不超过 20 MiB 的 PNG/JPEG/WebP 图片，不传则沿用源检测参考脸。原检测任务和原图不修改。

```json
{"reference_media_id":"<新参考脸媒体 UUID>"}
```

新图可以与 `clip` 同时使用。只要指定新参考脸，就对实际处理视频新建检测任务，再交给 FaceFusion；候选复核使用同一张新图、同一模型与阈值。无脸、多脸或新检测失败时停止，原报告不能拿来与新脸直接比较。恢复输入会加载保存的新图，不要求重新选择本地文件，不自动提交。

整段换图检测阶段为 `reference_detection`，子任务编号保存到 `calibration_state.reference_detection_job_id`；节选换图复用片段检测。结果 `reference_media_id` 指实际使用的参考脸，`source_reference_media_id` 保留源检测参考图编号；裁剪结果还返回 `reference_crop` 来源。恢复原参考脸只改变当前表单，既有任务记录仍保留原来的选图。

### 参考脸裁剪与恢复

在原图上拖动框选，保留额头、下巴及少量边缘，再点击“使用框选人脸”。只画框不会改变实际参考图；下方预览显示实际提交的图片。再次框选始终基于该照片原图，不对上一次小图重复裁剪。

原图、裁剪图分别通过现有 `POST /v1/media` 保存。创建校准任务时追加：

```json
{
  "reference_media_id": "<裁剪图媒体 UUID>",
  "reference_crop": {
    "original_media_id": "<裁剪前原图 UUID>",
    "box": {"x": 20, "y": 30, "width": 240, "height": 280}
  }
}
```

`box` 为原图像素坐标，按浏览器正常显示方向（含 JPEG EXIF 旋转）记录。后端校验原图存在、边界和裁剪图尺寸；原图 SHA 随任务快照保存。`reference_crop` 必须同时提供 `reference_media_id`；未裁剪的旧请求保持兼容。

恢复历史任务会载入裁剪前原图、原框位置及实际裁剪图，不自动提交。换照片、应用裁剪和重置均清除人物确认；旧任务未存裁剪来源时只恢复已有图片，不猜测原框。裁剪后仍须新检测，不能绕过无脸或多脸检查。

### 可选节选参数

在同一创建接口中追加 `clip`，不新增提交接口：

```json
{"clip":{"start_seconds":9,"end_seconds":13}}
```

时间相对原检测视频，必须显式填写起止，范围在原视频内，片段长 2～150 秒。不传或传 null 保持原有整段模式和幂等兼容；改变范围视为新请求，需要新 key。

后台用 FFmpeg 精确重编码截取，保存新媒体与来源区间，保留尺寸和音轨有无。不能使用按关键帧直接复制的方式，以免混入范围前的人物。节选是一次额外编码；不声称画质或音频逐字节无损。该步骤由独立校准 worker 执行，不阻塞提交接口。

片段必须重新检测，不能从原报告裁几个采样点充当新检测。片段检测失败、无可用目标脸或采样多人时停止，不提交 FaceFusion。只有一个连续片段，不自动拼回原片。

### 节选并换图：合并请求示例

上传新图获得媒体 ID 后，一次提交即可启动后续步骤：

```json
{
  "source_detection_job_id": "<成功检测任务 UUID>",
  "model_config_id": "<FaceFusion 配置 UUID>",
  "reference_media_id": "<已保存的新参考脸 UUID>",
  "clip": {"start_seconds": 9, "end_seconds": 13},
  "single_subject_confirmed": true,
  "name": "单人物片段校准",
  "pixel_boost": "512x512",
  "enhance_face": false,
  "reference_frame_number": 0,
  "reference_face_distance": 0.3
}
```

`clip` 和 `reference_media_id` 均可省略或为 null，兼容旧整段请求及幂等记录；修改范围、图片或处理参数后应作为新的一次校准提交。服务只读取已保存媒体，不接受客户端磁盘路径。

### 查询与结果

- `GET /v1/jobs?type=identity_calibration&limit=6&offset=0`：筛选分页列表，支持普通任务状态过滤。
- `GET /v1/jobs/{id}`：完整输入、状态、`calibration_state` 和结果。父任务在步骤间重新入队，因此 `queued` 不代表外部还没处理；同时读取阶段。
- 阶段：`extracting / segment_detection / reference_detection / uploading / submitting / facefusion / downloading / candidate_detection / completed`。
- `calibration_state.segment`、`segment_detection_job_id` 保存节选媒体及新检测子任务，重启后继续，不重复创建已保存子任务；`calibration_state` 保存外部任务 ID、外部状态/执行秒数、候选和候选检测任务 ID。FaceFusion 等待与实际执行耗时不是同一概念。
- 成功 `result` 含候选 `artifacts`、原片/参考脸 ID、原片及候选检测 ID、`before`、`after`、`review_required=true`。节选新增 `source_video_media_id`（完整来源视频）、`source_range`（原片起止秒数）、`baseline_detection_job_id`（实际对比的原片或节选检测）。`original_video_media_id` 在节选模式指节选媒体，整段模式仍指原视频。`before/after` 采样时间相对处理视频，换算原片时间时加 `source_range.start_seconds`。
- `GET /v1/media/{id}/download` 下载原片或候选。

### 历史失败原因诊断

`GET /v1/videos/identity-calibration/jobs/{id}/failure`：只读查询失败校准任务的具体原因，返回 `job_id`、`code`，识别上游 GPU 分配错误时带 `external_error_code` 和命中的错误标记 `evidence`。不提交推理，不改变原任务状态或编号。仅失败的校准任务可查询，否则 409。

新任务失败时，worker 将显存错误保存为 `facefusion_insufficient_vram`，页面显示“FaceFusion 显存不足，导致任务失败”，提示等待 GPU 资源空闲后恢复输入并重新提交。历史任务仅记录通用失败时，页面通过上述接口读取该外部任务的日志补充诊断；日志读取超时、配置已更改或没有明确显存证据时，保留原有失败提示。

识别范围包括明确的 CUDA out-of-memory、`CUBLAS_STATUS_ALLOC_FAILED` 和 `CUDNN_STATUS_ALLOC_FAILED`。其他 CUDA 错误或 CPU 内存不足不会被当作 GPU 显存不足。不会自动换卡、清理其他进程或自动重跑。

### 保存选片

`PUT /v1/videos/identity-calibration/jobs/{id}/choice`：

```json
{"choice":"candidate"}
```

取值 `original` 或 `candidate`，仅成功的校准任务可保存。记录于 `calibration_choice`（选择、媒体 ID、时间），可以再改；节选模式选择 original 代表保留原片节选，不代表已拼回完整原片。不修改任何原视频或 H3 输入版本。

### 检测输入来源

原检测接口新增可选 `source`，旧请求兼容：

```json
{"origin":"h3","h3_job_id":"<UUID>","input_revision":1,
 "reference_media_ids":["<UUID>"],"original_reference_media_id":"<UUID>",
 "picture_number":1,"character_name":"人物名",
 "crop_box":{"x":0,"y":0,"width":256,"height":256}}
```

手动上传使用 `origin=upload`，不填 H3 任务、版本或 Picture 序号；无裁剪可省略 `crop_box`。后端校验 H3 视频版本归属、有序图片和选中序号、原图与裁剪边界。旧任务不反推来源。

## 配置与运维

FaceFusion 配置使用 `kind=video`、`provider=facefusion`、`protocol=custom_http`，模型为 `hyperswap_1a_256` 或 `inswapper_128_fp16`；服务地址必须显式填写。运行参数默认 HTTP 超时 60 秒、总等待 7200 秒、轮询 3 秒。配置只保存在 MongoDB `model_comfigs`，不写死连接地址；**API key 留空，调用不发送鉴权头**。

可在模型配置页维护，或执行辅助脚本（地址替换为部署值）：

```bash
python scripts/configure_facefusion.py --prism-url http://<prism>:17178 --facefusion-url http://<facefusion>:7871
python scripts/prismctl.py restart api
python scripts/prismctl.py start calibration-worker
python scripts/prismctl.py status
```

现有 `identity-worker` 负责候选检测；两者都需运行。校准 worker 使用 `--capabilities calibration`，不占用图片/视频 ComfyUI worker。日志追加保存于 `logs/calibration-worker.log`、`logs/identity-worker.log` 和 `logs/api.log`，常用命令见 [Worker 运维](worker-operations.md)。外部推理日志仍在 FaceFusion 服务。

`calibration_wait_timeout` 不表示已取消外部执行；`facefusion_connection_retry` 表示可重试连接等待。外部失败记录 `external_error_code`；候选检测失败记录子任务编号与错误。不要用新幂等键绕过未知状态。


## 排查失败

| 错误 | 处理建议 |
|---|---|
| `calibration_clip_out_of_bounds` | 起止秒数必须位于源视频内，片段不少于 2 秒 |
| `calibration_single_reference_required` | 在本页框选目标人脸，点击“使用框选人脸”后再提交 |
| `calibration_multiple_people_unsupported` | 将处理范围缩小到单人物片段 |
| `calibration_target_face_missing` | 检查处理范围是否能清楚看到目标脸 |
| `calibration_reference_detection_failed` / `calibration_segment_detection_failed` | 检查对应检测子任务及 `error_context.child_error_code`；尚未调用 FaceFusion |
| `calibration_detection_config_changed` / `model_config_changed` | 配置已变更，不能混用旧报告；用当前配置重新检测或另建任务 |
| `facefusion_insufficient_vram` | 显存分配失败，等待 GPU 资源空闲后恢复输入重新提交 |
| `facefusion_execution_failed` | 查看 `calibration_state.external_job_id` 和 `external_error_code`，再查 FaceFusion 日志 |
| `calibration_wait_timeout` | 先核实外部任务是否仍运行；超时不会自动取消外部推理 |

失败任务可以恢复输入后调整并新建；当前没有校准重试或取消接口，也不提供 ComfyUI 暂停联动。恢复输入、重载视频及刷新任务都不会自动提交校准。

## 验证记录与效果边界

已通过真实 4 秒单人视频完成「原片检测 → FaceFusion → 候选保存 → 候选检测」。校准任务编号 `10de761f-3e52-4530-bea7-5f603c16117b`，外部执行约 37.5 秒；原片 4 秒、候选 4.032 秒，均为 768×1344 且带音轨。页面真实媒体预览与 18 个导航入口验证通过，未保存任何选片选择。

该短片原本没有明显偏脸，因此只作为接口联调证据，不作为偏脸修复质量验收。Mock 回归另外覆盖异常和重试路径；真实偏脸需用户提供或确认片段后单独评测。


### 节选功能联调

已在 231 用已保存原片第 9～13 秒跑通节选、片段独立检测、FaceFusion、候选回收和再次检测。任务 `67c8a836-a57e-4b90-93f4-38a02420d02a`，原片节选 4 秒，候选 4.032 秒，外部执行约 18.4 秒；完整原片仍保留，未替用户选片。真实页面验证了当前位置设点和预览在终点停止。效果验收仍以人工观看为准。


### 更换参考脸验证

自动化回归覆盖整段／节选换图、新旧图片归属、前后检测使用同一新图、新检测失败时不调用 FaceFusion、旧请求幂等兼容。浏览器回归覆盖新图预览、恢复原图、保存后恢复新图和换图清除人物确认。231 真实页面完成选图与还原的只读检查，未为换图另提交真实推理任务；不能把这些检查写成新参考脸修复效果已验收。

裁剪验证：浏览器回归覆盖反向拖动框选、应用裁剪、原图重置、原图与裁剪图分别保存、历史框位置和实际参考图恢复；后端回归覆盖裁剪边界、尺寸不符及手机照片 EXIF 方向。


### 自动目标参考帧

新提交默认 `reference_frame_mode=auto`；需要指定时可切换 `manual` 并填写 `reference_frame_number`。节选和换图会使用对应的新检测报告选帧，前后冗余、无脸或背影片段不作为自动参考。实际选择持久化到 `calibration_state.target_reference`，包含帧号、片段相对秒数和选择依据；页面同时显示换算后的原片时间，网络重试沿用已保存选择。

这是按每秒检测采样中单脸面积选择的启发式规则，不等于清晰度模型或连续身份跟踪，不能保证 FaceFusion 与 InsightFace 的检出结果完全相同；实际替换效果仍需人工验收。不会回退为全脸替换。历史已保存请求缺少模式时保留原手动帧行为，恢复历史后可自行开启自动模式再提交新任务；既有结果不自动重跑。
