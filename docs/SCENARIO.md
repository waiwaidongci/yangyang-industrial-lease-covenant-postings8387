# 轻工场地租用公示的使用限制与批准项的操作演示

在工程根目录对新库运行 `python3 -m service --db state/demo.sqlite3 demo`。输出逐步列出结构化响应。使用 `python3 -m service actions` 获取其余操作，`check-amendment-watermarks` 是一个可单独调用的业务入口。按下表准备前置状态后，再执行该动作。

| 步骤 | 动作 | 核对字段或状态 |
| --- | --- | --- |
| 1 | `stage-covenant-postings` | `accepted`、`rejected` |
| 2 | `source-rejections` | `rejected` |
| 3 | `publish-lease-index` | `generation`、`applied` |
| 4 | `search-lease-covenants` | `outcome`、`scope`、`generation` |
| 5 | `check-amendment-watermarks` | `status`、`violations`、`generation` |
| 6 | `record-covenant-inquiry` | `outcome` |
| 7 | `open-repair-case` | `created` |
| 8 | `resolve-repair-case` | HTTP 409 |
| 9 | `stage-covenant-postings` | `accepted`、`rejected` |
| 10 | `publish-lease-index` | `generation`、`applied` |
| 11 | `check-amendment-watermarks` | `status`、`violations`、`generation` |
| 12 | `search-lease-covenants` | `outcome`、`scope`、`generation` |
| 13 | `replay-reading-trace` | `changed`、`outcome` |
| 14 | `resolve-repair-case` | `status`、`report` |
| 15 | `review-reading-trace` | `review_sequence` |
