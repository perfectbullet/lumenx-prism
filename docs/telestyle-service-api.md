# TeleStyle视频风格迁移基础服务

2026-11-24复核：基础代码、开发页面和测试环境部署完成。S12镜头3任务已成功，人工评审为accepted；这证明该样本的单镜头链路可用，不作为所有素材、完整视频编排或生产上线已完成的结论。

## 使用入口与范围

- 开发页面：http://192.168.8.231:17178/tools/video-style-transfer
- API说明：http://192.168.8.231:17178/docs
- 任务管理：http://192.168.8.231:17178/tools/comfyui
- 工作流：`src/lumenx_prism/workflows/telestyle-video-v1.json`。

后台为201的`comfyui-telestyle-201`，GPU0；Prism API及video-worker运行于231测试环境。沿用现有进程管理和ComfyUI容器，本次未新建Prism Docker镜像。推理工作流、视频读写节点和宿主部署由comfyui-manager维护。

第一版输入为单镜头源视频和与起点对齐的风格化首帧。输出尺寸通过`resolution_preset`选择（见下表），保留源恒定帧率及帧数；输入限定17～116帧，VFR不接受。尺寸适配采用按比例缩放并补边；图片比例与源片偏差过大时拒绝，人物与构图对齐需要用户勾选确认。高级参数产生实验配置，不覆盖基线。无自动首帧制图、双重锚定、人脸保护或自动画质评分。

可以从已有“视频测试用例”选择素材，或上传文件，也可以填写已有Prism媒体UUID。源片、首帧及结果都保存在Prism媒体库，不要求后端访问201文件路径。视频上传上限128MiB，图片32MiB；支持的容器会经过解码和规格验证，不按扩展名判断有效。

## 后端调用顺序

### 上传输入

所有`/v1/style-transfer/*`接口沿用Prism服务鉴权。以下示例的`TOKEN`由部署方提供；开发环境可按现有设置关闭鉴权。

```bash
API=http://192.168.8.231:17178
curl -H "Authorization: Bearer $TOKEN" \
  -F 'file=@source.mp4' "$API/v1/style-transfer/media?kind=video"
curl -H "Authorization: Bearer $TOKEN" \
  -F 'file=@stylized_first_frame.png' "$API/v1/style-transfer/media?kind=image"
curl -H "Authorization: Bearer $TOKEN" "$API/v1/style-transfer/profiles"
```

记下返回的两个`id`。profile由MongoDB模型配置和ComfyUI实例引用解析，当前为`telestyle-video-s12-baseline-v1`，默认12步、CFG1、DPM++、seed42、bf16、fast_mode及VAE分块开启。

### 输出尺寸（2026-11-27）

| resolution_preset | 横屏源视频 | 竖屏源视频 |
|---|---|---|
| `auto_480`（API默认） | 832×480 | 480×832 |
| `auto_576`（页面新任务默认，待实测画质/显存） | 1024×576 | 576×1024 |
| `legacy_portrait` | 480×832 | 480×832 |

尺寸按源视频方向决定，源视频与参考图统一等比例缩放补边。增强档画布像素比历史档增加约48%；不代表已通过最长片段或画质验收。采样参数沿用历史任务165175de-5e04-4005-ae07-31f42b10a79e的12步/DPM++/CFG1/BF16/fast_mode/tiling。

任务保存不可变`output_spec`，读帧、首帧、编码、对照视频、结果校验使用同一宽高。历史无尺寸字段的任务按固定480×832解释；恢复原输入时也恢复历史尺寸。只开放表内档位，不接受任意宽高。

### 提交和查询

```http
POST /v1/style-transfer/jobs
Authorization: Bearer <TOKEN>
Idempotency-Key: <业务任务ID>:<输入版本>
Content-Type: application/json
```

```json
{
  "name": "镜头3风格迁移",
  "source_video_media_id": "<video_uuid>",
  "stylized_first_frame_media_id": "<image_uuid>",
  "profile_id": "telestyle-video-s12-baseline-v1",
  "seed": 42,
  "resolution_preset": "auto_576",
  "audio_mode": "preserve_source",
  "first_frame_aligned": true,
  "context": {"pipeline_task_id": "<业务任务ID>", "shot_id": "S12-03"}
}
```

尖括号内容需要替换为实际值。响应202包含`id`，Location指向任务查询接口。`overrides`可选，允许steps、cfg、scheduler、fast_mode、enable_tiling；首版不开放未验证的任意尺寸与所谓“风格强度”。

| 方法与路径 | 作用 |
|---|---|
| `GET /v1/style-transfer/jobs/{id}` | 状态、阶段、输入、实际参数、任务ID与结果 |
| `GET /v1/style-transfer/jobs?limit=20&offset=0` | 任务列表和分页 |
| `POST /v1/style-transfer/jobs/{id}/recover` | 查回已提交执行或恢复已生成结果下载，不重新提交推理 |
| `PUT /v1/style-transfer/jobs/{id}/review` | 保存`quality_status`及`notes`人工评价 |
| `GET /v1/style-transfer/runtime` | 资源组及OOM熔断状态 |
| `POST /v1/style-transfer/runtime/reset` | 资源组无占用、ComfyUI无任务时恢复准入，不自动重试失败任务 |
| `GET /v1/media/{id}/download` | 下载输入、MP4或JSON报告 |

## 结果与状态

统一状态为queued、running、succeeded、failed、cancelled；phase记录上传、推理、下载等阶段。生成成功后的`result.artifacts`包括三种role：

- `generated_video`：风格化MP4。
- `comparison_video`：左原片／右生成的MP4。
- `report`：JSON技术报告，含参数、输入哈希、版本、帧数、耗时和资源观察记录。

有源音轨且选择preserve_source时保留，源片无音轨时正常输出无声视频；mute表示静音。内部补帧裁回源帧数；输出尺寸、帧数、fps、音轨和完整解码均检查。

`quality_status`初始为pending_review；人工观看后可保存accepted或rejected。生成时的技术报告是不可变记录，最新人工评价以任务顶层quality_status和review_notes为准。执行成功不自动代表画质通过。

报告中的显存是通过ComfyUI轮询取得的整卡用量观察值，可能包含缓存和其他进程；观察到的最高值不是精确进程峰值。系统内存峰值尚未自动采集，不把空闲快照当作推理最低资源需求。

## 后台恢复和错误

相同幂等键、相同输入返回原任务；相同键但输入变化返回409。队列按实际GPU资源组互斥。worker重启后凭持久化执行记录继续查询，不重复上传并生成。

尚未提交推理（execution为空或prepared）时，连接中断／网络超时及HTTP502/503/504会延迟60秒重试，最多重试3次（首次尝试之外共3次重试）。重试计数`pre_submit_connection_retries`与`not_before`写入任务记录，worker重启后继续；等待期间不阻塞worker，按既有GPU队列顺序调度。耗尽后以`style_service_unavailable`失败。日志标志为`TELESTYLE_CONNECTION_RETRY`与`TELESTYLE_CONNECTION_RETRIES_EXHAUSTED`。该机制不改变提交中、已提交或结果下载阶段的处理，也不自动恢复历史失败任务。

提交超时导致结果未知时保留资源占用，人工检查后使用recover查询原任务。下载／结果保存失败时仍保留完成的ComfyUI执行，recover复用原产物。不要用新的幂等键盲目重跑。

常见错误包括：

| code | 处理 |
|---|---|
| `style_video_spec_invalid` | 检查正值恒定帧率、帧数、时间戳和尺寸；不自动改速 |
| `style_reference_aspect_mismatch` | 检查首帧和源片构图／比例 |
| `style_profile_not_configured` | 登记或启用模型档位 |
| `comfy_nodes_missing` | 核对201视频节点部署 |
| `style_service_unavailable` | 尚未提交推理，间隔60秒的3次连接重试耗尽；检查服务可用性 |
| `execution_outcome_unknown` | 查询已有执行，勿重复生成 |
| `style_result_fetch_failed` | 恢复原任务的结果下载 |
| `style_gpu_oom` | 任务失败并暂停该资源组准入，排查后显式恢复 |
| `style_output_spec_invalid`或`style_audio_spec_invalid` | 核对产物；不得标记为效果通过 |

取消未提交任务复用任务管理页的“取消并归档”；已有提交记录时不虚报已经取消。OOM熔断不影响其他GPU组，不自动改参数重试，不自动重启ComfyUI。

## 运行和日志

以下命令在231执行：

```bash
cd /data/aigc/lumenx-prism
/home/zenking/miniconda3/envs/lumenx_prism/bin/python scripts/prismctl.py status api
/home/zenking/miniconda3/envs/lumenx_prism/bin/python scripts/prismctl.py status video-worker
tail -f /data/aigc/lumenx-prism/logs/video-worker.log
```

以下命令在201执行：

```bash
docker logs --tail 100 -f comfyui-telestyle-201
```

第一次登记实例与模型时在231运行`python scripts/configure_telestyle.py --apply`；脚本通过Prism API登记，不修改全局H3绑定。先不带`--apply`查看说明。连接信息只来自Prism配置库，不添加模型环境变量回退。

本次文件回退副本：231 `run/deploy-backups/telestyle-20261124/`，201 `/data/aigc/telestyle/ops/prism-service-20261124-backup/`。恢复前先停领任务、核对在途执行；代码回退时同时处理本次新增模型配置，不能带着正在执行的新类型任务直接切回旧worker。

## 当前联调

S12镜头3任务：`92cb568e-b31e-4570-a589-7da2df152d0c`。2026-11-24只读复核：`status=succeeded`、`phase=finished`、`quality_status=accepted`，已返回生成视频、对照与报告。以下日志为该轮历史执行记录，不表示任务仍在运行。

231日志：

```bash
tail -f /data/aigc/lumenx-prism/run/telestyle-service-smoke-v1/experiment.log
```

`TELESTYLE_SERVICE_SMOKE_COMPLETE`表示本轮生成、结果回存和技术检查完成；`TELESTYLE_SERVICE_SMOKE_FAILED`表示失败，检查同目录的status.json及result.json（存在时）。脚本不自动重试推理。

已通过Prism整套自动化回归（1项跳过）、TeleStyle新增14项回归、视频读写CPU测试2项，以及真实页面的模拟提交、确认交互、桌面／窄屏布局和JS错误检查。浏览器模拟提交没有创建GPU任务。

本次部署未新增Python包、下载权重、构建镜像或提交Git。多档位压测、五镜头新链路复测及生产环境验收仍在后续范围。

## 2026-11-24 首帧尺寸适配修复

S12镜头2的768×1344原片进入固定480×832档位时，原工作流只适配视频，未适配风格首帧，导致模型张量尺寸不匹配。现已加入PrismTeleStylePrepareReference，对首帧等比例缩放补边到480×832；实际输入的CPU预处理检查通过，未重新生成视频。

任务`10413309-200c-4821-adba-cd4c42b70d1a`保留失败记录，并补充具体原因。后续原生执行失败会保存节点与有界错误信息供页面显示。刷新页面后可重新选择素材提交新任务，明确失败的旧执行不走recover重新推理。


## 后端联调交付边界（2026-11-24复审）

当前可开始单镜头真实联调；本说明与 `/openapi.json`、`/docs` 配套使用。OpenAPI可核对请求字段，但部分响应由动态字典返回，不能只依靠自动生成客户端推断完整响应。

| 能力 | 后端当前可以做什么 |
|---|---|
| 已有视频与确认图 | 上传/复用媒体，提交单镜头，查询、下载并评审 |
| 抽帧与风格首帧制作 | 组合已有CPU视频接口和用例风格方案接口；人工选图后提交TeleStyle，详见`video-style-plans.md` |
| 独立视频合成 | 已部署231 CPU异步接口，见[合成API](agents/deliverables/2026-11-24-TeleStyle风格化微服务与Prism接入方案-大白话版.md)；不要求分镜草稿 |
| 整片业务批次、暂停续跑 | 由业务后端管理，不在Prism重复建设业务父任务；统一算法预检查仍待扩展 |
| 横屏档位、帧率转换、同一长镜头分窗 | 待适配及验证，不作为本轮已交付接口 |

对接地址为231测试环境 `http://192.168.8.231:17178`；鉴权开启时由部署方另行提供服务token，不将凭据写进文档。后端不访问201目录、不直连算法数据库、不直接向ComfyUI重复提交。

### 返回数据与处理规则

上传成功返回201及媒体对象，至少读取`id`、`kind`、`mime_type`、`sha256`、`width`、`height`。不要假定每类上传都返回`download_url`，统一按媒体编号调用`GET /v1/media/{id}/download`。

提交202后立即持久化`id`。以下是已完成真实任务的精简响应示例，省略其余参数和元数据；这些编号为测试环境历史产物，不要硬编码进业务：

```json
{
  "id": "92cb568e-b31e-4570-a589-7da2df152d0c",
  "status": "succeeded",
  "phase": "finished",
  "error_code": null,
  "quality_status": "accepted",
  "result": {
    "artifacts": [
      {"role": "generated_video", "id": "bf06ac71-acf7-58c6-a934-823ff7a1e0b5"},
      {"role": "comparison_video", "id": "b3eb79fd-1338-59d1-b6fd-3b29c4654d01"},
      {"role": "report", "id": "38e7fa31-707c-581b-8597-f8b4ff36bf12"}
    ]
  }
}
```

按`role`选择产物，不依赖数组顺序。排队或运行时`result`可为null，不能据此判断失败。

- `queued/running`：继续查询；建议初始每5秒查询一次，这是调用建议，不是完成时间承诺。`phase`供进度展示，不当作固定穷举状态。
- `succeeded`：取回媒体与技术报告。`pending_review`并非失败；由人看完再调用review。
- `failed`：先看`error_code`、`error_context`和已提交执行记录，不自动新建任务。`retryable`仅为提示，不代表重新推理安全；recover是否允许仍由接口按执行状态检查。
- `cancelled`：停止查询；当前不存在专用TeleStyle强制取消在途推理接口，不能对业务承诺已终止GPU执行。

明确失败后的重新推理是一个新的、由调用方决定的尝试，使用新的幂等键并关联原任务。请求超时或结果未知时，应保持原键和原载荷重试提交以查回同一任务，或通过已知任务ID查询；不能以新键猜测重试。

review请求体：

```json
{"quality_status": "accepted", "notes": "人物、动作、背景及画风检查通过"}
```

`quality_status`允许`accepted/rejected/pending_review`，只接受已成功任务的评审。`POST .../{id}/recover`不要求JSON请求体；符合条件时返回恢复排队后的同一任务，不创建新的推理任务。无符合恢复条件的执行返回409。当前没有完成回调契约，先采用轮询。

### 错误响应

业务错误通常为`{"detail":{"code":"style_reference_aspect_mismatch"}}`，可附带`detail.context`；FastAPI字段校验失败的422则可能为`detail`数组。客户端需要兼容两种形式，不能只解析字符串。

同键不同输入409时应修正调用方版本与幂等逻辑，不重试原请求；字段/规格422修正输入；503先检查配置或服务可用性；HTTP超时不能当作任务没有创建。任务执行过程中的模型错误通过任务的`error_code/error_context`返回，不一定是查询接口的HTTP错误。

### 第一轮双方联调验收

1. 读取profiles，用一个符合规格的源片和已确认首帧跑通提交、查询、下载与评审。
2. 原键原载荷重复提交返回同一任务；原键不同载荷返回409。
3. 验证非法规格、无音轨、评审未成功任务等分支；上传/下载和业务侧记录都按媒体编号关联。
4. 通过模拟故障验证提交结果未知、下载恢复与worker恢复，不为测错误盲目重复GPU生成。
5. 首帧制图如需纳入联调，按风格方案接口核对版本冲突、候选归属、人工选择及第0帧要求。

完整视频业务批次、暂停继续提交与重做由后端管理，镜头/选图关联规则需双方确认；Prism现提供单镜头推理及独立CPU合成API，统一预检查与长镜头分窗仍待扩展。不要把业务父任务重新实现进Prism。

## 独立视频合成接口设计

[231 CPU视频合成接口](agents/deliverables/2026-11-24-TeleStyle风格化微服务与Prism接入方案-大白话版.md)已实现并部署测试环境；初始[设计方案](video-composition-api-plan.md)保留供参考。业务后端管理批次、镜头顺序及暂停续跑，Prism执行单镜头推理和一次有序视频合成。当前单镜头MP4及对照仍在201的ComfyUI节点编码，再由231取回，不误写成已迁移231。

## 任务历史管理

状态、手动评审、效果、提交时间、名称前缀与排序参数见[视频任务历史筛选与清理](video-task-history-api.md)。
