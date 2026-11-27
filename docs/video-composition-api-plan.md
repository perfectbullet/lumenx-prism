# Prism独立视频合成接口方案（供后端评审）

日期：2026-11-24。状态：初始设计记录。2026-11-24已实现并部署231测试环境，实际契约以[独立合成API文档](agents/deliverables/2026-11-24-TeleStyle风格化微服务与Prism接入方案-大白话版.md)为准；下文保留初始设计依据。运行位置建议为231的Prism CPU worker，不加载模型、不占用推理GPU。

## 1 分工与已存在的能力

业务后端决定镜头顺序、采用版本、批量任务、暂停续跑和哪些镜头重做。Prism接收一份明确的有序素材清单，异步完成一次FFmpeg合成，保存结果并返回技术检查记录。这个合成任务不承担跨分镜生成调度，不决定业务版本采纳。

继续采用Prism现有的持久化任务记录与worker领取执行，无需为此新增Redis/Celery。后端可以有自己的业务队列，Prism复用当前CPU任务机制；新增任务类型及其恢复、列表可见性仍需实现和测试。

已经存在的`POST /v1/videos/assemble/jobs`绑定draft_id/revision，只接受对应草稿的video_generation成功结果，不能直接用于任意TeleStyle结果。`video_media.py:assemble`在运行Prism worker的主机执行FFmpeg，但当前要求每段都有音轨、固定转24fps且采用第一段尺寸，不能原样作为新通用接口。

历史事实：TeleStyle五镜头S12实验由comfyui-manager中的`deploy/telestyle/run_full_s12.py`在201执行合成。当前TeleStyle单镜头生成视频与对照由201的`PrismTeleStyleSaveVideo`节点编码，231的Prism下载、检查并保存结果。新接口是在231提供独立的CPU合成服务，不表示现有单镜头编码已经迁移到231。

## 2 建议新增的接口

| 方法与路径（拟定） | 作用 |
|---|---|
| `POST /v1/video-compositions/jobs` | 校验清单、保存任务并返回202与任务编号 |
| `GET /v1/video-compositions/jobs/{job_id}` | 查询排队、合成、检查、完成或错误及产物 |

下载复用已有`GET /v1/media/{media_id}/download`。新提交沿用服务鉴权及`Idempotency-Key`；查询与下载也沿用鉴权。不接受宿主绝对路径、任意URL或FFmpeg命令；业务素材先通过已有媒体接口进入Prism，后端提交媒体UUID即可。

第一版不加同步等待接口、业务批量父任务、强制终止运行中的FFmpeg接口或完成回调；后端轮询查询即可。每次合成只组织自己的CPU步骤，worker重启不能造成重复发布产物。

## 3 请求草案

下面使用占位符，联调时替换为真实UUID。后端明确给出播放顺序，Prism不根据文件名或创建时间排序。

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
  "context": {"pipeline_task_id": "<后端任务编号>", "version_id": "<业务版本>"}
}
```

拟定首版边界：1～36段，输出最长720秒、最大1GiB；这些是待验证的服务限制，不是已有新接口承诺。`name`最长150字符；`context`最多12项、值为字符串。素材顺序、声音方式和输出策略均参与幂等指纹，参数改变必须用新键。

视频策略先固定为`strict_concat_v1`：完整片段按序拼接，不做裁切、淡化、变速、插帧或自动切镜。所有片段要求相同尺寸、24fps恒定帧率；后端若提供重叠推理窗口，需先由算法侧消除重叠后再交此接口。VFR或不同规格返回明确错误，不能悄悄转换。

输入编码格式可以不同，CPU使用libx264、yuv420p统一编码，避免直接码流拼接因参数差异失败；输出尺寸等于共同输入尺寸。帧数必须等于各片段实际解码帧数之和，视频时间长度为总帧数/24。首版不把横屏素材强制放进竖屏画布。

## 4 声音约定

`audio.mode`由调用方明确指定：

| 模式 | 行为 |
|---|---|
| `source_track` | 丢弃各片段音轨，使用指定原视频音轨；适合按完整时间线复原的风格迁移。原片必须有音轨，视频画面时长与合成画面匹配；检查首PTS和音轨偏移，不直接忽略时间偏移。超出允许对齐误差时拒绝，不静默截断或循环 |
| `clip_tracks` | 按每段视频时间轴拼接音轨；缺音轨的片段补同等时长静音，其余片段统一采样率和声道 |
| `mute` | 不输出音轨 |

`source_track`必须提供`source_video_media_id`，其他模式不得提供。不同镜头选择、裁切或重排后，原始整片音轨可能不再适用，此时由后端选择正确模式，不由Prism猜测。检查容忍度需在实现时明确并覆盖AAC首尾编码延迟，不能宣称音频采样点与帧数完全等同。

## 5 响应与状态草案

提交返回202与`Location: /v1/video-compositions/jobs/{id}`。查询使用`status=queued/running/succeeded/failed`；`phase`可表示`validating/encoding/concatenating/muxing/checking/finished`，仅供显示，业务不能依赖固定阶段顺序。

成功返回字段草案：

```json
{
  "id": "<合成任务UUID>",
  "status": "succeeded",
  "phase": "finished",
  "result": {
    "artifacts": [
      {"id": "<成片媒体UUID>", "role": "composed_video"},
      {"id": "<技术报告媒体UUID>", "role": "report"}
    ]
  },
  "error_code": null
}
```

客户端按role取产物，不按数组下标。生成报告记录每段媒体编号/指纹/实际帧数、顺序、输出规格、音轨策略、FFmpeg/合成配置版本、耗时与技术检查。报告只证明规格及完整解码通过，不代表业务内容与画质已获人工认可。

同键同载荷返回原任务；同键不同载荷409。后端超时先原键重试或查询已知任务，不能新键盲重做。worker保存输入快照，恢复后校验媒体指纹，临时文件与最终发布分离；已完成产物优先复用，不能一份任务生成多个可见最终结果。

拟定业务错误用`detail.code`，字段错误兼容FastAPI的422数组：媒体非视频/不可读、片段规格不匹配、VFR、原片音轨缺失、原片与整片时间不符、超过服务范围、幂等冲突。执行中的FFmpeg失败、输出帧数不符和音轨不符写入任务`error_code`及有界详情，原始文件不被覆盖。

## 6 实施与验收

1. 后端确认请求字段、严格拼接范围及声音三模式；冻结契约后再写接口。
2. 提取/扩展既有CPU合成代码，接入Prism任务存储、CPU worker、幂等及恢复，保留旧分镜合成接口兼容性。
3. CPU测试覆盖有声、无声、混合音轨、尺寸/FPS不匹配、帧序和帧数、原音轨时间偏移、重复提交、worker恢复及失败残留清理。
4. 使用S12已有五段视频进行真实合成检查，不需要重新调用TeleStyle生成；返回345帧、24fps、14.375秒画面并检查声音及完整播放。
5. 部署231后交付真实调用示例和响应、资源/耗时记录及限制；CPU合成也采用后台任务，给日志，不在Codex持续等待。

## 7 与现有推理接口的关系

当前已经可用的查询接口是`GET /v1/style-transfer/jobs/{id}`，见[TeleStyle服务接口说明](telestyle-service-api.md)。它查询一次算法处理的状态、输出与错误；Prism worker内部查询ComfyUI并保存结果，业务后端无需调用ComfyUI历史接口。

完整流程建议：业务后端创建批次 → 按业务顺序提交/查询单镜头任务 → 收集采用的`generated_video`媒体UUID → 调用拟新增独立合成接口 → 查询并取得成片 → 业务后端记录版本与采纳状态。Prism无需再建同样的业务批次父任务。
