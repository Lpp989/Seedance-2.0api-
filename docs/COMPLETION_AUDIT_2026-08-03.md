# 公网产品化完成审计 — 2026-08-03

本审计以 `DEVELOPMENT_EXECUTION_PLAN.md` 为施工基线。结论：P0～P9 完成；P10-01～P10-09 和全部可离线实施、测试、staging 与恢复内容完成。P5-17、P10-10～P10-12 只剩下无法由本地仓库伪造的外部输入或生产变更证据，因此不冒充已上线签字。全程只使用 fake provider、mock 探测和合成媒体，没有提交真实或可能收费的上游视频任务。

## P0～P10 状态

| 阶段 | 状态 | 已验证结果 |
|---|---|---|
| P0 范围冻结 | 完成 | BYOK、状态机、协议边界、风险与验收口径冻结；旧入口和数据面盘点完成。 |
| P1 PostgreSQL 基线 | 完成 | Alembic `0001`～`0008` 可从空库事务升级，`current` 位于 head，`check` 无漂移；真实 PG repository/事务测试通过。 |
| P2 认证与会话 | 完成 | Argon2id、HttpOnly Cookie、刷新轮换/重放撤销、Origin 校验、分布式限流和前端 single-flight 通过。 |
| P3 多租户隔离 | 完成 | 凭据、对话、任务、媒体和对象路径均 owner-scoped；跨用户负向矩阵返回 404。 |
| P4 多凭据与映射 | 完成 | 加密 CRUD、掩码、默认唯一、轮换、模型、映射版本、SSRF 与设置页通过。 |
| P5 Provider | 完成（P5-17 外部阻塞） | Microflow、兼容 REST、fake 与声明式 REST contract、收费确认和未知提交保护通过；未宣称未知 Volcengine 协议。 |
| P6 独立 Worker | 完成 | `SKIP LOCKED` 租约、崩溃恢复、重试封顶、预停机、禁用凭据续跑、幂等媒体最终化通过。 |
| P7 媒体安全 | 完成 | 流式限额、魔数/解码、私有下载、SSRF、确定性对象、tombstone 和 orphan dry-run 通过。 |
| P8 前端与 E2E | 完成 | 首次注册配置→fake 任务→Worker→媒体→退出、草稿/刷新、双用户隔离和 390 px 视口通过。 |
| P9 安全与运维 | 完成 | 管理审计、安全头、Redis Lua 限流、结构化脱敏日志、Web 多进程和 Worker 私网指标、告警规则、0 高危扫描及 HTTPS DAST 通过。 |
| P10 上线 | 离线完成（外部阻塞） | P10-01～09、SQLite 迁移/回滚/幂等、加密 PG/媒体恢复、负载、完整 Compose、TLS、日志轮转、帮助/FAQ 均通过；P10-10～12 等待下述生产输入。 |

## 最终退出证据

- 数据迁移：SQLite dry-run、分批导入、计数/归属/文件验证、精确 manifest 回滚、再次导入和幂等均通过；raw provider request/response 未迁移。
- 恢复：加密 PostgreSQL custom dump 恢复到独立数据库后 users/conversation/task/message/media 为 `1|1|1|1|1`；媒体恢复 SHA-256 与源一致。
- 并发与收费保护：两个 Worker 只领取一次，最终化只写一个媒体记录；创建超时未知不会盲目重复 POST；所有真实收费调用保持禁用。
- 容器：PostgreSQL、Redis、Web、Worker、Nginx 全部 healthy；DB/Redis/Web 不发布主机端口；Web/Worker 只读根文件系统、非 root 应用 UID/GID 10001、持久卷和一次性属主初始化生效。
- 可观测性：Web 两进程聚合指标、受保护 `/metrics`、Worker 私网 `:9100`、依赖/存储/队列/租约/结果/时延、主机/备份/证书告警规则齐全；五个长期服务均使用 `local` 日志驱动的 20 MiB × 30 轮转。
- 安全：依赖审计无已知漏洞、Bandit 无高危、秘密扫描 18 个命中均为已审阅 fixture/example；HTTPS DAST 通过；日志、响应和告警抽样不含密钥、Cookie、提示词或签名媒体 URL。
- 容量：110 请求、0 错误、40.44 req/s，最差 P95 606.87 ms（门槛 2,000 ms）；初始基线为 2 Web、每进程 pool 10 + overflow 20、1 Worker、batch 10。

## 最终验证矩阵

| 命令/检查 | 结果 |
|---|---|
| `uv run alembic upgrade head && uv run alembic current && uv run alembic check` | 空库 `0001`→`0008_media_storage_backend (head)`；无漂移 |
| `uv run python -m pytest -q`（真实测试 PG/Redis） | 75 passed、1 skipped、53 subtests，147.11 s |
| `RUN_BROWSER_E2E=1 uv run python -m pytest -q tests/e2e/test_product_flow.py` | 1 passed，44.74 s；只有上游库弃用警告 |
| `node --test tests/js/auth_singleflight.test.mjs` | 1 passed |
| `uv run ruff check .` / `uv run mypy` | 全仓通过 / 40 source files 零问题 |
| `uv run python -m scripts.security_scan` | dependency audit、Bandit 高危、secret gate 全通过 |
| `uv run python -m scripts.basic_dast --base-url https://localhost:18443 --ca-file ...` | PASS |
| 完整 Compose HTTP/指标/日志检查 | readiness/help/FAQ 200；metrics 200/401；Worker up；五服务 healthy 且 `local/20m/30` |

最终镜像摘要前缀与 Docker Scout 结果：应用 `6073f5f72630`（0C/0H/0M/0L）、PostgreSQL `6d2de3b9c6f1`（0C/0H）、Redis `6ab0b6e73817`（0C/0H）、Nginx `97d490c12ba5`（0C/0H）。

## 唯一剩余的外部条件

1. **P5-17 正式 VolcengineProvider**：需要部署方提供正式协议文档、测试凭据和明确的非收费验证方式；仓库不会猜协议或付费探测。
2. **P10-10 生产切流**：需要真实旧生产服务/SQLite/媒体/秘密清单、变更窗口、流量回切入口和有权签字的恢复负责人；离线冻结、备份、迁移、核对和回滚工具已完成。
3. **P10-11 命名灰度**：需要管理员与少量具名灰度账号、约定观察时长、产品负责人开放注册授权；任何真实 provider smoke 还需要单独明确授权，fake 全周期已完成。
4. **P10-12 生产基础设施**：需要生产域名、DNS、CA 证书、秘密管理系统、Prometheus/Alertmanager 或等价告警目标、可接收的 webhook，以及具名主/备 on-call、安全隐私和 DNS 负责人；staging TLS、续期命令、指标、告警规则、backup timer 和 runbook 已完成。

在以上输入到位前，生产 `REGISTRATION_ENABLED` 必须保持 `false`，按 `docs/GO_LIVE_CHECKLIST.md` 留证，不得把 P10 标记为正式完成。
