# H3 Standalone：T2V / FL2VA / Ref2VA

参考来源：ComfyUI Manager 的 `docs/minimax-h3-standalone-api.md`；提示词结构参考 MiniMax-H3 的 `skills/h3-prompt-writing`。真实节点输入已与 231 `/object_info` 核对。所有模式在 Prism 内异步执行，不调用本机模型。

## 页面和模式

| 页面 | 模式 | 入口节点 | 固定模板及权重 |
|---|---|---|---|
| `/tools/h3-t2v` | 无图文生音视频 | MiniMaxH3ImageToVideo | h3-t2v-standalone-v1.json；Ref2VA UNET |
| `/tools/h3-fl2va` | 首帧引导，或首尾帧插值 | MiniMaxH3ImageToVideo | h3-fl2va-standalone-v1.json；FL2VA UNET |
| `/tools/h3-ref2va` | 图片、音频、视频参考 | MiniMaxH3ReferenceToVideo | h3-ref2va-standalone-v1.json；Ref2VA UNET |

入口节点是接收提示词和素材、输出 conditioning 与 latent 的节点。用户不需要填写节点 ID；后端按模式确定节点和权重，并连接统一采样、音视频解码和输出链。Ref2VA 的 audio_vae 是必需的模型连接，不等于必须提供参考音频。

旧 `/tools/h3-ref2va-v1` 与 `/v1/videos/h3-ref2va-v1/jobs` 仍使用原 Director 模板及原参数，旧记录不迁移、不自动重新生成。新旧任务历史分开；任务重试仍按原模板快照校验。新模式只影响独立工具，按分镜生成的视频仍走旧版已验证模板。

## 请求参数

新建：`POST /v1/videos/h3/{mode}/jobs`，mode 为 `t2v`、`fl2va`、`ref2va`。

请求头 `Idempotency-Key` 必填；沿用 Prism 服务鉴权。返回 202，Location 指向 `/v1/jobs/{id}`。相同 key 与相同输入返回原任务，不重复生成；不同输入返回 409。

```json
{
  "engine": "standalone",
  "mode": "t2v",
  "prompt_mode": "raw",
  "name": "办公室清晨",
  "prompt": "integrated_multimodal_description: [Shot 1] ...\noverall_soundscape: Audio: quiet office ambience.\nnon_diegetic_music: N/A",
  "width": 1344,
  "height": 768,
  "duration_seconds": 5,
  "seed": 0,
  "steps": 20,
  "generate_audio": true
}
```

| 字段 | 规则 |
|---|---|
| name | 可选，最多100字 |
| prompt | 原样传入，非空，最多16000字；不自动润色 |
| width / height | FL2VA 同时省略时取首帧原尺寸，也可同时设置（每边 2～4096）。T2V / Ref2VA 默认 1344×768，每边 256～2048、32 倍数，总像素不超过 2,000,000 |
| duration_seconds | 默认 5。FL2VA 接收 0.04～15 秒，最终按整帧输出；T2V / Ref2VA 接收 4～15 秒 |
| output_fps | 仅 FL2VA 接收，整数 1～120。显式指定时按目标时长精确导出；4 秒以下省略时用 24 fps，旧的 4 秒以上请求省略时沿用原有帧数对齐行为 |
| seed | 0～9007199254740991整数 |
| steps | 1～50整数，默认20 |
| generate_audio | 默认true；false断开CreateVideo音轨，不要求输出有音轨 |
| model_config_id | 可选；默认取MongoDB视频模型绑定；服务地址与密钥不由页面传入 |
| ref_image_size | match（默认）或max，Ref2VA参考图片精度 |

24 fps、res_multistep、simple、denoise=1 保持模板推荐值。帧数计算：`n=max(5,round(seconds*24)); n+=((5-n%17)%17)`。5秒对应124帧（约5.17秒），4秒对应107帧（约4.46秒），8秒对应192帧，15秒对应362帧。来源文档部分示例（5秒73帧、8秒124帧）与其公式不一致，Prism使用实际节点要求，不沿用错误示例。页面显示对齐预期，最终时长读取生成媒体。

FL2VA 精确导出将 `duration_seconds × output_fps` 四舍五入为目标帧数，至少一帧；提供尾帧时至少两帧。H3 仍按 24 fps 和 17k+5 帧网格推理。导出时重采样到目标帧数，并在请求的宽高上保存。开启声音时音轨随成片时长调整。短于 4 秒属于测试范围。示例中省略宽高，首帧若为 832×480，成片即为 832×480、25 fps、58 帧、2.32 秒。

```json
{
  "mode": "fl2va",
  "prompt": "[Shot 1] A continuous transition between the reference frames.",
  "first_frame_media_id": "00000000-0000-4000-8000-000000000103",
  "last_frame_media_id": "00000000-0000-4000-8000-000000000160",
  "duration_seconds": 2.32,
  "output_fps": 25
}
```

### 尺寸与 MP 对照

MP 按 `宽 × 高 ÷ 1,000,000` 计算。参考 [ComfyUI Manager 的 H3 参数表](../../comfyui-manager/docs/minimax-h3-standalone-api.md) §6.2；源表除以1,048,576，本文同时列出该标注，避免混淆。

| 源表标注 | 横屏尺寸 | 交换宽高后的竖屏尺寸 | 实际 MP（十进制） |
|---|---|---|---|
| 0.5 | 960 × 544 | 544 × 960 | 0.522240 |
| 0.98（源表推荐） | 1344 × 768 | 768 × 1344 | 1.032192 |
| 1.2 | 1504 × 832 | 832 × 1504 | 1.251328 |
| 本地测试尺寸 | 1536 × 864 | 864 × 1536 | 1.327104 |

- 768×1344 是接近9:16的竖屏；864×1536 是严格9:16。32倍数对齐后允许近似画幅，不必为严格比例增加像素。
- 新版 API 由 width/height 控制真实输出尺寸，不读取提示词中的“2K”来设置分辨率。修改尺寸时，应同步修正提示词里冲突的分辨率或画幅描述，剧情、动作、对白及参考图编号保持不变。
- 仅凭MP不能准确估算完成时间，还取决于帧数、步数、参考素材数量、模型加载和显存状态。

### T2V

不能传参考素材。按三段提示词结构填写 `integrated_multimodal_description`、`overall_soundscape`、`non_diegetic_music`。

### FL2VA

在通用字段上增加 `first_frame_media_id`（必填图片 UUID）和 `last_frame_media_id`（可选图片 UUID）。首帧对应0秒；尾帧对应生成结束；只给首帧即首帧引导。不接收音频、视频或一般参考图列表。首尾帧位置固定，不与Ref2VA图像引用混用。

### Ref2VA

在通用字段上增加：

```json
{
  "mode": "ref2va",
  "reference_media_ids": ["图片UUID"],
  "video_references": [{"media_id": "视频UUID", "use_audio": true}],
  "reference_audio_media_ids": ["音频UUID"],
  "ref_image_size": "match"
}
```

图片最多9张，视频最多3段，独立音频最多3段；至少一种素材，素材UUID不得重复。use_audio 默认false；true要求视频带音轨。图片按列表编号 `<Picture 1>`；视频按列表编号 `<Video 1>`。音频标签按节点真实处理顺序：启用原声的视频依次占用 `<Audio N>`，再编号独立音频。页面展示最终标签，改变视频原声开关后要核对提示词引用。

参考提示词采用六段结构：subject_definitions、summary、retention_analysis、detailed_description、overall_soundscape、non_diegetic_music。提示词中声明每个素材提供的身份、场景、动作或声音；不会自动复制参考原声到输出，模型按条件重新生成声音。

## 上传与媒体

- 图片沿用 `POST /v1/media` multipart file，页面限制每张20MB。
- 音频：`POST /v1/media/references/audio` multipart file，最多32MiB，0.2～15秒，支持WAV/MP3/FLAC/OGG/M4A等可解码容器。
- 视频：`POST /v1/media/references/video` multipart file，最多128MiB，2～15秒，支持MP4/WebM/MOV等可解码容器；输入画面不超过4096²像素。
- 不能只改扩展名绕过检查：ffprobe验证流和时长、ffmpeg实际解码与转码，失败返回422。禁用播放列表和网络输入协议。
- 音频标准化为32kHz双声道PCM WAV；视频标准化为24fps H.264 MP4，保留可用音轨并限制长边1344、不放大小素材。只做CPU媒体处理，不在开发机器运行模型。
- MongoDB `ai_media`保存元数据；原始文件和实际推理素材均存Prism媒体目录，分别记录source_sha256和sha256。任务冻结规范化素材ID、哈希、顺序和视频原声选项。
- worker上传素材到ComfyUI input目录，使用LoadImage、LoadVideo+GetVideoComponents、LoadAudio，按照对应类型接线；不把调用者文件路径或任意节点图交给ComfyUI。
- `GET /v1/media/{id}/download`下载标准化素材或生成结果。

## 任务、重试和输入版本

- `ai_jobs`继续作为唯一任务状态源，type为video_generation；request保存engine=standalone和mode，workflow_snapshot保存版本与哈希，execution保存实际工作流、ComfyUI prompt_id及耗时。
- 查询：`GET /v1/jobs/{id}`；列表：`GET /v1/jobs?type=video_generation&prompt_mode=raw&video_mode=t2v`，video_mode可为t2v、fl2va、ref2va或director_ref2va（旧独立页面）。不传则沿用原列表范围。
- 重试：原 `POST /v1/jobs/{id}/retry-video`，失败任务先核对在途执行，再按原输入恢复或重排，编号与顺序不变。
- 更新：`POST /v1/videos/h3/{mode}/jobs/{id}/update`，完整输入、Idempotency-Key和X-Input-Revision必填；同任务不能跨模式/跨新旧引擎更新，冲突返回409。
- 版本：`GET /v1/videos/h3/{mode}/jobs/{id}/versions`，旧版输入与结果保存在ai_job_input_versions。更新进行中任务时先存待执行版本，当前执行完成并释放资源后再应用。
- 各视频模式共用独立 `video-worker`；与 `image-worker` 共用资源组锁、FIFO、显存等待、全局暂停和单任务暂缓机制；不因新模式自动解除暂停。GPU显存门槛沿用MongoDB运行配置。
- 生成结果保存到Prism本地，通过任务result.artifacts中的下载地址回收；不自动写入LumenX正式资产。

## 231 功能联调记录（2026-11-04）

四项均通过 Prism 异步任务接口提交并由 GPU worker 完成，结果为640×384、24fps、约4.459秒、带双声道音轨的MP4。输入目标4秒、20步；使用占位素材验证接线与数据闭环，不作为画质或身份一致性验收。耗时取ComfyUI execution_start至execution_success，含模型加载和保存，不含排队。

| 模式 | 任务编号 | 实际工作流耗时 | 结果 |
|---|---|---|---|
| T2V | 73646ed4-5a7e-405f-96ef-2d9f68761446 | 83.317秒 | 成功，含音轨 |
| FL2VA 首帧 | 39092b4b-a8e1-473b-9fb5-fc83ce042b61 | 77.196秒 | 成功，专用FL2VA权重 |
| FL2VA 首尾帧 | fe46999c-0988-4b66-9950-37fc2ab66aa3 | 78.405秒 | 成功，专用FL2VA权重 |
| Ref2VA 图片＋视频＋视频原声＋独立音频 | fecf6916-ca49-47f6-9fa2-c0a7bcd5b52b | 91.909秒 | 成功，四类条件同时接入 |

回归测试：314项通过、1项跳过。浏览器模拟联调验证三页上传、提交、历史隔离、输入恢复、参考排序操作和390px窄屏无横向溢出；单独验证只有音频参考时示例不生成不存在的图片/视频标签。真实推理仅在231执行。部署采用GPU worker完成在途任务后平滑更新，保留原有暂缓任务。
