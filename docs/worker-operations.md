# Worker 运行与维护

更新：2026-11-12。231 分别运行图片、视频、文本、人物一致性检测和校准 worker。

## 进程职责

| 管理组件 | capabilities | 处理范围 | 日志 |
|---|---|---|---|
| api | — | HTTP 请求、提交及查询 | logs/api.log |
| image-worker | image | 图像制作台、提示词生图及批量子任务的图片生成 | logs/image-worker.log |
| video-worker | video | 分镜视频、T2V、FL2VA、新旧 Ref2VA 视频生成 | logs/video-worker.log |
| text-worker | text | 实体提取、作品分集、规划、润色、分镜、批量编排及 CPU 视频合并 | logs/text-worker.log |
| identity-worker | identity | 原片、片段和校准候选的人物一致性检测，InsightFace 调用与离线标注 MP4 | logs/identity-worker.log |
| calibration-worker | calibration | 精确节选、重新检测子任务编排、FaceFusion 上传/查询、候选回收 | logs/calibration-worker.log |

每个 worker 同时处理一个任务；不同 GPU 的图片和视频可并行。同类任务仍由各自消费者串行执行，当前不是通用 GPU 集群弹性调度。视频合并属于 CPU 工作，仍可能等待文本 worker 完成当前任务。

任务保留在原 MongoDB ai_jobs 集合，任务编号、created_at、幂等键、输入与版本不迁移。分进程不改变 HTTP 契约或模型绑定；服务地址与 resource_group 继续从 model_comfigs、comfyui_api_config 读取。

## 231 管理命令

在 /data/aigc/lumenx-prism 执行：

```bash
./scripts/prismctl.sh status all
./scripts/prismctl.sh restart image-worker
./scripts/prismctl.sh restart video-worker
./scripts/prismctl.sh restart text-worker
./scripts/prismctl.sh restart identity-worker
./scripts/prismctl.sh restart calibration-worker
./scripts/prismctl.sh logs calibration-worker -f
./scripts/prismctl.sh logs image-worker -f
./scripts/prismctl.sh logs video-worker -f
# worker 是图片＋视频进程组别名，不包含文本 worker
./scripts/prismctl.sh restart worker
# 默认 all，管理 API 和五个 worker
./scripts/prismctl.sh start
```

start、stop、restart、status、logs 均支持具体组件。管理脚本仅操作 PID 回执和进程起始时间、工作目录、模块校验通过的进程。日志追加写入，不删除旧 worker.log。

从旧部署迁移：同步代码后运行 restart worker；脚本先向旧 worker 发 SIGTERM，等待它完成当前任务、落库并退出，再启动两个新进程。默认等待 1200 秒，超时不强杀、不启动替代进程；检查旧日志和原上游任务后重试。直接 start image-worker/video-worker 遇到旧合并进程仍存活会拒绝启动。

## 资源保护

- 同一物理 GPU 的配置必须使用相同 resource_group，跨进程通过 ai_resources 互斥；不同端口不代表不同 GPU。
- 保留全局 GPU 暂停、单任务暂缓、每组 FIFO 和显存不足重查。手动暂缓不会因重启或显存充足自动恢复。
- 上游 prompt_id 和已完成候选继续持久化，重启后查询原执行；未知占用的锁不会按时间强行删除。
- ComfyUI 外部任务不受 Prism 锁控制，仍依赖原生队列及显存预检。
- API 与所有 worker 必须使用同一数据库和媒体目录；本地调试不要同时消费 231 队列却使用另一份本地媒体目录。

## 校准服务排查

校准父任务类型为 `identity_calibration`，原片／片段及候选检测子任务为 `identity_detection`。校准 worker 按持久化阶段分步执行，步骤间可重新入队；结合 `calibration_state.stage` 判断进度，不能只看 queued。API 受理后不等待整条链路完成。

- 连接配置只读取 MongoDB `model_comfigs` 中的 FaceFusion 配置；无 API key，不发送 Authorization。该设置不改变 Prism 自身的服务令牌机制。
- 两个 worker 必须都存活，使用同一数据库和媒体目录。只启动校准 worker，任务可能持续等待检测子任务。
- FaceFusion 推理不受 Prism ComfyUI 暂停开关及资源组锁控制；其外部任务编号保存在父任务状态中。
- 重启后继续已保存的外部任务和子任务。总等待超时不会自动取消 FaceFusion；先查询外部状态，避免重复新建。
- 日志追加到 `logs/calibration-worker.log`；检测问题查看 `logs/identity-worker.log`，HTTP 提交问题查看 `logs/api.log`；外部推理日志在 FaceFusion 服务。

当前没有校准任务取消或直接重试接口。停止进程是运维操作，不能当作取消外部推理。

## 本地调试与验证

README 提供五个独立终端命令；当前 VS Code 的 Prism: API + Workers 调试 API 与图片、视频、文本三个消费者，检测和校准 worker 需另外启动。all（默认值）和 gpu 仅为旧启动方式保留，不会自动生成额外进程；新部署应显式指定 image、video、text、identity、calibration。

自动化验证在独立模拟数据库和 provider 上覆盖：不同 GPU 的图片在视频执行中完成、消费者类型隔离、同组互斥、暂停保留、安全排空、停止超时与重复启动。完整回归通过，1 项可选测试跳过；未为此次切换额外提交真实生成任务。
