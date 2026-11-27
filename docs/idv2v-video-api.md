# ID-V2V 视频生成

普通INT8 ID-V2V单镜头画风迁移，使用Prism API入队和video-worker后台执行。入口：`/tools/idv2v-video`。从视频测试用例的已选风格方案点击“用 ID-V2V 生成视频”，会带入原视频、已选首帧和ID-V2V提示词；页面加载不自动启动分割或生成。

## 使用

1. 上传或带入原视频与风格化首帧。选480×832竖屏或832×480横屏，实际处理帧率24或25fps。非所选帧率的输入明确转换为CFR，画面等比例缩放并补边。
2. 默认使用“自动分割（SAM2.1，无需画框）”，点击“自动准备控制预览”；逐帧按面积筛选区域并合并，输出选中区域原色、其余灰色的控制视频。自动结果可能包含背景，检查后再生成；需要精确指定人物时切换“手动框选＋跟踪”。可从“已有控制任务”复用同源片、人物框、处理规格和算法版本一致的控制。
3. 观看控制预览，在“控制预览检查”保存“合格，可以用于生成”。未检查或不合格时不能提交新视频任务；评论可留空。再核对视频提示词，点击“开始生成视频”。页面可关闭，任务由后台继续执行。
4. 在右侧任务查看生成视频、原片对照、执行时间、显存轮询值和报告，再保存画风、嘴型、动作、背景及问题时间点的评审。技术成功不会自动标为效果通过。

首帧选择无需额外确认选框。页面编辑提示词仅覆盖本次任务，不修改风格方案。任务始终关联提交时方案版本与媒体，后续选图不改绑旧任务。

## API

除工具页外均使用Prism服务鉴权；启用时传`Authorization: Bearer <token>`。

| 接口 | 用途 |
| --- | --- |
| `GET /v1/idv2v/profiles` | 已登记模型ID、两个档位、参数与服务帧数范围 |
| `POST /v1/idv2v/preparations` | 人物控制准备；返回202 |
| `GET /v1/idv2v/preparations?source_video_media_id=...` | 控制任务分页列表 |
| `GET /v1/idv2v/preparations/{id}` | 控制准备进度、预览、诊断和失败原因 |
| `PUT /v1/idv2v/preparations/{id}/review` | 保存控制预览的合格／不合格结论，与视频效果评审分开 |
| `POST /v1/idv2v/preparations/{id}/recover` | 查询原进程回执或补产物登记，禁止盲目启动第二份SAM |
| `POST /v1/idv2v/jobs` | 视频生成；返回202 |
| `GET /v1/idv2v/jobs?style_plan_id=...&case_id=...` | 生成任务分页列表，可按方案/用例筛选 |
| `GET /v1/idv2v/jobs/{id}` | 实际输入、窗口检查点、执行/资源和结果 |
| `POST /v1/idv2v/jobs/{id}/recover` | 查回原Comfy执行或补下载/编码，不重新采样已成功窗口 |
| `PUT /v1/idv2v/jobs/{id}/review` | 保存`quality_status`和`notes`；仅成功的生成任务可评审 |

两个创建接口必传`Idempotency-Key`：相同key与相同输入返回同一任务，相同key输入不同返回409。新实验使用新key。

控制准备请求：

```json
{
  "model_config_id": "UUID",
  "source_video_media_id": "UUID",
  "preset": "portrait",
  "target_fps": 24,
  "boxes": [{"x1": 0.1, "y1": 0.1, "x2": 0.8, "y2": 0.9}]
}
```

坐标为原片坐标的0～1比例，最多8人，矩形顺序由左上到右下。HTTP请求不能传脚本、解释器或文件路径。

生成请求：

```json
{
  "name": "人物画风迁移",
  "model_config_id": "UUID",
  "source_video_media_id": "UUID",
  "stylized_first_frame_media_id": "UUID",
  "preparation_id": "UUID",
  "prompt": "Restyle the source shot to match the target frame. Preserve performance and framing.",
  "negative_prompt": "blurry, low quality, extra limbs, watermark",
  "seed": 42,
  "audio_mode": "preserve_source",
  "overrides": {"steps": 30, "cfg": 5, "shift": 5}
}
```

可选`context`为`case_id`、`style_plan_id`和整数`plan_revision`，服务核验当前方案的源片、已选首帧、第0帧及修订号。独立上传任务省略此字段。`audio_mode`可选`mute`。

## 后台与资源

模型配置使用独立MongoDB中的`model_comfigs`，模型名`id-v2v`，引用已登记的ComfyUI实例，复用其物理GPU资源组。SAM解释器、检查点、检查点SHA256和配置由管理员写入该模型参数；环境变量不提供模型回退。

`python scripts/configure_idv2v.py`默认只说明操作，`--apply`登记231现有实例和SAM路径，不修改H3默认绑定。SAM默认可用显存门槛4096MiB，生成门槛22000MiB，由模型参数`sam_min_free_vram_mb`、`generation_min_free_vram_mb`调整；它们是准入门槛，并非已证明的峰值或显卡最低要求。推理有其他业务共享显存时，观察值包含该业务。

使用现有`ai_jobs`、`ai_media`、GPU资源锁和FIFO。新类型为`idv2v_control_preparation`、`idv2v_video_generation`，均由video-worker消费。部署更新调度类型时，API、video-worker和image-worker需加载新代码；不需要重新安装SAM依赖。

控制准备由固定脚本执行：手动模式为`idv2v_prepare.py`，自动模式为`idv2v_auto_prepare.py`，均在管理员指定SAM环境执行；任务隔离目录位于Prism媒体根目录的`idv2v/<job_id>`。先保存启动意图，再启动独立子进程，使用文件锁、PID启动标识及原子回执避免重复分割。无法确认的进程或提交保留资源锁并报错，不能以“恢复”为名再启动一份。

归一化后限制17～240源帧。单窗最多81计算帧，计算长度为`1+4*ceil((有效帧数-1)/4)`；76帧补为77帧计算后裁回76帧。116帧使用起点0和35的两个81帧窗口，后窗起始图取前窗第35帧，风格参考保持原首帧；合成按源帧号去重，重叠区采用后窗结果。240帧起点为0、80、159。首版不自动识别多镜头或跨镜头拼接。

每窗提交前保存工作流和提交标识；未知POST结果只查询已有队列/历史，不自动重新POST。每窗下载完成保存文件校验值；恢复只补未完成的窗口或后处理。输出检查完整解码、帧数、尺寸、帧率和音轨。原视频无音轨则交付无声；保留音轨时按有效时长封装，静音模式不封装音轨。

报告区分有效源帧与计算帧总数，记录窗口ComfyUI执行耗时、控制准备耗时和整卡显存观察最高值。未采集SAM/Comfy进程精确显存峰值与系统RAM峰值；轮询值不能当作独占显存需求。

## 验证边界

自动化测试使用模拟SAM进程/ComfyUI，覆盖幂等、关系冻结、坐标补边、窗口覆盖、GPU互斥、未知提交不重发、下载恢复、多窗重启和音轨/输出规格。真实联调记录与画质结论见`docs/agents/deliverables/2026-11-25-ID-V2V视频生成实现与联调记录.md`（本地协作工件）。未完成的真实档位或画质评审不得按已验收展示。


## 2026-11-26：SAM2.1 自动控制准备

页面默认 `sam2_auto`；接口省略 `control_mode` 时仍按旧契约使用 `sam2_box`，要求至少一个 `boxes`。旧任务、幂等键和手动控制指纹保持原格式。

自动准备请求（仍使用 `POST /v1/idv2v/preparations`）：

```json
{
  "model_config_id": "UUID",
  "source_video_media_id": "UUID",
  "preset": "portrait",
  "target_fps": 24,
  "control_mode": "sam2_auto",
  "min_area_ratio": 0.005,
  "max_area_ratio": 0.95,
  "top_n": 5
}
```

自动模式不接受非空 `boxes`；面积比例必须满足最小值小于最大值，`top_n` 范围为1～8。手动模式坐标契约不变。

实际依据是 ID-V2V `scripts/examples/restylization.sh` → `scripts/preprocess.sh` → `src/idv2v/preprocess/sam2_preprocess.py`，不是 README 中仍写着的 SAM3 文本提示。Prism 不导入同级项目源码：在固定子进程内用现有 SAM2.1 检查点逐帧自动生成蒙版，按面积比例筛选、按面积取前N项；逐区域填洞、10像素闭合、15像素桥接，再清理并集合。实际画面裁掉补边后分割，控制图补边为灰色。

这是通用区域筛选，不是 `person` 语义检测，也不使用 InsightFace。各帧候选编号不代表人物身份，不保证跨帧语义一致或人物完整。空蒙版、覆盖异常和帧数不全会失败，不自动切回其他算法。必须观看控制预览，误选明显时用手动模式。

准备方式、面积参数、权重及脚本版本进入控制指纹；不同风格可复用同一有效控制，自动和手动不能混用。控制报告 `selection` 保存算法名、非语义识别标记、每帧所选区域面积和数量。GPU锁、暂停、恢复、媒体和Mongo集合沿用原实现；无需新增模型或下载 SAM3。

2026-11-26已将自动准备、默认自动页面和控制预览质量门槛部署到231。已提交“双人互动”自动控制预览后台任务；不等待执行完成，不据此宣称自动蒙版质量已验收。

控制预览使用`control_quality_status`（`pending_review`／`accepted`／`rejected`）、`control_review_notes`和`control_reviewed_at`；旧控制没有结论时视为待检查。新视频创建要求控制及其原始产物来源都已确认合格；历史视频结果、评审及已提交请求的幂等返回保留。对同一不可变控制产物的复用别名，检查结论同步；不合格控制不再参与准备缓存复用。夜间批测新派发前重新读取控制质量，不再仅凭生成成功选取。

预览检查请求：`PUT /v1/idv2v/preparations/{id}/review`，正文为`{"quality_status":"accepted","notes":""}`。生成未完成的控制不能评审。生成任务继续使用独立的`/jobs/{id}/review`，两类评价互不覆盖。


## SAM3 person 服务切换（2026-11-26）

新配置`ID-V2V + SAM3 person · 231`的`parameters.sam3_api_config_id`引用`comfyui_api_config`中的8197服务；ID-V2V生成仍引用8188。两者必须同物理GPU资源组，运行时检查服务修订，参数、权重名、权重SHA和SAM3脚本版本进入控制指纹。新配置不覆盖旧模型修订，旧SAM2控制和任务保留。

控制请求增加`control_mode: "sam3_person"`，无需boxes。页面默认选择支持SAM3的模型与此模式。SAM3使用person:8自动检测首帧，再跟踪每个对象，结果合并为蒙版；控制预览为原色人物/灰色背景。后续新入画人物目前不自动补入，需通过结果预览定位。

预处理固定脚本`idv2v_sam3_prepare.py`规范化完整源片，调用配置的ComfyUI服务，先保存submission标识再POST；保存原prompt_id、工作流、history、每帧控制和报告。未知提交不重复POST，任务重启沿用子进程锁和回执。控制与生成继续使用现有GPU资源锁和FIFO，空闲SAM3缓存作为同卡peer释放。请求不能传任意服务URL或命令。

控制技术成功即可生成，不需要人工确认。不自动写accepted；控制和最终视频均保持待评审，预览、比较与评语仅用于事后定位问题。

批测脚本`scripts/idv2v_sam3_batch.py`读取运行目录matrix.json，8个完整用例×两种风格，名称前缀`id-v2v-sam3版本·`。通过现有Prism API生成风格首帧、准备SAM3控制并生成最终ID-V2V视频，幂等键固定；保存每项任务ID和输入，不自动重跑失败推理。STOP文件只停止后续派发，不取消已入队任务。


## 合并完成（2026-11-26）

远端迁移状态为 `completed`。`PrismSAM3Compat` 已安装至 `/data/aigc/comfyui-h3/custom_nodes/PrismSAM3Compat`，原 `comfyui-h3:8188` 已重启并加载节点。工作流 `/data/aigc/comfyui-h3/user-scripts/sam3-person-track-compat.api.json` 所需节点缺失数为 0；原 H3、ID-V2V 工作流节点检查通过。

Prism 的 SAM3 配置改为引用现有 8188 服务配置，模型配置更新至第 2 版。8197 服务配置已禁用，旧容器已停止，重启策略为 `no`；旧目录、媒体和原始控制记录保留。管理清单将 `sam3` 移至 `retired_instances`，日常使用 `h3` 实例。Prism API 端口仍为 17178。

迁移前回收任务 `8fef90cf-2be1-448b-a930-0a9e366c9bae` 已在 ComfyUI 完成的结果，保存视频与对比产物，没有重新推理。8 项成功控制结果通过显式复用记录承接新配置；已提交的视频不重跑。

Prism GPU 队列及本轮批测 STOP 保持暂停，没有自动恢复。合并后完成节点、工作流及服务配置检查，尚未在统一端点重新执行完整 SAM3→视频推理；结果质量仍待人工预览。

## 任务历史管理

状态、手动评审、效果、提交时间、名称前缀与排序参数见[视频任务历史筛选与清理](video-task-history-api.md)。
