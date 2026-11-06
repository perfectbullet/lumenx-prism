# Agent 结果如何提交给 Prism

入口代码：[submit_results.py](submit_results.py)，已补中文注释。这是首轮四个固定样本的实验脚本，尚不支持直接把整份EP02 Markdown批量提交。

## 输入和输出各在哪里

| 文件或目录（均相对 Prism 根目录） | 用途 |
|---|---|
| data/experiments/h3_skill_agent/cases/<case>.json | 原分镜、时长、素材代号与顺序、图片SHA256 |
| data/experiments/h3_skill_agent/results/<case>.json | Agent完整记录；output.prompt是生成提示词，output.reference_bindings是引用映射 |
| data/experiments/h3_skill_agent/materials/assets/ | 实际图片文件 |
| data/experiments/h3_skill_agent/submissions/ep02-agent-standalone-v1/ | 新版接口的创建请求、上传缓存、任务编号与幂等标识 |
| 上述目录下的 updates/768x1344/ | 三个任务第2版尺寸与提示词更新的回执 |

## 提交分五步

1. prepare()读取Agent的output.prompt；issues、reason_zh等分析信息不发送给生成模型。检查所选模式为ref2va、时长4～15秒、提示词不超过16000字。
2. 核对Picture编号、reference_bindings和cases中的素材顺序，再核对每张图片SHA256。Subject可以与图片多对多，不要求Subject数等于图片数。
3. 对每张未上传的图片调用POST /v1/media，使用multipart/form-data中的file字段。得到的media UUID按原顺序加入reference_media_ids；同内容图片可以复用缓存，不能换个服务地址仍复用其UUID。
4. 构造新版H3Standalone请求，通过POST /v1/videos/h3/ref2va/jobs提交。Idempotency-Key随请求指纹确定，用于相同请求超时后重放，不重复生成任务。
5. GET /v1/jobs/{id}回读输入，检查提示词和图片顺序，保存任务回执。返回202/queued只表示后台接收，最终状态和媒体从任务接口查询。

## 新版接口的请求示意

以下是本次调整尺寸后的字段示意；uuid为上传返回的UUID，prompt为Agent输出的六段提示词（修改尺寸时只同步其中的规格文字）。

```json
{
  "engine": "standalone",
  "mode": "ref2va",
  "prompt_mode": "raw",
  "name": "EP02 示例片段",
  "prompt": "subject_definitions: ...\nsummary: ...\nretention_analysis: ...\ndetailed_description: ...\noverall_soundscape: ...\nnon_diegetic_music: N/A",
  "width": 768,
  "height": 1344,
  "duration_seconds": 7,
  "seed": 20261105,
  "steps": 20,
  "generate_audio": true,
  "ref_image_size": "match",
  "reference_media_ids": ["上传返回的图片UUID，按Picture顺序"],
  "reference_audio_media_ids": [],
  "video_references": []
}
```

没有参考音频／视频时传空数组；生成音轨不等于必须上传参考音频。模型、ComfyUI地址与凭据由Prism服务端从自己的MongoDB配置解析；提交脚本不承担模型推理。

## 首次创建与原任务更新要分开

- 新版默认创建接口：POST /v1/videos/h3/ref2va/jobs。
- 原任务更新接口：POST /v1/videos/h3/ref2va/jobs/{id}/update，带Idempotency-Key及X-Input-Revision；此处的版本头用于避免覆盖别人刚做的修改。
- 首轮创建为864×1536；之后仅三个排队任务通过resize_queued.py改为768×1344、第2版。S14a运行中未改。
- submit_results.py保留首轮创建默认值以复现实验；prepare中保留的aspect_ratio和output_megapixels是旧接口中间字段，转换为新版请求时会删除，不会发送给新版服务。
- 默认只准备plan，不发网络请求；--submit会真实上传和创建任务。不要为“查看代码”运行--submit。当前任务已是第2版时，重复首轮创建请求回读会发现输入不同并报差异；不会替用户把第2版改回去。

剧本、图片、任务记录和用户材料在Git忽略的data目录，API key不会写入回执。脚本仅调用Prism HTTP接口，不导入业务LumenX源码、不直连ComfyUI、不直接写MongoDB。
