# 视频任务历史筛选与清理

以下列表接口共用筛选规则，条件在数据库分页前执行：

- `GET /v1/idv2v/jobs`
- `GET /v1/remake/jobs`
- `GET /v1/style-transfer/jobs`

| 查询参数 | 说明 |
| --- | --- |
| `status` | `queued`、`running`、`succeeded`、`failed`、`cancelled`；省略表示全部 |
| `review` | `all`（API 默认）、`unreviewed`、`reviewed`；页面默认 `unreviewed` |
| `quality_status` | `pending_review`、`accepted`、`rejected`；省略表示全部 |
| `created_after` / `created_before` | 包含边界的提交时间范围，ISO 8601，必须包含时区 |
| `name_prefix` | 名称的字面前缀，非正则表达式，最多 150 字符 |
| `sort` | `created_desc`（默认，新到旧）或 `created_asc`；同时间按 ID 稳定排序 |
| `limit` / `offset` | 每页 1～50 条，默认 20 条；偏移默认 0 |

`reviewed_at` 非空或效果为 `accepted` / `rejected` 的任务属于已手动评审。兼容没有评审时间的旧任务；保存评审后即使选回 `pending_review`，也属于已手动评审。人物控制预览的检查结论不算最终视频效果评审。

返回 `items`、`total`、`has_more`、`limit`、`offset`。`total` 为全部匹配任务数。原有 IDV2V / Remake 的 `case_id`、`style_plan_id` 过滤仍可叠加。详情和列表返回 `reviewed_at`。

示例：`/v1/idv2v/jobs?review=unreviewed&status=succeeded&sort=created_asc`。

## IDV2V 批量删除

`POST /v1/idv2v/jobs/bulk-delete`，沿用服务认证：

```json
{
  "name_prefix": "夜间批测",
  "job_ids": ["00000000-0000-0000-0000-000000000001"]
}
```

必须显式提供 1～500 个任务 UUID 和非空名称前缀。仅删除同时匹配 ID、字面前缀、IDV2V 生成类型且状态为 `succeeded` / `failed` / `cancelled` 的任务。排队、执行中、其他类型或名称不符的任务被跳过。

返回 `deleted_count`、`deleted_ids`、`skipped_count`、`batch_id`。重复 ID 去重，重复删除跳过。删除为软删除：任务记录写入 `deleted_at`、`deletion_batch_id`、`deletion_reason`、`deletion_name_prefix` 并从列表排除，完整记录、媒体和控制准备数据保留，不取消 GPU 执行。详情仍可按原 ID 追溯。

页面先收集当前筛选的所有分页结果，确认数量后再提交；必须先应用名称前缀，超过 500 条时要求缩小范围。
