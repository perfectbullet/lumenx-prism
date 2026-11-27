# Remake 视频生成

入口：`/tools/remake-video`。单镜头整体画风迁移，使用已有Remake edit INT8预合并权重、六段式文本和一张对应原片第0帧的风格化参考图。API入库后由Prism video-worker后台执行，关闭页面不停止任务。

231测试环境已完成两条真实技术验收：116→124→116帧竖屏有声、25fps横屏无声→24fps规范化78→90→78帧。验证生成、补帧裁回、原音轨回封／无声、对照视频和风格方案任务映射；效果待人工评审，345帧长窗口尚未真实验收。

## 使用流程

1. 从测试用例的风格方案点击“用 Remake 生成视频”，或独立上传视频与首帧。
2. 检查原片、原片首帧和目标风格图，以及本次六段式视频说明。需要时展开按段编辑；修改只用于当前任务，不回写方案。
3. 选择横/竖屏、种子和音轨方式，点击“开始生成视频”。没有重复首帧确认框，也没有人物分割步骤。
4. 在右侧观看生成视频与原片对照，保存画风、嘴型、动作、背景及问题时间点的评审。

六段顺序为`subject_definitions`、`summary`、`retention_analysis`、`detailed_description`、`overall_soundscape`、`non_diegetic_music`。原片用`<Video 1>`，首帧用`<Picture 1>`。本版本拒绝缺段、重复段、空段、多视频/多图片编号或超出计算窗口的显式时间戳。

为了使文字与实际音轨一致，后台根据音轨选项和原片实际有无声音对齐最后两段，保留原始输入和本次实际文本，并记录调整说明；前四段不由LLM改写。

## 接口

除工具页面外均采用Prism服务鉴权；启用时传`Authorization: Bearer <token>`。

| 接口 | 用途 |
| --- | --- |
| `GET /v1/remake/profiles` | 模型ID、档位和Remake固定参数 |
| `POST /v1/remake/jobs` | 创建后台任务，返回202；必传`Idempotency-Key` |
| `GET /v1/remake/jobs` | 分页历史，可传`case_id`、`style_plan_id`、`limit`、`offset` |
| `GET /v1/remake/jobs/{id}` | 实际输入、帧数、状态、执行与资源记录及产物 |
| `PUT /v1/remake/jobs/{id}/review` | 成功后保存`quality_status`与`notes` |
| `POST /v1/remake/jobs/{id}/recover` | 查回原执行或补下载、裁回与编码，不重新采样 |

```json
{
  "name": "Remake画风迁移",
  "model_config_id": "UUID",
  "source_video_media_id": "UUID",
  "stylized_first_frame_media_id": "UUID",
  "prompt": "完整六段式文本",
  "preset": "portrait",
  "seed": 42,
  "audio_mode": "preserve_source"
}
```

`preset`为`portrait`（480×832）或`landscape`（832×480）；`audio_mode`可选`mute`。来自方案时附`context: {case_id, style_plan_id, plan_revision}`，服务核验源片、所选首帧、第0帧和修订号。独立任务省略context。

同一个幂等键与同一请求返回同一任务；更改请求但重复用键返回409。未知提交结果先查回，显式新尝试使用新键；原失败记录保留。页面收到202后消费本次提交键，再次明确点击代表新建任务；网络失败时保留原键供重试。

## 视频处理与后台行为

API不运行FFmpeg或模型，只做参数、配置、媒体哈希和方案关系校验、保存任务。输入页的帧数为预估，实际数目由worker逐帧核对。

worker读取真实源帧时间戳，解码原帧，以每个24fps目标时间点最近的原帧重采样，并保存明确的原帧索引/时间戳映射。此过程产生24fps派生输入，不靠改fps标签改变动作速度。原片、派生画布和首帧均等比例缩放并补边。

原始解码帧数上限2000；转换后的有效帧N为1～345，计算帧`M=5+17*max(5,ceil((N-5)/17))`，限制90～345。76→90、116→124；复制尾帧补齐计算输入，生成后精确裁回N帧。超出范围需先切分，不自动跨镜头拼接。

模型输入总是具备音轨：有声且选择保留时，原音轨尾部补静音；其他情况使用临时静音轨。最终视频只按选项回封原音轨或保持无声，不交付模型生成音轨或临时静音尾巴。

工作流固定`edit INT8`、`pins=0`、`keyframe_until=0.9`、Euler和既有六次前向sigmas。没有额外叠加Remake LoRA，也没有采用TeleStyle步数参数。工作流、预处理代码、模型配置修订和节点schema记录在任务中。模型完整哈希校验沿用此前跳过的约定，报告明确记录未验证。

`remake_video_generation`使用现有`ai_jobs`、`ai_media`及GPU资源组/FIFO，video-worker消费。登记脚本`scripts/configure_remake.py --apply`引用231现有8188实例，不修改H3默认绑定。模型配置来自独立数据库`model_comfigs`，没有模型环境变量回退。

每次POST前持久化工作流与提交标识，再保存原生prompt_id。worker重启后查询原执行；下载、音轨处理或编码失败时恢复原产物。输入清单和原生结果保存校验值。未知提交保持资源防线，不自动重复POST。

结果检查完整解码、尺寸、有效帧数、24fps、音轨存在性和时长。产物包括生成视频、左原片/右生成对照与JSON报告。技术成功后仍为`pending_review`。

记录视频适配耗时、初始排队/资源等待/原生队列等待、ComfyUI执行耗时、后处理和任务总时长。显存数据为整卡轮询次数及观察最高值，包含缓存和其他进程；未采集进程精确峰值及RAM峰值。`generation_min_free_vram_mb`是可配置准入门槛，不是已测最低显存。

## 验证范围

模拟测试覆盖帧数网格、六段格式与引用、输入变换、25→24fps、有声/无声、静音选项、幂等、方案关系冻结、未知提交不重发、重启/下载恢复、GPU暂停与历史识别。真实联调状态、环境缺口及未测试规格以`docs/agents/deliverables/2026-11-25-Remake视频生成实现与联调记录.md`为准。

实现参考[官方ComfyUI说明](https://huggingface.co/Viggle/Viggle-Remake/blob/main/COMFYUI.md)及[提示词说明](https://huggingface.co/Viggle/Viggle-Remake/blob/main/PROMPTING.md)；本地工作流冻结采用部署记录中的revision，不随在线main自动更新。

## 任务历史管理

状态、手动评审、效果、提交时间、名称前缀与排序参数见[视频任务历史筛选与清理](video-task-history-api.md)。
