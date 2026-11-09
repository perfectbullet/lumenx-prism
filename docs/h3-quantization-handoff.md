# MiniMax H3 量化对接说明

更新日期：2026-11-09

适用范围：231 上 Prism 服务调用的 MiniMax H3 ComfyUI 工作流。

## 1. 量化输入与当前工作流

官方 Hugging Face repo ID 为 `MiniMaxAI/MiniMax-H3`。从原始 BF16 权重重新量化时，按目标工作流选择对应的权重目录。

| Prism 用途 | 官方原始权重目录 | 当前工作流引用的 INT8 文件 |
|---|---|---|
| T2V 文生视频、Ref2VA 多模态参考视频 | [Ref2VA/](https://huggingface.co/MiniMaxAI/MiniMax-H3/tree/main/Ref2VA) | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` |
| FL2VA 首帧／首尾帧视频 | [FL2VA/](https://huggingface.co/MiniMaxAI/MiniMax-H3/tree/main/FL2VA) | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` |

这里的 T2V 对应 Prism **当前工作流**的选型。做 Ref2VA 量化时，同一产物需要分别验证 T2V 和 Ref2VA 两条路线。只做首尾帧路线时，单独交付 FL2VA 产物。

工作流还引用以下组件，做扩散模型量化的对照实验时保持这些组件版本一致：

- 文本编码器：`qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`
- 视频 VAE：`minimax_h3_video_vae_fp16.safetensors`
- 音频 VAE：`minimax_h3_audio_vae_fp32.safetensors`

工作流定义：[T2V](../src/lumenx_prism/workflows/h3-t2v-standalone-v1.json) · [Ref2VA](../src/lumenx_prism/workflows/h3-ref2va-standalone-v1.json) · [FL2VA](../src/lumenx_prism/workflows/h3-fl2va-standalone-v1.json)

以上文件名已从 Prism 工作流核对。在线模型配置没有返回 checkpoint 文件名，远端磁盘上的实际文件和 SHA-256 需在首次联调时登记。

## 2. 量化同事交付什么

| 交付项 | 需要记录的内容 |
|---|---|
| 来源 | repo ID、Ref2VA 或 FL2VA、上游 commit/revision、原始权重文件或分片清单及 SHA-256 |
| 量化配置 | 方法、精度、量化范围、保留高精度的层、是否做 pruning 或 convrot。使用校准数据时记录样本口径和配置 |
| 产物 | 可加载的权重文件名、大小、SHA-256、内部权重格式，以及下载或传输位置。新产物使用独立文件名，便于与现有 INT8 对照 |
| 加载方式 | ComfyUI 与 H3 节点版本、所需运行库、加载节点及参数。如果要改工作流，交付可导入的最小 JSON |
| 复现与结果 | 量化脚本版本、运行命令、测试 GPU 与驱动、样例参数、日志、耗时、显存采样口径及原始输出 |

当前工作流使用 ComfyUI 的 `UNETLoader`。如果产物需要专用加载器或额外节点，交付时注明，便于 Prism 评估接入方式。模型来源与使用条款见[官方模型卡](https://huggingface.co/MiniMaxAI/MiniMax-H3)。

## 3. Prism 联调验收

1. **先验证加载。** 在独立测试工作流中加载新产物，核对实际使用的文件、哈希、节点版本和日志。
2. **同条件对照。** 用当前 INT8 作为基线，固定提示词、素材、尺寸、时长、种子、步数与音频开关。Ref2VA 权重跑 T2V 和多模态参考各一条，FL2VA 权重跑仅首帧和首尾帧各一条。
3. **记录收益和效果。** 比较峰值显存、冷启动与热跑耗时、任务成功率。视频侧人工检查人物一致性、动作、闪烁、参考帧衔接和音画同步。保留基线与候选视频供并排评审。
4. **登记通过版本。** 验收通过后再更新 Prism 对应工作流引用，保留旧权重文件和原工作流用于回退。

## 首次派单可直接转发

> Prism 的 MiniMax H3 官方 repo ID 是 `MiniMaxAI/MiniMax-H3`。请按本次目标选择 `Ref2VA/` 或 `FL2VA/` 的原始 BF16 权重，分别出包。Ref2VA 产物会验收 T2V 和多模态参考，FL2VA 产物会验收仅首帧和首尾帧。请随产物提供来源 revision、量化配置、文件 SHA-256、ComfyUI 加载方式，以及与当前 INT8 对照的样例和运行数据。
