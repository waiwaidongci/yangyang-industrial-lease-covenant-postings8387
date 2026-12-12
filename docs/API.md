# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 旧版复刊会签

| 动作 | 用途 |
| --- | --- |
| register-countersign-authorization | 报备六名复核员、1–16 个小组（每组 3–4 人）和 1–24 个班次，系统选定两边柜台的授权组并写保底指标，可重放 |
| read-countersign-authorization | 读取当前或指定授权及其保底总宗数、平常复刊班数、两业务保证班数 |
| open-countersign-case | 凭原答复号、当版场区检查报告号和旧版版次开一宗会签，一个原答复号只开一宗，可重放 |
| record-countersign-signature | 在 resume（复刊）或 archive（留档）柜台记录一名复核员的签字，可重放；同请求号重送只留一笔复核 |
| read-countersign-case | 凭原答复号查报告号、两边签字人、会签结论与授权快照 |
| list-countersign-cases | 按 open、closed 或 all 列宗卷，支持场区、版次与分页 |

授权结果字段：`guarantee_total` 是六人中任意一人整月请假时，复刊与留档当月能办成的最差总宗数；
`resume_shifts` 是无人请假时能办复刊的班数；`both_shifts` 是无论谁请假，复刊与留档各自至少可办
班数中的较小值。选择授权时按这三个字段依次最大化，保证保底总数不变时后两项不被无谓牺牲。

安全口径：复刊组与留档组两两至少共用两名复核员。纸签至多一人两边都签时，共用者中必有一人只在
一处签字，两个柜台无法同时凑齐各自的整组，因此不可能产生两份相反的有效意见。任一柜台先凑齐一个
授权整组即结案（结论为 `resume` 或 `archive`），另一意见未签齐时宗卷留在待办；结案后晚到的签字
仍登记但不再改变结论。

`restore-publication` 恢复旧版前增加会签门禁：该版次下只要还有未签齐的宗卷或任一宗结论为
`archive`，返回 409 `countersigns_unresolved`，当前版次不变；全部宗卷均以 `resume` 结案后才放行，
响应新增 `countersign_cases_checked`。从未开过会签的版次照常恢复。
