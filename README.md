# 线索自动分配引擎（assign_lead）

会员空间平台 · 业务员工作台 v1 · 工单 S3-SALES-007。本仓库只包含线索分配引擎、规则表模型与迁移、单元/并发测试；**不含**规则配置接口与页面（按工单范围）。

## 1. 技术栈与目录

- Python 3.11+、FastAPI、SQLAlchemy 2、Alembic、PostgreSQL 16、Redis（`SET NX PX` + Lua 释放锁）
- `app/models.py`：`sales_assignment_rules` / `leads` / `lead_ownership_logs` 三张表，均含 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`
- `app/rules.py`：规则排序与 conditions 匹配（`site_id`、`source_channels`、`industries`、`intent_space_types`、`intent_seats`）
- `app/work_hours.py`：工作时间解析与下一个工作时段起点计算（半开区间 `[开始, 结束)`，支持多时段与工作日）
- `app/engine.py`：`assign_lead()` 与 `dispatch_due_leads()`，三种策略、资格过滤、公海、归属日志
- `app/locks.py`：Redis 分布式锁与轮询游标
- `app/iam.py`：S2-IAM 接口桩（`IamDirectory` 协议 + `InMemoryIamDirectory`）
- `app/api.py`：FastAPI 薄封装（健康检查、单条分配、到期线索派发）；`app/scheduler.py`：定时派发 CLI
- `alembic/versions/0001_lead_assignment.py`：建表、索引、约束

## 2. 规则表与匹配语义

`sales_assignment_rules` 字段：`name`、`priority`（数字越小越先）、`enabled`、`conditions`(JSONB)、`strategy`、`member_user_ids`(JSONB 数组)、`work_hours`(JSONB)。

匹配顺序固定为 `priority ASC, id ASC`（同优先级用规则 id 兜底，保证并发与重放结果一致）：

1. 只取本 `org_id`、`enabled=true`、`deleted_at IS NULL` 的规则；
2. 规则带 `site_id` 时必须等于线索 `site_id`；
3. `conditions.site_id` 存在时同理；
4. `conditions.source_channels` / `industries` / `intent_space_types` 为列表，线索字段必须命中其中一个（列表为空或缺省表示不限）；
5. `conditions.intent_seats` 为 `{"min": 2, "max": 6}`（边界包含），缺省的一侧不限制；
6. 第一条命中的规则即最终规则，后续规则不再参与。

无规则命中：线索 `status=public_sea`，归属日志 `action=to_public_sea`、`reason` 含 `reason=no_rule_matched`。

## 3. 三种策略

| strategy | 选择方式 | 备注 |
| --- | --- | --- |
| `round_robin` | 在**当前可用成员**列表上按 Redis 游标取模轮询 | 游标 key `sales:assignment:rr:{rule_id}`，单调递增；成员请假/停用/达上限时从候选集中剔除 |
| `least_holding` | 取当前持有线索数最少的成员；并列按 `member_user_ids` 顺序 | 持有数按 `leads.status='assigned' AND deleted_at IS NULL` 统计 |
| `fixed_user` | 固定分配 `member_user_ids[0]` | 该成员不可用时**不**改派他人，线索进入公海，`reason=fixed_user_unavailable` |

成员资格：S2-IAM 返回 `status=active` 且 `已持有数 < max_holding` 才可用；`on_leave` / `disabled` / IAM 查不到的成员一律跳过。

成员全部不可用（含全部达持有上限）：线索进入公海，日志 `action=to_public_sea`，`reason` 形如
`rule=<rule_id>;strategy=round_robin;reason=all_members_unavailable;detail=holding_limit`，
`detail.members[]` 逐人记录 `status`、`held`、`max_holding`、`reason`（`holding_limit` / `on_leave` / `disabled` / `unknown_member`）。

分配成功：`reason` 固为 `rule=<rule_id>;strategy=<strategy>`，`user_id` 单独落库，`detail` 记录 `held_before` 与当次可用成员快照。

## 4. 工作时间与顺延

`work_hours` 支持三种写法：

- `null`：全天可分配；
- `"09:00-19:00"`：按 `ASSIGNMENT_TIMEZONE`（默认 `Asia/Shanghai`）每天生效；
- `{"timezone": "Asia/Shanghai", "days": [1,2,3,4,5], "windows": ["09:00-12:00", "13:00-19:00"]}`：按 ISO 星期（1=周一）与多个时段生效，时段不得跨零点，区间为 `[开始, 结束)`。

非工作时间进入的线索：`status=pending_assignment`，写 `action=defer` 日志（`reason` 含 `outside_work_hours` 与 `next=<下一个工作时段起点>`），`deferred_until` 记录下次可分配时刻。`dispatch_due_leads(now)` 只处理 `deferred_until <= now` 的线索，因此可以冻结时间重放：08:59 不分配，09:00 整点分配。

## 5. 并发、确定性与重放

单条分配的关键顺序：

1. `SELECT ... FOR UPDATE` 锁定线索行（同一线索并发只会分配一次，其余请求返回 `already_assigned`）；
2. 按 `(priority, id)` 选规则并判定工作时间；
3. 取该规则的 Redis 分布式锁 `sales:assignment:lock:{org_id}:{rule_id}`（`SET NX PX`，token 校验后 Lua 删除，等待上限可配）；
4. 锁内重新统计成员持有数、过滤资格、按策略选人、写线索与归属日志、提交事务，最后释放锁。

因此 20 条线索并发分给 4 人时，轮询游标在锁内串行推进，每人恰好 5 条；持有数统计也在锁内完成，避免并发超发。

可重放性：规则顺序有确定的第二排序键（规则 id）；轮询游标是单调计数器，清空游标后同一批线索会得到同一序列；对已分配线索重复调用不会产生第二条 `assign` 日志，也不会推进游标；公海线索重复调用返回 `already_in_public_sea`。

## 6. 运行方法

环境变量（只从环境变量读取，仓库不含任何口令）：

```
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:<port>/<database>
REDIS_URL=redis://<host>:<port>/<db>
ASSIGNMENT_TIMEZONE=Asia/Shanghai
LEAD_DEFAULT_MAX_HOLDING=20
ASSIGNMENT_LOCK_TTL_MS=30000
ASSIGNMENT_LOCK_WAIT_MS=10000
IAM_DIRECTORY_JSON=[]
```

初始化与启动：

```
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn app.api:app --port 8000
```

接口（仅引擎调用面，不是规则配置接口）：

- `GET /healthz`
- `POST /internal/assignment/leads/{lead_id}`：分配单条线索，可选查询参数 `now`（ISO-8601，用于回放）
- `POST /internal/assignment/dispatch-due`：派发到期的顺延线索，body 可传 `{"now": "...", "limit": 500}`

定时任务（外部调度器调用）：

```
python -m app.scheduler dispatch-due --at 2026-12-08T09:00:00+08:00
```

## 7. 测试方法

测试需要真实的 PostgreSQL 16 与 Redis（会重置测试库的 `public` schema，务必使用一次性测试库）：

```
python -m pip install -r requirements.txt
$env:TEST_DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<test_database>"
$env:TEST_REDIS_URL="redis://<host>:<port>/<disposable_db>"
python -m pytest -q
```

用例按验收标准分组：

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_strategies.py` | 三种策略各自的结果、请假/停用跳过、固定分配不可用转公海 |
| `tests/test_concurrency.py` | 20 条线索并发分给 4 人轮询恰好每人 5 条；并发 least_holding 均衡；同一线索并发只产生一个归属 |
| `tests/test_public_sea.py` | 全部成员达持有上限/混合不可用/无成员时进入公海，断言 reason 与 detail |
| `tests/test_work_hours.py` | 冻结时间：夜间顺延、08:59 不分配、09:00 分配、周末顺延到周一、午休时段 |
| `tests/test_conditions.py` | 优先级、conditions 各维度、停用/软删规则、无规则命中 |
| `tests/test_replay.py` | 幂等重放、游标重置后的确定性、同优先级按 id 兜底 |
| `tests/test_api_smoke.py` | FastAPI 健康检查 |

## 8. 与 S2-IAM 的对接点

`app/iam.py` 定义 `IamDirectory.get_members(org_id, user_ids) -> {user_id: IamMember}`，`IamMember` 只需三个字段：`user_id`、`status`（`active` / `on_leave` / `disabled`）、`max_holding`。

本仓库用 `InMemoryIamDirectory` 作为接口桩，测试与本地运行都通过它注入成员；API 进程可用 `IAM_DIRECTORY_JSON` 注入虚构成员。接入真实 S2-IAM 时，实现同一协议（HTTP 适配器）并在构造引擎时传入即可，引擎其余逻辑不变。

## 9. 边界说明

- 规则配置接口/页面不在本工单范围，规则数据由其他工单写入本表；
- 公海线索的后续人工认领/再分配不在本工单范围；
- Redis 锁为单实例分布式锁（非 Redlock），TTL 与等待时间可配；若 Redis 不可用，分配会快速失败而不是降级为无锁分配；
- `dispatch_due_leads` 需由外部定时器触发（HTTP 或 CLI），仓库不内置常驻调度进程。
