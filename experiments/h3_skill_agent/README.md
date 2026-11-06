# H3 Skill Agent 实验

直接运行 Deep Agents + MiniMax-H3 的 h3-prompt-writing，不提供 API 或页面。Agent 只编写提示词；独立提交脚本仅在显式传入 --submit 时提交媒体任务。代码纳入 Prism 的 experiments；原始材料、个人样本、模型输出与固定 skill 副本保存在已忽略的 data/experiments/h3_skill_agent，实验依赖与现有 API/worker 隔离。

## 启动

在 Prism 根目录运行：

```bash
/home/zj/miniconda3/envs/lumenx_prism/bin/python -m venv experiments/h3_skill_agent/.venv
experiments/h3_skill_agent/.venv/bin/python -m pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple -r experiments/h3_skill_agent/requirements-lock.txt
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/run_agent.py S14a
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/validate_results.py
```

已保存本机输入可直接使用。新机器需准备自己的 cases 与 workspace/skills；原始用户材料不会作为代码依赖提交。prepare_inputs.py --help 可查看从本地原稿抽取三个基础样本的方式。

## 选择模型与输出方式

默认只读 Prism 自己 .env 的 MongoDB 连接配置，再读取 model_comfigs 的现有 storyboard_generation_id。可单独指定模型，**不修改服务绑定**：

```bash
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/run_agent.py S14a --model-config-id <配置UUID>
```

运行时使用数据库中的 temperature、top_p、token 上限、seed、extra_body、response_format，不从 OPENAI_* 环境变量读取模型，不记录密钥。不指定 token 上限时实验默认 7000。

默认 --structured-output auto-json：模型自主调用读取工具，最后 JSON 在本地校验。--structured-output tool 使用框架 ToolStrategy，要求上游支持强制工具选择；不兼容时明确失败，不自动换模型或改变思考参数。

可以在现有模型配置页面增加独立文本配置“ H3 Agent 提示词测试 ”。名称只是用途标识：相同模型、相同思考设置仍可能报 400。若该服务遵循 DeepSeek 的参数，可在新配置的调用参数中设置：

```json
{"extra_body":{"thinking":{"type":"disabled"}},"max_tokens":7000}
```

该参数须经过实际服务验证，不能假定所有 OpenAI 兼容供应商都接受。也可新增已验证支持工具调用的其他模型配置。无需创建另一张集合，不改变原分镜模型。文档：[DeepSeek Thinking](https://api-docs.deepseek.com/guides/thinking_mode/)、[Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)。

## Skill 与测试口径

Skill 规定 H3 模式、参考标记、时序、六段／三段输出及声音表达。允许合理细化镜头表达；剧情、对白、参考用途与明确约束仍由输入决定。“严格来源”仅是 S13b_strict 的可选对照条件，不是 skill 的必选模式，也不代表用户必须逐条审核。

当前结果由 Agent 对照原文检查，未由用户人工验收。原素材目录的既有复核由用户说明为 WorkBuddy AI 复核，不能标为人工复核。文本模型没有接收图片字节；本轮未测试视觉理解或成片质量。

每次真实运行会调用模型并产生费用，结果覆盖同名 JSON；先备份 results 可保留前次结果。格式检查不能替代语义正确性检查。旧记录中的耗时与 token 仅为当次语言模型执行统计。

## tool_choice 实测（2026-11-05）

同一 deepseek-flash 配置的单轮对照：当前思考设置 + required 返回 HTTP 400；请求内设置 thinking.type=disabled + required 成功返回 echo 工具调用。因此该服务支持用独立非思考配置解决这个特定不兼容；不等于已完成非思考模式的全套 Agent 回归。未新建或修改 MongoDB 模型记录，未改变分镜绑定。原始无凭据记录位于 data/experiments/h3_skill_agent/tool-choice-probe.json。

复现：

```bash
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/check_tool_choice.py
```

诊断会产生两次轻量语言模型请求，只改变当次请求，不保存模型参数。

## 本地材料与提交实际视频测试

本机素材已复制到 data/experiments/h3_skill_agent/materials：包含原剧本、EP01/EP02 分镜、全部 prompts 文本以及 assets 图片，共163个文件、约127MiB；materials-manifest.json 保存相对路径、大小和 SHA256。未复制源目录的配置、凭据、Python脚本、生成视频或模型权重。

以下命令先校验和准备计划，带 --submit 才通过 HTTP 上传图片并提交任务：

```bash
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/submit_results.py
experiments/h3_skill_agent/.venv/bin/python experiments/h3_skill_agent/submit_results.py --submit
```

提交脚本使用页面相同接口和参数，按 Agent 输入顺序上传；图片 SHA256 与原样本一致才提交。保存上传缓存和提交回执，通过幂等标识复用相同请求；失败时可按回执继续，勿删除回执后重复创建批次。只支持本轮四条 Ref2VA 样本，T2VA／FL2VA 不混用此接口。不直接写 MongoDB、不操作现有任务或暂停状态。

已提交任务的索引位于 data/experiments/h3_skill_agent/submissions/ep02-agent-standalone-v1/README.md。

提交脚本现默认使用新版 /v1/videos/h3/ref2va/jobs（对应 /tools/h3-ref2va）。默认尺寸864×1536、generate_audio=true；可以使用 --width/--height 指定合法尺寸。不传旧版MP参数。--api-style legacy 仅用于历史契约复现，不要恢复本次已暂缓的旧任务。

2026-11-05 后续尺寸调整：resize_queued.py 仅对本批仍排队且尺寸未更新的任务，使用新版update接口修改为768×1344；跳过运行中/已结束任务。当前三条第2版回执在submissions/ep02-agent-standalone-v1/updates/768x1344/。完成后不要用原始创建请求覆盖版本更新；查看任务详情或版本接口获取当前输入。

## 冻结执行包与整集提交

`freeze_episode.py --episode-dir <执行包目录> --require-complete` 校验提示词结构、参考图编号、对白与尺寸，并保留原始 Agent 响应及明确的审校修正。素材和结果继续保存在忽略的 data 目录。

`submit_episode.py` 默认只检查本地 EP02 执行包；添加 `--submit` 才调用新版 Ref2VA 接口。脚本先验证素材哈希和已有候选，再按剧本顺序补交缺失片段，不重做已有候选。提交前保存稳定幂等键，提交后立即保存任务编号并回读输入；相同命令可重跑以恢复中断的提交。不要删除 submissions 回执后换批次重复提交。

此脚本当前针对固定 EP02 执行包，不是通用作品资产管理 API。任务生成由 Prism worker 调度，不主动恢复手动暂缓任务；入队成功不代表生成完成。
