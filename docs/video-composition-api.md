# 独立视频合成 API｜后端联调文档

更新：2026-11-24。代码与231测试环境部署完成；119项相关回归通过，其中17项合成专项测试。复用现有S12五镜头的真实CPU合成验收已完成：345帧、24fps、14.375秒，原片音轨保留，独立完整解码复核通过；本次没有重新进行模型推理。该结论是技术验收，人工播放效果尚待用户确认。

## 服务与分工

Base URL：`http://192.168.8.231:17178`。在线定义：`/openapi.json`与`/docs`。启用鉴权时，提交、查询和媒体下载均携带`Authorization: Bearer <服务token>`；token由部署方提供，不是模型密钥。

Prism API校验并保存任务，立即返回202；231的text-worker通过现有持久化任务领取机制，在CPU执行FFmpeg。没有新增Redis/Celery，不使用ComfyUI或推理GPU。该任务保存在`ai_video_composition_jobs`，使用专用查询接口，不会显示为GPU排队任务。

业务后端负责批次、分镜顺序、采用版本、暂停继续提交和重做决策；Prism只执行一次给定清单的合成。旧`/v1/videos/assemble/jobs`仍保留分镜草稿约束，不受本次改动影响。

## 1 提交

```http
POST /v1/video-compositions/jobs
Content-Type: application/json
Idempotency-Key: <业务合成任务ID>:<输入版本>
Authorization: Bearer <服务token>
```

```json
{
  "name": "S12风格化整片",
  "clips": [
    {"media_id": "<镜头1视频UUID>"},
    {"media_id": "<镜头2视频UUID>"}
  ],
  "audio": {
    "mode": "source_track",
    "source_video_media_id": "<原始整片UUID>"
  },
  "context": {"pipeline_task_id": "<业务任务编号>", "version_id": "v1"}
}
```

占位符须替换为真实UUID。所有素材先进入Prism媒体库；这里只接受媒体编号，不接收文件路径、外部URL或FFmpeg参数。可使用TeleStyle结果中`role=generated_video`的媒体编号；示例中两段只是展示结构，不代表两段长度能匹配完整S12音轨。

| 字段 | 要求 |
|---|---|
| name | 可选，默认“视频合成”，1～150字符 |
| clips | 必填，1～36项，数组顺序就是播放顺序；允许有意重复同一媒体 |
| clips[].media_id | 必填，Prism视频媒体UUID |
| audio | 必填，明确指定声音方式 |
| audio.mode | source_track、clip_tracks或mute |
| audio.source_video_media_id | 仅source_track必填，其他模式禁止填写 |
| context | 可选，最多12项字符串映射，用于业务关联 |

限制：所有片段为同尺寸、偶数宽高、24fps恒定帧率；原尺寸保留，不自动裁切、缩放、变速、淡化或消除重叠。输出画面总长不超过720秒，最终文件不超过1GiB，单个输入检查不超过1GiB及20000帧，尺寸像素总数不超过4096×4096；仍受实际CPU、内存及空间可用性约束。媒体上传入口有自己的更小限制，不能用合成上限推断上传上限。

视频内部统一libx264、yuv420p、CRF20、fast、2个编码线程。边界按实际解码帧数/24确定，不使用MP4容器经过舍入的时长，因此保持严格的帧数与播放顺序。

前置规格检查会解码/检查媒体，POST虽然不等待合成完成，但校验不是零耗时；调用方应设置足够HTTP超时。上传和输入管理复用[抽帧切分接口](2026-11-19-video-frames-api.md)。

## 2 声音规则

- `source_track`：丢弃片段声音，使用指定原视频的音轨。原视频画面时长须与合成画面匹配，音轨起止范围也按画面首PTS核对，允许误差不超过1/24秒；原片必须有音轨。保留时间偏移语义、统一到48kHz立体声AAC；过长或过短音轨明确报错，不把错误声音强行塞进成片。
- `clip_tracks`：按片段顺序拼各自音轨；没有声音的片段补等长静音。统一48kHz立体声PCM，每帧对应2000个音频采样，再统一编码一次AAC，避免逐段AAC编码延迟累积。
- `mute`：输出无音轨。

重排、裁切或只选部分镜头后，不应直接使用完整原片音轨。调用方选择匹配的声音方式，Prism不猜测业务意图。

## 3 返回及查询

提交成功202，响应含`id`、`status=queued`、`phase=queued`、输入快照、请求与`result=null`。`Location`为专用查询地址。

```http
GET /v1/video-compositions/jobs/{job_id}
Authorization: Bearer <服务token>
```

```json
{
  "id": "<合成任务UUID>",
  "type": "video_composition",
  "status": "succeeded",
  "phase": "finished",
  "error_code": null,
  "result": {
    "artifacts": [
      {"id": "<成片媒体UUID>", "role": "composed_video", "download_url": "/v1/media/<成片媒体UUID>/download"},
      {"id": "<报告媒体UUID>", "role": "report", "download_url": "/v1/media/<报告媒体UUID>/download"}
    ],
    "review_required": true
  }
}
```

此为精简结构，真实响应可能有更多字段。按role读取，不依赖数组下标。状态为queued、running、succeeded、failed；phase包括validating、encoding、concatenating、muxing、checking、publishing、saving、finished、failed，仅用于展示。排队/运行时result可为空。

建议每5秒查询，终态停止；不以该间隔推断完成时间。下载复用`GET /v1/media/{media_id}/download`。报告包含输入指纹、片段顺序与帧数、配置版本、输出规格、声音方式、FFmpeg版本与处理耗时。完成不等于人工效果通过，画面评审由调用方记录。

同幂等键同载荷返回同一任务，包括已成功或失败任务；同键不同载荷409。HTTP超时后原键原载荷重试或查询已知任务，不用新键盲重做。明确决定重新合成时用新键；当前没有专用retry、强制取消或回调接口。

worker通过租约与心跳恢复崩溃后的在途任务。有持久化结果检查点时复用既有产物；崩溃发生在检查点之前可能重新执行CPU编码，不重新调用任何模型。过期worker不能更新新领取者的任务结果，临时文件与发布产物分离。

## 4 错误

同步业务错误通常是`{"detail":{"code":"composition_dimensions_mismatch"}}`；字段校验422的detail可能为数组。执行失败通过任务`status=failed`与`error_code`返回，不一定表现为查询HTTP失败。

| code | 含义/处理 |
|---|---|
| composition_cfr24_required | 先准备24fps恒定帧率视频，不能只改帧率标签 |
| composition_even_dimensions_required | 当前H264输出要求偶数尺寸 |
| composition_dimensions_mismatch | 所有片段必须同尺寸 |
| composition_duration_exceeded | 合计画面超过720秒 |
| composition_source_audio_missing | source_track原视频无音轨；改用mute或合适音源 |
| composition_source_duration_mismatch | 原视频画面时间不匹配 |
| composition_source_audio_timing_mismatch | 原音轨起止与目标时间线不匹配 |
| composition_output_too_large | 输出超过1GiB |
| composition_frame_count_mismatch / composition_output_spec_invalid | 编码或最终帧数、尺寸、帧率、时长检查失败 |
| composition_output_audio_invalid | 最终音轨或音轨时间检查失败 |
| composition_processing_failed | 编码等执行异常，检查CPU worker日志 |
| composition_job_not_found | 任务不存在，404 |
| media_content_changed / media_disk_full | 输入已改变或可用空间不足 |
| idempotency_conflict | 同键不同输入，409；修正调用方版本与键 |

其他媒体类型、文件不可读、CPU视频处理范围错误沿用已有媒体与抽帧接口错误。没有自动降质或修改输入后重试。

## 5 测试、日志及部署

本地17项合成专项测试涵盖有声/无声/静音、混合音轨、S12五段帧数、画面顺序、非零PTS、规格不匹配、音源错误、幂等、租约恢复/丢失、输入变化、FFmpeg失败、API鉴权。连同相关接口89项以及worker、切分与旧合成30项，共119项通过。测试使用CPU生成小样片，不调用推理模型。

231已重启API与text-worker加载代码；未重启ComfyUI或GPU worker。旧API与worker备份：`/data/aigc/lumenx-prism/run/deploy-backups/video-composition-20261124/`。回退前先停止领取并等待当前CPU合成完成，再恢复API/worker；新任务集合和新模块保留，防止丢记录。

真实验收复用201已有S12五镜头结果，上传到Prism后经新接口合成，并复用原片声音；未启动新推理。已后台启动，尚未在本轮持续等待确认结果。在231查看：

```bash
tail -f /data/aigc/lumenx-prism/run/video-composition-s12-v1/experiment.log
```

- `COMPOSITION_SUBMITTED <id>`：任务已提交，可用新接口查询。
- `VIDEO_COMPOSITION_S12_COMPLETE`：真实S12合成及345帧、24fps、14.375秒技术检查完成。
- `VIDEO_COMPOSITION_S12_FAILED`：本轮验收失败，查看异常和同目录result.json（存在时）。

同目录state.json保留上传媒体编号、任务ID与完成后的成片编号。服务日志：`/data/aigc/lumenx-prism/logs/text-worker.log`，标记`VIDEO_COMPOSITION_STARTED/COMPLETE/FAILED job=...`。后续用户通知后再核验真实结果，不把后台进程已启动当成验收已通过。

## 2026-11-24 真实输入报告序列化修复

首轮任务`43baf778-2953-59d2-8eb4-a5ccb7c80890`失败，原因为输入媒体快照包含MongoDB读取出的datetime，保存JSON技术报告时未转换为可序列化类型。视频编码、画面及声音规格检查已执行通过，但报告发布失败，因此不能将该轮任务标记为成功。

已使用jsonable_encoder将日期等字段转换为JSON类型；测试媒体补上真实created_at，并增加日期报告回归。修复后合成专项18项，加上worker/切分/旧合成共48项相关测试通过。231仅更新合成模块与验收脚本、重启空闲text-worker，未重启ComfyUI或GPU worker。

旧失败任务与日志保留。重试复用此前已上传的五段视频，不重新下载/上传，不调用模型；新的显式尝试使用v2幂等键，已后台启动。查看231上的新日志：

```bash
tail -f /data/aigc/lumenx-prism/run/video-composition-s12-v2/experiment.log
```

同目录state.json保存新任务编号及retry_of旧任务编号，result.json与report.json在相应步骤完成后保存。完成标记仍为VIDEO_COMPOSITION_S12_COMPLETE，失败为VIDEO_COMPOSITION_S12_FAILED。本轮修复部署后未持续查询后台结果，不提前认定真实验收已通过。

## S12真实合成验收完成

用户通知后台完成后，已复核任务查询、报告及实际下载成片：

- 任务：`9f9fed38-ffbb-5d10-8e91-5cdab82b2ef7`，`status=succeeded`、`phase=finished`。
- 成片媒体：`2fe17b81-3857-5881-99b8-4dddde6c4c0c`；[查看/下载成片](http://192.168.8.231:17178/v1/media/2fe17b81-3857-5881-99b8-4dddde6c4c0c/download)。启用鉴权时仍需服务token。
- 输入五段分别49、76、69、116、35帧，输出345帧、480×832、24fps，画面时长14.375秒。
- 原片音轨已装回：48kHz、双声道，音频与画面均从0开始，时长同为14.375秒。
- 报告记录CPU处理耗时5.433秒（不含此前下载、上传及排队），完整解码无报错。
- 报告中日期字段已正确转换为JSON字符串。旧失败任务与日志仍保留。

以上确认接口和真实合成技术链路通过，不把已有TeleStyle画风评审自动转为本次拼接成片的人工验收；还需观看镜头衔接与声音。未新增模型推理，代码尚未提交Git。
