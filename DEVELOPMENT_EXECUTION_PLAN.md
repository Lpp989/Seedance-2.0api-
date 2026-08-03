# Seedance 2.0 公网产品化开发执行计划

> 本文是后续开发的施工主文档；`PRODUCTION_UPGRADE_PLAN.md` 负责说明产品方向和架构理由。若两份文档冲突，以本文的实施顺序、验收门槛和状态记录为准，并同步修正文档冲突。
>
> 版本：v1.1
> 制定日期：2026-07-17｜更新日期：2026-08-03
> 默认目标：保留现有本地数据，升级为开放注册、多用户隔离、多提供商 BYOK、PostgreSQL、独立任务 Worker、Docker 公网部署的生产应用。

---

## 1. 使用方法

后续任何开发者或 Codex 开始工作前必须：

1. 阅读本文件和 `PRODUCTION_UPGRADE_PLAN.md`。
2. 查看本文“执行状态看板”和最近一条开发记录。
3. 运行基线检查，确认工作区既有改动，不覆盖用户修改。
4. 一次只推进一个阶段中的一个可验证任务。
5. 代码、迁移、测试和文档必须在同一个任务中闭环。
6. 通过该阶段的退出门槛后，才能把状态改为完成并进入下一阶段。
7. 遇到架构变化时先记录 ADR（架构决策记录），禁止静默偏离本计划。

### 每次开发开始命令

```powershell
git status --short
git branch --show-current
$env:PYTHONPATH='.'
uv run --with pytest pytest -q
```

如果基线测试在修改前失败，先记录失败项和原因；不要把既有失败误报为本次回归。

### 每次开发结束要求

- 运行与改动相关的单元测试、集成测试和静态检查。
- 更新本文对应任务的复选框。
- 在“开发记录”中写明日期、范围、验证命令、结果和遗留问题。
- 若数据库或 API 契约变化，同步更新迁移文件、`.env.example` 和 README。
- 不得提交真实 API Key、JWT 密钥、加密密钥、用户媒体或生产数据库。

---

## 2. 当前基线与已知风险

### 当前技术基线

- Python 3.12、FastAPI、Jinja2、原生 JavaScript/Alpine、SQLite/aiosqlite。
- 所有业务路由聚合在 `app/routers/__init__.py`。
- 数据库表由 `app/database.py:init_db()` 在启动时直接创建和轻量迁移。
- `app/volcano_api.py` 使用全局 `volcano_api` 单例和全局 Seedance 配置。
- `app/task_worker.py` 在 FastAPI lifespan 内启动后台轮询。
- 现有测试覆盖 Microflow 请求、任务安全和部分临时存储，但没有认证、多租户、PostgreSQL和浏览器端到端测试。

### 必须修复的已知风险

1. `local_user` 分布在数据库、任务、对话、媒体、存储路径和 Worker 中。
2. 多个数据库函数虽然接受 `user_id`，内部仍硬编码 `_LOCAL_USER` 或缺少用户过滤。
3. 单资源查询、更新和删除多数只按资源 ID，存在未来 IDOR/越权风险。
4. Uvicorn 多 worker 会让 lifespan 为每个进程各启动一个轮询器，可能重复查询和转存同一任务。
5. 全局 API 设置接口会修改 `.env` 和全局单例，不适用于多用户。
6. 原始上游请求/响应可能含敏感 URL 或用户内容，不能未经脱敏长期保存。
7. 自定义 API 端点会引入 SSRF、重定向绕过和 DNS rebinding 风险。
8. 当前内存并发限制和未来内存限流在多进程部署下不可靠。
9. SQLite 轻量迁移不可审计、不可可靠回滚，不适合生产。
10. 输出目录持续增长，删除数据库记录和删除物理文件需要一致的清理策略。

---

## 3. 已确定的架构决策

以下决策视为默认实施约束。若要改变，必须新增 ADR 并说明迁移影响。

### 3.1 应用与数据

- 生产数据库：PostgreSQL 16。
- 数据访问：SQLAlchemy 2.x AsyncSession + asyncpg。
- 数据迁移：Alembic；生产环境禁止启动时自动改表。
- 主键：应用生成的 UUID，API 中按字符串传输。
- 时间：数据库使用 `TIMESTAMPTZ`，统一保存 UTC。
- JSON：PostgreSQL 使用 JSONB，进入数据库前必须经过 Pydantic Schema 校验。
- 缓存与分布式限流：Redis 7；Redis 不作为唯一事实来源。

### 3.2 认证与会话

- access token：短期 JWT，HttpOnly Cookie，默认 15 分钟。
- refresh token：256 位以上不透明随机值，Cookie 保存明文，数据库只保存 HMAC/SHA-256 哈希，默认 7 天。
- refresh token 每次刷新都轮换；旧令牌重放时撤销整个会话族。
- 密码哈希：Argon2id 优先；若兼容环境受限再使用 bcrypt，并通过 ADR 记录。
- Cookie：生产环境 `Secure`、`HttpOnly`、`SameSite=Lax`、`Path=/`；不设置宽泛父域 Domain，除非确有跨子域需要。
- 修改状态的接口执行 Origin 校验；跨站部署时再增加 CSRF Token。
- 注册默认开放，但必须支持环境变量关闭注册和后续邮箱验证扩展。

### 3.3 多提供商 BYOK

- 用户可以保存多套 API 凭据，每个任务必须明确选择 `credential_id` 和 `model_id`。
- API 接入采用三级体系：内置代码适配器、兼容协议适配器、声明式自定义 REST 适配器。
- 内置和兼容协议类型来自服务端白名单注册表；用户不能上传或执行自定义 Python/JavaScript 代码。
- 常规 REST/JSON API 可通过受限的声明式映射描述鉴权、请求、字段提取、状态和结果，不允许声明任意脚本、模板表达式或系统调用。
- 相同协议的兼容端点可以复用适配器，但必须通过 URL 安全校验和契约测试。
- AI 可以根据 OpenAPI、文档或脱敏示例生成映射草稿，但必须经过 Schema 校验、沙盒测试、流程验证和用户确认。
- 生产运行时禁止由 AI 临时猜测响应字段、修改映射或决定重试行为。
- OAuth、复杂请求签名、WebSocket/SSE、分片上传和多阶段工作流仍需平台开发专用代码适配器。
- 第一适配器是当前 Microflow 协议，先保证现有功能不回退。
- 火山引擎直连等适配器只有在取得其正式 API 文档和测试账号后实施。
- API 密钥使用版本化信封加密；服务端支持旧密钥解密和渐进式重加密。

### 3.4 后台任务

- Web 进程不再启动长期轮询器。
- Docker 中使用独立 `worker` 服务运行轮询循环。
- 任务领取使用 PostgreSQL 行锁/租约，保证多个 Worker 下至多一个执行者处理同一轮询或转存步骤。
- 上游创建请求必须保留现有幂等设计，并把幂等范围限定到 `user_id + credential_id`。
- 任务永远使用创建时记录的凭据、提供商和模型，不能读取用户当前默认值。

### 3.5 存储

- 所有对象键格式：`users/{user_id}/{category}/{uuid}.{ext}`。
- 原始文件名只作为展示元数据，不参与物理路径拼接。
- 数据库资源归属和对象路径归属必须同时校验。
- 本地文件、OSS、临时外链均通过统一 Storage 接口访问。
- 用户删除先标记记录，再由清理任务删除对象；失败可重试，避免数据库与文件状态永久不一致。

---

## 4. 目标架构

```mermaid
flowchart LR
    U["Browser"] --> N["Nginx / HTTPS"]
    N --> W["FastAPI Web"]
    W --> P[("PostgreSQL")]
    W --> R[("Redis")]
    W --> S["Storage adapter"]
    W --> PR["Provider registry"]
    PR --> M["Microflow adapter"]
    PR --> V["Volcengine adapter"]
    PR --> D["Declarative REST adapter"]
    PR --> O["Other compatible adapters"]
    K["Task Worker"] --> P
    K --> R
    K --> S
    K --> PR
```

### 推荐代码结构

```text
app/
├── api/
│   ├── deps.py
│   ├── errors.py
│   └── routers/
│       ├── auth.py
│       ├── credentials.py
│       ├── providers.py
│       ├── tasks.py
│       ├── conversations.py
│       ├── media.py
│       ├── admin.py
│       └── health.py
├── core/
│   ├── config.py
│   ├── security.py
│   ├── encryption.py
│   ├── csrf.py
│   ├── rate_limit.py
│   └── logging.py
├── db/
│   ├── base.py
│   ├── session.py
│   ├── models/
│   └── repositories/
├── providers/
│   ├── base.py
│   ├── schemas.py
│   ├── registry.py
│   ├── url_safety.py
│   ├── mapping_schema.py
│   ├── declarative.py
│   ├── sandbox.py
│   ├── microflow.py
│   └── volcengine.py
├── services/
│   ├── auth.py
│   ├── credentials.py
│   ├── task_submission.py
│   ├── task_finalization.py
│   ├── media.py
│   └── user_cleanup.py
├── storage/
│   ├── base.py
│   ├── local.py
│   ├── oss.py
│   └── temporary.py
├── workers/
│   ├── main.py
│   └── task_poller.py
├── static/
└── template/
```

不要求一次性移动所有文件。每次移动必须保持导入兼容并由测试覆盖，禁止为了目录美观进行无功能价值的大爆炸重构。

---

## 5. 数据模型最终草案

模型名称和字段可在实现时微调，但所有权、唯一性、删除行为和索引不得省略。

### 5.1 用户和会话

#### `users`

- `id UUID PRIMARY KEY`
- `username VARCHAR(50) NOT NULL`
- `username_normalized VARCHAR(50) UNIQUE NOT NULL`
- `email VARCHAR(320) NOT NULL`
- `email_normalized VARCHAR(320) UNIQUE NOT NULL`
- `password_hash TEXT NOT NULL`
- `is_active BOOLEAN NOT NULL DEFAULT TRUE`
- `is_admin BOOLEAN NOT NULL DEFAULT FALSE`
- `registration_source VARCHAR(30) NOT NULL DEFAULT 'public'`
- `created_at / updated_at TIMESTAMPTZ NOT NULL`
- `deleted_at TIMESTAMPTZ NULL`

#### `user_sessions`

- `id UUID PRIMARY KEY`
- `user_id UUID NOT NULL REFERENCES users ON DELETE CASCADE`
- `family_id UUID NOT NULL`
- `refresh_token_hash CHAR(64) UNIQUE NOT NULL`
- `user_agent_hash TEXT NULL`
- `ip_prefix TEXT NULL`，只保存满足隐私需求的最小粒度
- `expires_at / created_at / last_used_at TIMESTAMPTZ`
- `revoked_at TIMESTAMPTZ NULL`
- 索引：`(user_id, revoked_at)`、`expires_at`

#### `security_audit_events`

- 登录成功/失败、刷新令牌重放、密码修改、凭据增删改、管理员操作。
- 不记录密码、Cookie、API Key、Authorization 或完整请求体。
- 默认保留 90 天，保留期可配置。

### 5.2 API 凭据和模型

#### `user_api_credentials`

- `id UUID PRIMARY KEY`
- `user_id UUID NOT NULL REFERENCES users ON DELETE CASCADE`
- `name VARCHAR(80) NOT NULL`
- `provider_type VARCHAR(50) NOT NULL`
- `base_url TEXT NOT NULL`
- `encrypted_secret BYTEA/TEXT NOT NULL`
- `encryption_key_version VARCHAR(30) NOT NULL`
- `extra_config JSONB NOT NULL DEFAULT '{}'`
- `is_default / is_enabled BOOLEAN`
- `last_test_status / last_test_message / last_tested_at`
- `created_at / updated_at / deleted_at`
- 唯一约束：活跃记录内 `(user_id, name)` 唯一
- 约束：每个用户最多一个默认凭据；通过部分唯一索引保证

#### `user_api_models`

- `id UUID PRIMARY KEY`
- `credential_id UUID REFERENCES user_api_credentials ON DELETE CASCADE`
- `display_name VARCHAR(100)`
- `upstream_model VARCHAR(200)`
- `capability_overrides JSONB DEFAULT '{}'`
- `is_enabled BOOLEAN`
- 唯一约束：`(credential_id, upstream_model)`

#### `provider_mappings`

- `id UUID PRIMARY KEY`
- `user_id UUID NULL`：NULL 表示平台维护的公共协议模板，非空表示用户私有映射
- `name / protocol_key / version`
- `mapping_schema_version VARCHAR(20) NOT NULL`
- `mapping JSONB NOT NULL`：只允许通过白名单 Schema 的声明式配置
- `source_type`：`manual / openapi_import / ai_draft / builtin`
- `validation_status`：`draft / schema_valid / connection_tested / flow_verified / disabled`
- `is_enabled BOOLEAN`
- `created_at / updated_at`
- 已被任务使用的映射版本不可原地修改；编辑时创建新版本
- 映射中禁止保存 API Key、Cookie、访问令牌或真实用户媒体

### 5.3 业务数据

现有 `conversations`、`chat_messages`、`tasks`、`media_library` 全部将 `user_id` 改为 UUID 外键且 NOT NULL。

`tasks` 新增或重命名：

- `credential_id UUID`：所用凭据；凭据软删除后仍保留引用。
- `provider_type VARCHAR(50)`：冗余保存任务创建时的提供商类型。
- `upstream_model VARCHAR(200)`。
- `upstream_task_id TEXT`：替代 `volcano_task_id`。
- `provider_snapshot JSONB`：只保存非敏感配置。
- `request_payload_redacted / response_payload_redacted JSONB`：替代未经约束的 raw 字段。
- `lease_owner / lease_expires_at`：Worker 领取租约。
- `submission_key` 唯一范围改为 `(user_id, submission_key)`。
- `request_fingerprint` 查询范围至少包含 `user_id`、`credential_id` 和时间。
- 索引：用户任务列表、活跃任务轮询、上游任务 ID、会话任务关系。

所有仓储层方法必须显式接收 `user_id`。只有 Worker 和管理员专用仓储允许跨用户查询，并在函数名中标出 `system_` 或 `admin_`。

### 5.4 旧数据迁移规则

- 默认保留 SQLite 数据。
- 迁移前由命令行创建一个 legacy owner 用户，并显式传入 `--owner-email`、`--owner-username`。
- 旧 `local_user` 的所有对话、消息、任务和媒体统一归属 legacy owner。
- 旧全局 Microflow 配置可选择导入为 legacy owner 的第一套凭据；导入时必须重新加密，日志不得输出密钥。
- 旧成本字段保留为历史审计信息，但不再用于平台扣费或拒绝任务。
- 迁移脚本可重复运行且不会重复写入；使用迁移批次表记录来源、校验和和完成状态。
- 迁移完成后核对每张表数量、空外键、孤儿记录、任务状态分布和媒体文件存在性。

---

## 6. 统一 API 和错误契约

### 6.1 响应约定

- 成功响应使用明确 Pydantic Response Model，禁止直接返回数据库对象或密钥字段。
- 错误统一为：

```json
{
  "error": {
    "code": "credential_not_configured",
    "message": "请先配置 API",
    "request_id": "...",
    "details": {}
  }
}
```

- `message` 可直接面向用户；`details` 不能包含秘密或内部堆栈。
- 每个响应附带或复用 `X-Request-ID`。

### 6.2 身份认证

| 方法 | 路径 | 作用 | 关键状态码 |
|---|---|---|---|
| POST | `/api/auth/register` | 注册并创建会话 | 201, 409, 422, 429 |
| POST | `/api/auth/login` | 登录并写入 Cookie | 200, 401, 403, 429 |
| POST | `/api/auth/refresh` | 轮换 refresh token | 200, 401 |
| POST | `/api/auth/logout` | 撤销当前会话并清 Cookie | 204 |
| POST | `/api/auth/logout-all` | 撤销用户全部会话 | 204 |
| GET | `/api/auth/me` | 当前用户和能力摘要 | 200, 401 |

用户名和邮箱登录是否同时支持在实现前固定为 Schema；默认登录标识允许用户名或邮箱，服务端统一规范化。

### 6.3 API 凭据

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/providers` | 已支持提供商、字段、默认端点和能力定义 |
| GET | `/api/settings/api-credentials` | 本人的凭据列表，只返回密钥掩码 |
| POST | `/api/settings/api-credentials` | 创建凭据 |
| GET | `/api/settings/api-credentials/{id}` | 获取本人凭据元数据 |
| PUT | `/api/settings/api-credentials/{id}` | 修改凭据；空 secret 表示保持不变 |
| DELETE | `/api/settings/api-credentials/{id}` | 软删除；运行中任务使用时返回 409 |
| POST | `/api/settings/api-credentials/{id}/test` | 测试鉴权和最小能力，不创建收费任务 |
| GET/POST/PUT/DELETE | `/api/settings/api-credentials/{id}/models...` | 管理该凭据可用模型 |

### 6.4 自定义 Provider 映射

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/provider-mappings/validate` | 静态验证映射 Schema 和安全边界 |
| POST | `/api/provider-mappings/import` | 从 OpenAPI/脱敏示例生成草稿，不直接启用 |
| POST | `/api/provider-mappings/{id}/test-connection` | 测试鉴权与无费用端点 |
| POST | `/api/provider-mappings/{id}/test-flow` | 用户明确授权后测试完整任务流程 |
| GET | `/api/provider-mappings` | 获取平台模板和本人私有映射 |
| POST | `/api/provider-mappings` | 保存映射草稿 |
| PUT | `/api/provider-mappings/{id}` | 创建新版本，不能修改已启用历史版本 |
| DELETE | `/api/provider-mappings/{id}` | 禁用本人未被运行任务依赖的映射 |

### 6.5 任务

- `POST /api/create_task` 请求新增 `credential_id`、`model_id` 和客户端 `submission_key`。
- 不再接受或信任客户端 `user_id` 查询参数。
- `GET /api/tasks`、`GET /api/check_status/{id}`、`DELETE /api/tasks/{id}`、`GET /api/video/{id}` 均从认证上下文取得 user ID。
- 对存在但不属于当前用户的资源统一返回 404，避免泄露资源存在性。
- 创建任务前按能力矩阵校验参数，错误码为 `provider_capability_mismatch`。
- 上游错误映射为稳定的站内错误码，不把上游完整响应直接返回浏览器。

---

## 7. 提供商适配器契约

### 7.0 三级适配体系

| 层级 | 适用范围 | 接入方式 | 可靠性要求 |
|---|---|---|---|
| 内置代码适配器 | 正式支持、协议复杂的提供商 | 平台开发并发布代码 | 完整单元、Contract 和真实 smoke test |
| 兼容协议适配器 | 与已支持协议同构的代理/网关 | 用户填写端点、密钥、模型 | URL 校验、连接测试和协议 Contract Test |
| 声明式 REST 适配器 | 常规 REST/JSON 异步任务 API | 可视化映射、OpenAPI/示例导入 | Schema、沙盒、完整流程验证、版本冻结 |

对外产品表述统一为：“支持内置 API、兼容协议 API，以及可视化映射接入的自定义 REST API。”禁止使用“任何 API 零配置自动适配”的绝对表述。

### 7.1 统一接口

每个提供商至少实现：

```python
class VideoProvider(Protocol):
    provider_type: str
    capabilities: ProviderCapabilities

    async def test_connection(self) -> ProviderHealth: ...
    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask: ...
    async def query_task(self, upstream_task_id: str) -> ProviderTaskStatus: ...
    async def cancel_task(self, upstream_task_id: str) -> CancelResult: ...
    async def download_result(self, url: str) -> AsyncIterator[bytes]: ...
```

### 7.2 能力矩阵

至少描述：

- 支持的模型与模型标识规则。
- 时长范围和步长。
- 分辨率和宽高比。
- 文生视频、首帧、尾帧、多参考图、参考视频、参考音频。
- 是否支持生成音频、水印、取消任务。
- 单任务引用数量、文件类型、文件大小限制。
- 创建、查询、下载超时和建议轮询间隔。

能力矩阵由服务端定义，前端只用于展示；服务端必须再次验证。

### 7.3 适配器安全与可靠性

- 每个适配器拥有独立 httpx AsyncClient 配置，但复用连接池；应用关闭时释放。
- 创建请求只对明确可重试错误重试。无法确定上游是否已接收时标记 `submission_unknown`，禁止盲目重复 POST。
- 查询使用指数退避和抖动；尊重 429/Retry-After。
- 下载使用流式读取、最大字节限制、Content-Type 校验和超时。
- 出站日志只记录提供商、状态码、耗时、任务 ID 和脱敏错误。
- URL 校验必须在 DNS 解析前后及每次重定向后执行。
- 适配器 Contract Test 使用录制后脱敏的 fixture 或本地 mock server；真实收费 API 测试不进入默认测试套件。

### 7.4 声明式映射规范

声明式适配器仅允许以下白名单能力：

- 固定的 HTTP 方法和相对路径模板。
- Bearer、固定 Header Key、Basic Auth 等受支持鉴权类型。
- 从统一请求字段到 JSON、query、form-data 的显式映射。
- 使用受限 JSONPath/JSON Pointer 提取任务 ID、状态、错误和结果 URL。
- 枚举式状态映射、固定超时、轮询间隔和有限重试策略。
- 固定 Header 和常量字段，但禁止秘密直接写入映射。

明确禁止：

- 任意 Python、JavaScript、Shell、Jinja 或可执行表达式。
- 任意文件系统访问、环境变量读取、动态 import 和子进程。
- 用户自定义 DNS、代理、TLS 绕过、任意重定向策略。
- 映射驱动无限循环、无限响应读取或无上限重试。
- 在 AI 运行时推断字段、自动更换端点或自动重复创建收费任务。

映射启用流程：

```text
草稿
  -> Schema 静态验证
  -> SSRF/URL 安全检查
  -> 免费连接/鉴权测试
  -> mock 或用户明确授权的真实流程测试
  -> 用户查看请求预览并确认
  -> 冻结版本并启用
```

若测试完整流程可能收费，界面必须显示预计影响，并要求用户单独确认；不能把收费创建任务包含在普通“测试连接”按钮中。

### 7.5 AI 辅助导入

- 输入只接受 OpenAPI 文件、用户粘贴的文档片段或已经脱敏的请求/响应样例。
- AI 输出只能是 `ProviderMappingDraft` JSON，不直接写数据库、不直接发网络请求。
- 服务端必须把 AI 输出当作不可信输入，执行同样的 Schema 和安全校验。
- 映射预览必须清楚展示将访问的域名、方法、路径、Header 名、请求字段和响应提取规则。
- 用户确认后保存为草稿；只有通过验证流水线才能启用。
- 文档和样例中疑似出现秘密时阻止保存并提示用户轮换泄露密钥。

### 7.6 首批接入顺序

1. `microflow`：从当前 `VolcanoVideoAPI` 迁移，完整覆盖现有功能。
2. `compatible_microflow`：验证相同协议下自定义安全端点和模型。
3. `declarative_rest`：先支持 Bearer + JSON + 异步轮询这一最常见子集。
4. `volcengine`：拿到官方协议和凭据后实现，不假设与 Microflow 同构。
5. 后续提供商：能安全表达为声明式映射时走配置；超出能力边界时开发专用适配器。

---

## 8. 分阶段施工计划

状态说明：`[ ]` 未开始，`[-]` 进行中，`[x]` 已完成，`[!]` 阻塞。

### P0：冻结基线与测试护栏（预计 2～3 天）

目标：在结构性改造前固定当前行为，确保后续能判断是否回归。

任务：

- [x] P0-01 记录 Python、uv、FFmpeg 和当前测试结果。
- [x] P0-02 为现有所有 API 路由生成端点清单和最小烟雾测试。
- [x] P0-03 补齐现有任务幂等、状态转换、取消、转存的单元测试。
- [x] P0-04 补齐对话、消息、媒体 CRUD 的仓储测试，明确当前预期行为。
- [x] P0-05 增加 Ruff，并只启用不会造成大规模噪声的规则；增加基础类型检查范围。
- [x] P0-06 建立测试环境变量文件和禁止真实网络调用的默认 fixture。
- [x] P0-07 更新 README 的测试命令和开发依赖说明。

退出门槛：

- 当前功能测试全部通过。
- 默认测试运行不会访问真实 Microflow、OSS、ImgBB 或 TempFile。
- 已记录基线覆盖率；本阶段不要求追求固定百分比。

回滚：仅新增测试和开发配置，可直接撤销，不改运行时数据。

### P1：配置、应用工厂和数据库基础（预计 4～6 天）

目标：建立生产配置边界和可测试的 PostgreSQL 数据访问框架。

任务：

- [x] P1-01 将配置改为 Pydantic Settings，按 `development/test/production` 校验。
- [x] P1-02 生产环境缺少 `DATABASE_URL`、`JWT_SECRET_KEY`、加密密钥时启动失败。
- [x] P1-03 创建 FastAPI app factory，测试可以注入数据库和外部客户端。
- [x] P1-04 添加 SQLAlchemy async engine、session dependency 和事务边界。
- [x] P1-05 初始化 Alembic，建立当前业务表的 PostgreSQL baseline migration。
- [x] P1-06 创建模型和 Repository；先保持旧路由可通过兼容层访问。
- [x] P1-07 添加 PostgreSQL 集成测试 fixture，测试结束自动回滚或清库。
- [x] P1-08 添加 Redis 客户端与健康检查，但本阶段不承载核心状态。
- [x] P1-09 `/health/live` 仅检查进程；`/health/ready` 检查 DB、Redis 和必要目录。

退出门槛：

- 全新 PostgreSQL 可从零执行 `alembic upgrade head`。
- `alembic downgrade` 至少可回退最近一个非破坏性迁移。
- Repository 集成测试通过，路由测试可注入事务化测试数据库。
- 生产配置不再回退到弱默认秘密。

回滚：Web 仍可在开发分支使用旧 SQLite 兼容层；未完成迁移前不删除原数据库代码。

### P2：用户、认证、会话与 CSRF（预计 5～7 天）

目标：完成可审计、可撤销、Cookie 化的认证闭环。

任务：

- [x] P2-01 创建 users、sessions、audit events 模型和迁移。
- [x] P2-02 实现用户名/邮箱规范化、密码策略和 Argon2id 哈希。
- [x] P2-03 实现注册、登录、refresh 轮换、登出、全部登出和 `/me`。
- [x] P2-04 Cookie 设置封装并覆盖开发/生产差异测试。
- [x] P2-05 实现 refresh token 重放检测与会话族撤销。
- [x] P2-06 为修改状态的请求实现 Origin 校验；确认单域部署策略。
- [x] P2-07 登录/注册采用 Redis 分布式限流，并记录不含秘密的安全事件。
- [x] P2-08 添加登录/注册页面以及前端统一 `apiFetch`：携带 Cookie、单次静默刷新、重试原请求。
- [x] P2-09 多个并发 401 只允许触发一个 refresh 请求，避免刷新风暴。
- [x] P2-10 管理员创建脚本从交互输入或安全环境变量读取密码，不在命令行参数中暴露。

退出门槛：

- 注册、登录、刷新、退出、禁用账号、过期和重放测试全部通过。
- 浏览器 JavaScript 无法读取认证 Cookie。
- 未登录用户不能调用业务 API；登录页和健康检查除外。
- 认证错误不泄露“邮箱是否存在”等不必要信息。

回滚：迁移可保留用户表但关闭认证路由；不得通过生产环境开关绕过业务鉴权。

### P3：多租户数据隔离（预计 6～8 天）

目标：彻底消除 `local_user`，确保任何业务资源只能由所属用户访问。

任务：

- [x] P3-01 所有业务表 user_id 改为用户外键，Repository 方法强制 user_id 参数。
- [x] P3-02 删除 `_LOCAL_USER` 常量和所有默认 user_id。
- [x] P3-03 任务、对话、消息、媒体的查改删 SQL 同时过滤资源 ID 和 user ID。
- [x] P3-04 禁止路由接受客户端 user_id；只使用 `Depends(get_current_user)`。
- [x] P3-05 创建消息前校验 conversation 属于当前用户；引用 task/media 时同样校验。
- [x] P3-06 文件路径改为 `users/{user_id}/...`，文件名使用服务端 UUID。
- [x] P3-07 增加跨用户矩阵测试：列表、读取、修改、删除、下载、引用和取消。
- [x] P3-08 对越权资源统一返回 404。
- [x] P3-09 管理员跨用户读取使用独立接口、依赖和审计事件，不复用普通仓储捷径。（当前不暴露管理员跨用户业务读取接口；后续若增加只能使用独立 admin router/依赖/审计。）

退出门槛：

- `rg "local_user|_LOCAL_USER" app tests` 只允许出现在明确的旧数据迁移 fixture 中。
- 用户 A 无法通过猜测用户 B 的任何 ID 获取、修改、引用或删除数据。
- 所有业务表 `user_id IS NULL` 数量为 0，且无孤儿外键。

回滚：保留迁移前数据库备份；从 UUID 用户归属回退前必须停写。

### P4：多 API 凭据、映射管理与密钥加密（预计 7～10 天）

目标：用户可安全保存、测试、选择多套 API 配置。

任务：

- [x] P4-01 创建 credentials、models 表和索引迁移。
- [x] P4-02 实现版本化加密服务；密钥只在调用适配器的最短作用域内解密。
- [x] P4-03 实现提供商注册表和 `/api/providers` 能力响应。
- [x] P4-04 实现凭据 CRUD、软删除、默认凭据和密钥覆盖语义。
- [x] P4-05 API 响应只返回密钥掩码，不返回密文、长度或可推断秘密的信息。
- [x] P4-06 实现 HTTPS URL 校验、私网/本机/元数据地址阻断和重定向复检。
- [x] P4-07 凭据测试设置严格超时，不创建收费任务，并对结果脱敏。
- [x] P4-08 设置页支持多凭据列表、动态字段、模型管理、测试和默认选择。
- [x] P4-09 实现加密密钥轮换命令，支持 dry-run、批处理和失败恢复。
- [x] P4-10 创建 provider_mappings 表、版本约束和用户归属索引。
- [x] P4-11 定义声明式映射的严格 Pydantic/JSON Schema，拒绝未知字段和可执行表达式。
- [x] P4-12 设置页增加“兼容协议”和“自定义 REST”入口，并明确能力边界。

退出门槛：

- 同一用户可保存两套不同 API 配置，名称和默认项约束有效。
- 用户 A 不能查看、测试、修改或删除用户 B 的凭据。
- 数据库、日志、异常响应和前端状态中均无明文 API Key。
- SSRF 测试覆盖 IPv4/IPv6 loopback、私网、DNS 解析、重定向和云元数据地址。
- 非法映射不能引用环境变量、执行代码、绕过 TLS 或设置无限重试。

回滚：禁用凭据管理 UI 和新建操作；已加密秘密不可降级为明文存储。

### P5：提供商适配器、声明式引擎与统一任务协议（预计 10～15 天）

目标：把现有 Microflow 客户端改为第一个标准适配器，并为后续 API 提供稳定扩展点。

任务：

- [x] P5-01 定义统一请求、任务状态、错误、能力和健康检查 Schema。
- [x] P5-02 将 `VolcanoVideoAPI` 的 Microflow 逻辑迁入 `MicroflowProvider`。
- [x] P5-03 移除全局 `volcano_api`；通过注册表按凭据构造适配器。
- [x] P5-04 创建任务请求增加 credential/model，服务端校验归属和能力。
- [x] P5-05 tasks 表保存 provider、credential、model、upstream task ID 和脱敏快照。
- [x] P5-06 幂等键和请求指纹加入 user 与 credential 作用域。
- [x] P5-07 映射 Microflow 状态到站内统一状态机。
- [x] P5-08 原始请求/响应改为白名单脱敏保存；清除 Authorization、签名 URL 和秘密。
- [x] P5-09 前端生成器从服务端能力矩阵渲染 API/模型选项和参数可用性。
- [x] P5-10 为 Microflow 添加 mock contract tests，覆盖创建、未知提交、查询、取消、完成和错误。
- [x] P5-11 实现兼容协议适配器，允许安全自定义端点和模型，但固定协议结构。
- [x] P5-12 实现声明式 REST 引擎第一版：Bearer/Header Key + JSON/form-data + 异步轮询 + JSONPath 提取。
- [x] P5-13 实现映射验证沙盒、网络/响应/时间/重试限制和请求预览。
- [x] P5-14 实现 OpenAPI/脱敏样例导入；AI 只生成映射草稿，服务端按不可信输入处理。
- [x] P5-15 实现映射版本冻结，任务记录并使用创建时的 mapping_id + version。
- [x] P5-16 为声明式引擎添加恶意映射、异常响应、错误状态和收费流程确认测试。
- [ ] P5-17 取得正式文档和测试环境后，再作为独立任务实现 VolcengineProvider。（外部阻塞：尚无正式文档、测试凭据和非收费测试环境。）

统一状态机：

```text
submitting -> submission_unknown | queued | running | failed
submission_unknown -> queued | running | failed | manual_review
queued -> running | canceled | failed
running -> finalizing | canceled | failed
finalizing -> succeeded | failed
```

退出门槛：

- 使用 Microflow 的现有生成流程功能不回退。
- 同一用户可为不同任务选择不同凭据。
- 更改默认凭据后，已有任务仍查询原提供商。
- 未实现的能力组合在发送上游请求前被明确拒绝。
- 新增一个 mock provider 不需要修改 tasks 路由核心分支。
- 普通 REST/JSON 异步 API 可通过声明式映射接入，复杂协议会明确提示需要专用适配器。
- AI 生成的映射未经用户确认和验证流水线时绝对不能发起生产任务。

回滚：保留短期兼容适配器包装，但禁止恢复全局可变单例。

### P6：独立 Worker、并发和恢复（预计 5～7 天）

目标：保证多 Web/Worker 进程下不重复处理任务，并可在重启后恢复。

任务：

- [x] P6-01 从 FastAPI lifespan 移除 `background_poller()`。
- [x] P6-02 新建独立 Worker 入口和 Docker service。
- [x] P6-03 使用 `FOR UPDATE SKIP LOCKED` 或原子 UPDATE 实现带过期时间的任务租约。
- [x] P6-04 查询、下载、缩略图、入库分别保持幂等；沿用并强化 finalization lock。
- [x] P6-05 对 429、5xx、网络超时使用有上限的退避和抖动。
- [x] P6-06 记录 next_poll_at、attempt_count、last_provider_error，避免固定频率打爆上游。
- [x] P6-07 实现优雅停机：停止领取新任务，允许当前步骤在期限内结束。
- [x] P6-08 增加两个 Worker 并发领取、崩溃续租、重复消息和重启恢复测试。
- [x] P6-09 用户凭据被禁用时允许已运行任务查询；凭据被安全删除前阻止运行中引用。

退出门槛：

- 两个 Worker 并发运行时，同一任务只转存一次、只新增一个媒体记录。
- Web 横向扩容不会额外启动轮询器。
- Worker 在任意主要步骤崩溃后可恢复，且不会重复收费创建任务。

回滚：Worker 可缩容到单实例；不能把轮询器重新放回每个 Web 进程。

### P7：上传、媒体和存储安全（预计 4～6 天）

目标：建立流式、安全、按用户隔离的媒体链路。

任务：

- [x] P7-01 上传改为流式读取，在写满限制前终止，不把大文件整体留在内存。
- [x] P7-02 使用真实 MIME 检测、允许列表和媒体解码验证；扩展名仅用于展示。
- [x] P7-03 限制图片 20 MB、音频 50 MB、视频 200 MB，并允许管理员下调。
- [x] P7-04 图像像素数、视频时长/分辨率和压缩炸弹防护。
- [x] P7-05 所有下载经授权检查或短期签名 URL；禁止任意路径读取。
- [x] P7-06 删除采用 tombstone + cleanup job，失败重试并可审计。
- [x] P7-07 临时第三方托管在 UI 明示隐私影响，并可由生产配置禁用。
- [x] P7-08 增加路径遍历、伪造 MIME、超限、跨用户下载和对象删除失败测试。

退出门槛：

- 文件路径不能被客户端控制。
- 用户 A 无法下载或删除用户 B 的物理对象。
- 超限和非法媒体不会产生永久残留文件。

回滚：保留原 Storage adapter 的只读兼容路径，用于读取迁移前对象；新上传不得写入旧扁平路径。

### P8：前端整合与端到端体验（预计 5～7 天）

目标：完成从注册到多 API 生成、历史和设置的完整用户流程。

任务：

- [x] P8-01 登录/注册页包含前端提示但以服务端校验为准。
- [x] P8-02 全局导航显示用户、设置、登出和管理员入口。
- [x] P8-03 未配置凭据显示引导横幅，不进入无限跳转。
- [x] P8-04 设置页完成凭据与模型 CRUD、测试、默认项和危险操作确认。
- [x] P8-05 生成器明确选择 API 和模型，参数随能力矩阵变化。
- [x] P8-06 移除所有前端 `user_id` query 参数和硬编码用户对象。
- [x] P8-07 统一处理 401、403、404、409、422、428、429 和上游错误。
- [x] P8-08 添加 Playwright E2E：注册、登录、配置 mock API、创建任务、轮询成功、媒体查看、退出。
- [x] P8-09 添加跨用户 E2E 和移动端关键页面检查。
- [x] P8-10 可访问性：表单 label、键盘操作、焦点、错误提示和对比度。

退出门槛：

- 新用户不看文档也能完成首次配置和 mock 生成流程。
- 页面刷新和 access token 过期不会丢失未提交表单，也不会反复刷新令牌。
- 前端不再发送 user_id 决定资源归属。

回滚：可暂时隐藏某个新提供商，但认证和多租户上下文不能回退。

### P9：管理、安全加固与可观测性（预计 5～7 天）

目标：达到公网试运行的最低安全和运维标准。

任务：

- [x] P9-01 管理员列表、搜索、禁用、恢复、软删除和统计接口。
- [x] P9-02 管理员不能删除自己；最后一个管理员不能被禁用。
- [x] P9-03 管理员操作二次确认并写入审计日志。
- [x] P9-04 Redis 分布式限流覆盖注册、登录、创建任务、上传、测试凭据。
- [x] P9-05 增加安全响应头：HSTS、CSP、X-Content-Type-Options、Referrer-Policy 等。
- [x] P9-06 限制请求体、超时、并发连接和上传速率。
- [x] P9-07 结构化日志加入 request_id、user_id 哈希/ID、task_id、provider、latency；统一脱敏。
- [x] P9-08 暴露 Prometheus 指标或等价监控：请求、错误、队列、任务时延、Worker 租约、DB 池、存储。
- [x] P9-09 接入异常告警；发送前过滤 Cookie、Authorization、API Key、提示词和媒体 URL。
- [x] P9-10 依赖漏洞、秘密扫描、静态安全检查和基础 DAST。
- [x] P9-11 补充服务条款、隐私政策、内容规则、用户数据删除说明。

退出门槛：

- 安全测试清单通过，无高危未处理项。
- 日志和错误平台抽样确认不含秘密。
- 可从监控判断 Web、DB、Redis、Worker、上游和存储哪一层故障。

回滚：管理功能可关闭；安全头若影响第三方脚本只能按最小范围调整 CSP，不整体关闭。

### P10：容器化、数据迁移与上线（预计 6～9 天）

目标：可重复部署、可恢复、可灰度回滚。

任务：

- [x] P10-01 Dockerfile 使用非 root 用户、多阶段构建和固定 lockfile。
- [x] P10-02 compose 包含 postgres、redis、web、worker、nginx；健康检查和持久卷齐全。
- [x] P10-03 Nginx 配置 TLS、上传限制、代理超时、安全头和 Web/静态资源策略。
- [x] P10-04 编写 `.env.example` 和生产秘密清单；秘密不烘焙进镜像。
- [x] P10-05 编写 SQLite→PostgreSQL 迁移命令，支持 dry-run、批次、校验和恢复。
- [x] P10-06 完成 staging 全量演练：备份、迁移、验证、回滚、再次迁移。
- [x] P10-07 PostgreSQL 每日备份并加密，保留周期明确；实际执行一次恢复演练。
- [x] P10-08 媒体文件备份/生命周期策略和 orphan 清理 dry-run。
- [x] P10-09 负载测试覆盖登录、列表、上传和任务轮询；确定连接池与 Worker 数量。
- [ ] P10-10 上线前冻结写入，备份 SQLite/媒体/.env，迁移并运行核对脚本。（外部阻塞：需要真实旧生产服务、生产数据面和切流窗口；离线冻结/备份/迁移/核对工具及 staging 演练已完成。）
- [ ] P10-11 先灰度管理员和少量测试用户，观察至少一个完整任务周期后开放注册。（外部阻塞：需要命名灰度用户、正式观察窗口，以及对任何真实上游调用的明确授权；fake provider 全周期已通过。）
- [ ] P10-12 配置证书续期、磁盘/备份/错误告警和应急联系人。（外部阻塞：需要生产域名、CA 证书、告警目标和具名联系人；离线 TLS、阈值、timer、runbook 已完成。）

退出门槛：

- 新服务器只凭仓库、秘密和备份即可恢复服务。
- staging 回滚演练成功且记录实际耗时。
- 生产 smoke test、跨用户隔离、两套 API 配置和 Worker 恢复均通过。
- 上线检查清单由实施者逐项签字/记录，不以“看起来正常”代替验证。

回滚：

1. 停止 Web 写入和 Worker。
2. 保留失败环境和日志用于分析。
3. 将流量切回旧版本。
4. 若新库已产生不可兼容写入，从上线前备份恢复旧数据面；不得直接让旧代码写新 Schema。
5. 对上线窗口内新创建的任务做人工对账，避免重复提交上游。

---

## 9. 测试总矩阵

| 层级 | 重点 | 默认是否访问外网 |
|---|---|---|
| 单元测试 | Schema、密码、Token、加密、状态映射、能力校验、URL 安全 | 否 |
| Repository 集成 | PostgreSQL 约束、事务、租约、归属过滤、迁移 | 否 |
| API 集成 | Cookie、CSRF、限流、状态码、错误契约、多租户 | 否 |
| Provider Contract | 每个适配器的请求、响应、重试和错误映射 | 使用 mock server |
| Storage Contract | local/OSS/temp 接口一致性、失败恢复 | 默认 mock |
| Worker 集成 | 多 Worker 领取、崩溃恢复、幂等转存 | 否 |
| E2E | 注册→配置→生成→媒体→退出 | 使用 fake provider |
| 真实上游 smoke | 生产前最小测试，不进入 CI | 是，人工授权 |
| 安全测试 | IDOR、SSRF、CSRF、上传、秘密泄露、会话重放 | 否 |
| 性能测试 | API P95、DB 池、Worker backlog、上传内存 | staging |

### 必须长期保留的回归场景

1. 用户 A 永远无法访问用户 B 的任务、对话、消息、媒体和凭据。
2. 两次相同提交不会创建两个收费上游任务。
3. 创建请求超时且结果未知时，不会自动重复收费。
4. 两个 Worker 不会重复转存或重复写媒体记录。
5. 用户切换默认 API 后，旧任务仍由原适配器查询。
6. API Key 不出现在响应、日志、审计、异常和数据库明文字段中。
7. 自定义端点无法访问本机、私网、容器网络和云元数据服务。
8. refresh token 轮换和重放撤销有效。
9. 上传超限或解析失败后没有残留临时文件。
10. 数据迁移重复执行不会重复生成记录。

---

## 10. CI 质量门槛

每个 PR/阶段至少执行：

```powershell
$env:PYTHONPATH='.'
uv run ruff check .
uv run --with pytest pytest -q
```

数据库、Redis 和 E2E 测试在 CI 服务容器中运行。后续加入类型检查时，以逐目录扩大覆盖为原则，不允许用大量无期限 ignore 伪造通过。

合并门槛：

- 新增业务逻辑有测试。
- 数据库变化有 Alembic migration，且 upgrade 测试通过。
- API 变化有 Response Model、错误码和前端兼容修改。
- 任何安全边界变化至少有一个负向测试。
- 不降低现有测试覆盖的关键路径。
- 不包含秘密、生成媒体、数据库转储或无关格式化。

---

## 11. 发布与兼容策略

### 功能开关

允许使用以下有限开关：

- `REGISTRATION_ENABLED`：关闭新注册，不影响已有用户登录。
- `ENABLED_PROVIDERS`：控制已实现适配器是否对用户可见。
- `TEMP_STORAGE_ENABLED`：控制是否允许第三方临时托管。

禁止提供生产环境 `AUTH_DISABLED=true` 或 `TENANT_CHECK_DISABLED=true` 之类的绕过开关。

### 兼容窗口

- 旧 SQLite 和旧对象路径只读兼容至少保留一个稳定发布周期。
- 旧全局 `/api/settings/seedance` 在多用户版本中删除或只在迁移工具内使用，不能对普通用户开放。
- API 字段重命名采用服务端短期兼容读取、响应只输出新字段的方式；兼容期必须有删除日期。
- README、README_CN 和 `.env.example` 与第一个生产候选版本同步更新。

---

## 12. 工期、依赖和建议提交粒度

| 阶段 | 预计 | 主要前置 |
|---|---:|---|
| P0 基线 | 2～3 天 | 无 |
| P1 数据基础 | 4～6 天 | P0 |
| P2 认证 | 5～7 天 | P1 |
| P3 多租户 | 6～8 天 | P2 |
| P4 凭据与映射管理 | 7～10 天 | P2、P3 |
| P5 适配器与声明式引擎 | 10～15 天 | P4 |
| P6 Worker | 5～7 天 | P1、P5 |
| P7 存储安全 | 4～6 天 | P3 |
| P8 前端/E2E | 5～7 天 | P2～P7 |
| P9 安全运维 | 5～7 天 | P2～P8 |
| P10 上线 | 6～9 天 | 全部 |

单人串行、包含测试和上线演练，现实预估约 11～16 周。若只计算核心开发、不含等待外部 API 文档、测试账号、域名证书、合规文本和观察期，约 9～13 周。声明式引擎覆盖的是常规 REST/JSON 子集；任何超出该能力边界的新协议提供商仍需单独增加 3～7 天或更多。

建议每个提交只包含一个可回滚主题，例如：

1. `test: freeze task submission behavior`
2. `feat(db): add async sqlalchemy session`
3. `feat(auth): add refresh token rotation`
4. `fix(tenant): scope task lookup by user`
5. `feat(provider): migrate microflow adapter`

不要把数据库迁移、认证、前端重写和部署文件塞进一个无法审查的大提交。

---

## 13. 执行状态看板

| 阶段 | 状态 | 开始日期 | 完成日期 | 负责人/任务 | 备注 |
|---|---|---|---|---|---|
| P0 基线与护栏 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P0 | 26 tests + 17 smoke subtests；覆盖率 54%；lint/type check 通过 |
| P1 配置与数据库 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P1 | PG16 upgrade/downgrade/re-upgrade、Redis 与真实 readiness 通过 |
| P2 认证与会话 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P2 | Argon2id、Cookie、轮换/重放、Origin、Redis 限流与 single-flight 通过 |
| P3 多租户隔离 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P3 | 四类业务资源、任务轮询器、对象路径及跨用户 404 矩阵通过 |
| P4 多 API 凭据与映射 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P4 | 加密 CRUD、模型、SSRF、映射版本、轮换与设置页矩阵通过 |
| P5 Provider 与声明式引擎 | 完成（P5-17 外部阻塞） | 2026-08-03 | 2026-08-03 | Codex / P5 | Microflow/兼容/声明式 contract 与统一 PG 任务链通过；Volcengine 待正式资料 |
| P6 独立 Worker | 完成 | 2026-08-03 | 2026-08-03 | Codex / P6 | 独立服务、SKIP LOCKED 租约、幂等最终化、崩溃恢复与禁用凭据续跑通过 |
| P7 媒体安全 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P7 | 流式/解码/限额、私有下载、存储后端固化、tombstone 清理与攻击矩阵通过 |
| P8 前端与 E2E | 完成 | 2026-08-03 | 2026-08-03 | Codex / P8 | 首次配置 fake provider 全流程、令牌刷新/草稿、跨用户与 390px 浏览器矩阵通过 |
| P9 安全与运维 | 完成 | 2026-08-03 | 2026-08-03 | Codex / P9 | 管理审计、Redis 限流、安全头、JSON 日志、Web 多进程/Worker 私网指标、告警规则、零高危扫描与 DAST 通过 |
| P10 迁移与上线 | 离线完成（3 项生产外部阻塞） | 2026-08-03 | | Codex / P10 | P10-01～09、全部可离线项与完整 Compose/staging 门槛通过；P10-10～12 等待生产切流、灰度、域名/CA/告警联系人 |

状态只在退出门槛全部通过后改为“完成”。部分代码已写但未验证时仍为“进行中”。

---

## 14. ADR 记录

格式：

```text
ADR-000：标题
日期：YYYY-MM-DD
状态：提议 / 接受 / 废弃
背景：为什么需要决定
决定：选择什么
后果：收益、代价和迁移影响
```

初始决策：

- ADR-001：SQLAlchemy AsyncSession + asyncpg + Alembic。
- ADR-002：短期 JWT access token + 数据库哈希的轮换 refresh token。
- ADR-003：代码内白名单 Provider Registry，不执行用户代码。
- ADR-004：独立 Worker + PostgreSQL 租约，不在 Web lifespan 长期轮询。
- ADR-005：默认保留旧 SQLite 数据并迁移给 legacy owner。
- ADR-006：三级适配体系；AI 只生成声明式映射草稿，验证和确认后启用。

---

## 15. 开发记录

每次完成可交付工作后追加，不覆盖历史：

```text
### YYYY-MM-DD — P?-?? 简短标题

- 修改：
- 迁移：
- 验证命令：
- 验证结果：
- 已知问题：
- 下一步：
```

### 2026-07-17 — 制定执行计划

- 修改：基于当前仓库结构制定完整开发顺序、架构约束、测试矩阵和上线门槛。
- 迁移：无。
- 验证命令：文档结构和关键决策检查。
- 验证结果：计划已建立，尚未开始 P0。
- 已知问题：Volcengine 等新增提供商仍需正式 API 文档和测试凭据。
- 下一步：执行 P0-01，记录当前基线测试结果。

### 2026-08-03 — 确定三级 API 适配体系

- 修改：加入内置代码适配器、兼容协议适配器和声明式自定义 REST 适配器；补充 AI 辅助导入、映射版本、沙盒验证、安全边界和验收任务。
- 迁移：计划新增 `provider_mappings` 表，实际迁移尚未开始。
- 验证结果：两份计划的产品定义、施工任务和工期已同步。
- 已知问题：声明式引擎不能覆盖 OAuth、复杂签名、WebSocket/SSE、分片上传及多阶段协议，这些场景仍需专用适配器。
- 下一步：仍从 P0-01 开始，P4/P5 按更新后的三级体系实施。

### 2026-08-03 — P0-01 冻结工具链与测试基线

- 修改：记录当前开发工具链和未改代码前的测试基线；未修改运行时代码和数据。
- 迁移：无。
- 验证命令：`python --version`；`uv --version`；`ffmpeg -version`；`$env:PYTHONPATH='.'; uv run --with pytest pytest -q`；`uv run --with pytest --with pytest-cov pytest --cov=app --cov=main --cov-report=term-missing -q`。
- 验证结果：Python 3.12.10、uv 0.11.26、FFmpeg 8.1.1；15 项测试全部通过（2.62 秒）；基线覆盖率 25%（1928 statements，1447 missed）。覆盖率运行使用 uv 隔离环境中的 Python 3.12.13，不改变项目锁定依赖。
- 已知问题：现有路由、Worker 与大部分数据库 CRUD 尚无覆盖；`main` 未被基线套件导入。P0 后续任务补齐关键行为护栏。
- 下一步：执行 P0-02，生成端点清单并增加最小烟雾测试。

### 2026-08-03 — P0-02～P0-04 API 与核心行为回归护栏

- 修改：冻结 22 个 API 操作清单；增加全部现有端点的安全烟雾请求；覆盖任务 submission key/指纹幂等、未知提交状态、转存锁回收、取消、Worker 防重入与单次媒体入库；覆盖对话、消息和媒体 CRUD、统计及元数据合并。
- 迁移：无；测试均使用临时 SQLite 数据库。
- 验证命令：`$env:PYTHONPATH='.'; uv run pytest -q tests/test_task_lifecycle.py tests/test_repository_crud.py tests/test_api_smoke.py tests/test_offline_guard.py`。
- 验证结果：11 项测试及 17 个端点子用例全部通过（9.60 秒）。
- 已知问题：此处冻结的是升级前兼容行为；P2/P3/P5 引入认证、多租户和统一 Provider 后必须同步升级断言，不能保留 `local_user` 契约。
- 下一步：执行 P0-05～P0-07，建立静态检查、离线 fixture 和开发说明。

### 2026-08-03 — P0-05～P0-07 开发质量与离线测试环境

- 修改：增加锁定的 pytest/coverage/Ruff/mypy 开发依赖；启用低噪声正确性规则和首批 3 个模块的 mypy；增加 `.env.test`、外部 TCP 默认阻断 fixture 及其负向测试；README 中英文版补充测试命令；将 3 个裸异常捕获收窄为解析相关异常。
- 迁移：无。
- 验证命令：`uv run ruff check .`；`uv run mypy`；`$env:PYTHONPATH='.'; uv run pytest -q`；`uv run pytest --cov=app --cov=main --cov-report=term-missing -q`。
- 验证结果：Ruff 全仓通过；mypy 首批范围通过；26 项测试和 17 个子用例通过（17.42 秒）；覆盖率 54%（1971 statements，912 missed）；外部 TCP 负向测试通过，默认套件未访问真实 Microflow、OSS、ImgBB 或 TempFile。
- 已知问题：mypy 仍按计划逐目录扩大；`main.py` 的 dotenv 前置导入暂时精确忽略 E402，将在 P1 app factory/Pydantic Settings 改造中移除。
- 下一步：进入 P1-01，建立分环境生产配置边界与应用工厂。

### 2026-08-03 — P1-01～P1-09 配置、应用工厂与数据基础

- 修改：配置迁移为 Pydantic Settings 并对 production 的 PostgreSQL URL、JWT、Fernet、HTTPS Origin 和独立 Worker 边界 fail-fast；新增可注入的 FastAPI app factory、SQLAlchemy AsyncSession 事务依赖、业务 baseline ORM/Repository、Redis manager、`/health/live` 与 `/health/ready`；旧 SQLite 路由继续经兼容入口运行；mypy 扩大到 16 个新/基础模块。
- 迁移：新增 Alembic `0001_business_baseline`，在 PostgreSQL 16 创建 conversations、tasks、chat_messages、media_library 及外键、检查约束、唯一约束和查询索引；生产启动不自动改表。
- 验证命令：`uv run alembic upgrade head`；`uv run alembic check`；`uv run alembic downgrade base`；再次 `uv run alembic upgrade head`；`uv run pytest -q`（注入 `TEST_DATABASE_URL`、`TEST_REDIS_URL`）；`uv run ruff check .`；`uv run mypy`。
- 验证结果：PG 首次 upgrade 成功；downgrade 后 4 张业务表计数为 0，再次 upgrade 后为 4；Alembic 无模型漂移；真实 PostgreSQL Repository、Redis、readiness 集成通过；全套 34 项测试和 17 个子用例通过（18.40 秒），覆盖率 58%；Ruff 和 16 模块 mypy 通过。
- 已知问题：baseline 的 `user_id` 暂为旧兼容字符串，按 P2/P3 迁移到 users UUID 外键；Web 内嵌轮询器仍只在 development 兼容启用，P6 将彻底移除。
- 下一步：进入 P2-01，增加用户、会话和安全审计模型与迁移。

### 2026-08-03 — P2-01～P2-10 认证、会话、Origin 与前端登录

- 修改：新增用户、轮换会话和安全审计模型；实现 NFKC/casefold 标识规范化、密码策略与 Argon2id、15 分钟 JWT access cookie、7 天不透明 refresh cookie（数据库仅 HMAC-SHA256）、注册/用户名或邮箱登录/刷新/单登出/全登出/`me`；旧 refresh 重放会撤销整个 session family；业务 API 统一加认证依赖；增加同源 Origin 中间件、Redis 登录/注册限流、登录注册页面、全局 `apiFetch` 与并发刷新 single-flight；管理员脚本不接受密码命令行参数。
- 迁移：新增 `0002_authentication`，创建 users、user_sessions、security_audit_events 及唯一键、外键、会话族/过期/审计索引。
- 验证命令：`uv run alembic upgrade head`；`uv run alembic check`；`uv run alembic downgrade -1` 后再次 upgrade；`uv run python -m scripts.create_admin --help`；`uv run ruff check .`；`uv run mypy`；注入真实 PG/Redis 后 `uv run pytest -q` 与 coverage 套件。
- 验证结果：认证迁移 upgrade/downgrade/upgrade 成功且无漂移；管理员 CLI 仅暴露 username/email 参数；43 项测试和 28 个子用例全部通过（33.98 秒），覆盖率 58%；开发/生产 Cookie 属性、过期、禁用、无枚举错误、重放撤销、限流、Origin 和两个并发 401 仅一次 refresh 均通过；Ruff 与 27 模块 mypy 通过。
- 已知问题：业务路由当前只完成入口认证，内部仍有 `local_user` 与仅按资源 ID 查询；P3 将迁移用户 UUID 外键并完成所有权过滤。
- 下一步：执行 P3-01，迁移业务表用户归属并替换 legacy Repository/路由。

### 2026-08-03 — P3-01、P3-05 UUID 归属与对话/消息隔离

- 修改：四张业务 ORM 表的 `user_id` 改为 `users.id` UUID 外键；BusinessRepository owner 参数改为 UUID；对话/消息 API 从 legacy SQLite 路由切换到 AsyncSession，并对列表、单资源、修改、删除、task 引用和 media 附件引用同时过滤资源 ID 与当前用户；前端对话 API 不再发送 user_id query。
- 迁移：新增 `0003_tenant_ownership`，空 PostgreSQL baseline 上转换 conversations/tasks/chat_messages/media_library owner 类型和外键，并把任务提交唯一约束改为 `(user_id, submission_key)`；若检测到已写入的预发布业务行则明确中止，要求 P10 迁移命令显式指定 legacy owner。
- 验证命令：`uv run alembic upgrade head`；`uv run alembic check`；注入真实 PG/Redis 后 `uv run pytest -q tests/test_auth.py tests/integration/test_postgres_repository.py`；`uv run ruff check .`；`uv run mypy`。
- 验证结果：迁移成功且 Alembic 无漂移；双用户对话列表、消息读取、改名、创建消息和删除越权均返回 404；13 项相关测试通过（21.64 秒）；Ruff 与 28 模块 mypy 通过。
- 已知问题：P3 尚未达到退出门槛；tasks、media、Worker 和旧 SQLite 兼容仓储仍含 `local_user`，且物理对象路径尚未统一。
- 下一步：执行 P3-02～P3-04 的任务/媒体路由与仓储显式 owner 改造，再完成存储路径和完整跨用户矩阵。

### 2026-08-03 — P3-02～P3-09 多租户完整隔离

- 修改：删除运行时代码和测试中的固定本地用户；SQLite 兼容仓储的任务、对话、消息、媒体接口全部要求显式 owner 且查改删同时过滤资源 ID/user ID；任务路由仅从认证依赖取 owner，Worker 仅从任务记录取 owner；媒体上传/生成/缩略图对象键统一为 `users/{user_id}/{category}/{server_uuid}`；客户端 owner 字段从 schema/请求中删除并设置 `extra=forbid`；移除未挂载的旧对话/媒体路由和公开 outputs 静态挂载。普通接口没有任何管理员跨用户捷径。
- 迁移：复验 `0003_tenant_ownership`；PostgreSQL 四张业务表 NULL owner 与 orphan owner 均为 0。
- 验证命令：`rg "local_user|_LOCAL_USER" app tests`；`uv run alembic upgrade head`；`uv run alembic check`；注入真实 PG/Redis 后 `uv run python -m pytest -q`；`uv run ruff check app tests`；`uv run mypy`；数据库 owner 完整性 SQL。
- 验证结果：固定 owner 扫描零命中；列表、读取、状态更新、修改、删除、内容下载、task/media 引用及取消的双用户负向矩阵统一 404；客户端伪造 `user_id` 返回 422；46 项测试和 28 个子用例通过（56.89 秒），新增隔离定向集 24 项通过（45.35 秒）；Ruff 与 29 模块 mypy 通过；Alembic 无模型漂移。
- 已知问题：生产任务执行仍使用 legacy 任务实现，P5 会将其接入统一 PostgreSQL Provider/TaskService；P3 已保证该兼容链路所有读写显式按 owner 隔离。未提供管理员跨用户业务读取接口，未来此类能力必须经独立 admin router、`require_admin` 和审计事件实现。
- 下一步：进入 P4-01，实施每用户多凭据加密存储、凭据检测与模型映射。

### 2026-08-03 — P4-01～P4-12 多凭据、加密、SSRF 与映射管理

- 修改：新增每用户多凭据和模型 CRUD、软删除/密钥覆盖/单默认项、固定掩码响应、用户配置状态、提供商白名单与能力目录；移除会把全局密钥写入 `.env` 的旧浏览器接口；实现版本化 Fernet keyring、只读 HEAD 连接测试、HTTPS 443/公网 DNS/重定向逐跳复检；设置页支持提供商动态入口、模型、默认项、测试、兼容协议和自定义 REST 能力边界，密钥输入不绑定前端状态且提交后清空。
- 迁移：新增 `0004_credentials_and_mappings`，创建 `user_api_credentials`、`user_api_models`、`provider_mappings`；活跃名称和每用户默认凭据使用部分唯一索引，映射按用户/公共模板分别保证 `(protocol_key, version)` 唯一。
- 安全：`extra_config` 禁止 token/secret/password/cookie/authorization 等敏感字段；声明式映射使用 `extra=forbid` 严格 Schema，拒绝环境变量、执行表达式、TLS 关闭、未知占位符、凭据正文和超过 3 次重试；连接测试异常不回显异常文本。新增 `scripts.rotate_encryption_key`，新密钥仅从环境变量读取，支持 dry-run、1～1000 批量和可恢复重复执行。
- 验证命令：PG 上 `alembic downgrade 0003_tenant_ownership`、`upgrade head`、`alembic check`；注入真实 PG/Redis 后 `uv run python -m pytest -q`；P4 定向测试；`uv run ruff check app tests scripts migrations`；`uv run mypy`；`uv run python -m scripts.rotate_encryption_key --help`；明文/旧接口静态扫描。
- 验证结果：迁移回滚/重升成功且无漂移；两凭据/名称/默认约束、密钥覆盖与软删除、模型管理、跨用户查看/测试/修改/删除 404、加密轮换 dry-run/执行/幂等均通过；SSRF 覆盖 IPv4/IPv6 loopback、私网、DNS、云元数据和私网重定向；完整套件 60 项和 49 个子用例通过（79.91 秒），P4 定向 12 项和 11 个子用例通过；Ruff 与 34 模块 mypy 通过。
- 已知问题：真实 Microflow/正式 Volcengine 凭据未提供，因此只执行 fake probe 和完全离线安全测试，未创建任何收费任务。P5 将把现有 Microflow 调用迁入统一适配器，并实现声明式执行沙箱的 contract tests。
- 下一步：进入 P5-01，定义统一 Provider 协议并迁移任务 API。

### 2026-08-03 — P5-01～P5-16 统一 Provider、任务协议与声明式引擎

- 修改：定义统一请求/状态/能力/错误协议和 `VideoProvider`；Microflow 与固定兼容协议通过按凭据构造的适配器运行，删除全局可变 `volcano_api` 和旧 SQLite 任务路由；任务 API 切换到 PostgreSQL，强制 owned credential/model、显式收费确认、能力预检和 user+credential 指纹；前端从 `/api/task-options` 渲染用户凭据/模型能力。移除平台预算/费用拒绝配置，采用 BYOK。
- 迁移：新增 `0005_provider_task_ownership`，tasks 固化 credential/provider/upstream model/upstream task、非敏感快照、mapping id/version 和脱敏 payload，移除旧 `volcano_task_id` 与 raw 请求/响应列并增加用户/凭据/上游索引。
- 声明式引擎：支持 Bearer/Header Key、JSON/urlencoded/multipart、异步轮询、简单 JSONPath、状态映射、取消、超时、1 MiB JSON 响应上限和最多 3 次只读重试；创建请求永不自动重试。新增脱敏预览、OpenAPI/样例保守草稿导入和用户确认的 running/succeeded/failed 样例验证；未经 flow_verified + enabled 的映射不能创建任务。
- 验证命令：PG 上 `alembic downgrade 0004_credentials_and_mappings`、`upgrade head`、`alembic check`；真实 PG/Redis 全套 pytest；Microflow、fake、兼容与声明式 contract 定向测试；Ruff、mypy、全局 provider/raw/cost 入口扫描。
- 验证结果：迁移回滚/重升成功且无漂移；收费确认、幂等、未知提交、状态、取消、跨用户 404 和密钥脱敏通过；声明式创建/查询/取消、无重试创建、无效 JSON、恶意映射、预览/导入/版本冻结/样例验证通过；完整套件 59 项和 50 个子用例通过（59.87 秒），静态检查通过。
- 外部阻塞：P5-17 的正式 VolcengineProvider 未宣称支持；需要正式 API 文档、测试账号和明确的非收费测试方法。现有代码不会猜测协议或进行付费探测。
- 下一步：进入 P6-01，增加独立 Worker、PostgreSQL 租约和崩溃恢复。

### 2026-08-03 — P6-01～P6-09 独立 Worker、租约与恢复

- 修改：彻底移除 Web lifespan 轮询器，新增独立 `worker_main.py` 与 compose worker service；使用 PostgreSQL `FOR UPDATE SKIP LOCKED`、过期租约和 due-time 领取；成功任务先进入带长租约的 finalizing，视频/缩略图采用任务 UUID 确定性路径，生成媒体以部分唯一索引防重复；提供有上限指数退避、最大尝试次数、优雅停机和错误脱敏。禁用凭据仍可完成已运行任务，运行中引用会阻止安全删除。
- 迁移：新增 `0006_worker_leases`，增加 `lease_owner`、`lease_expires_at`、`next_poll_at`、`attempt_count`、`last_provider_error`、due 索引和每任务唯一 generated media 索引。
- 验证命令：PG 上 `alembic downgrade 0005_provider_task_ownership`、`upgrade head`、`alembic check`；`docker compose config --quiet`；真实 PG 双 session Worker 定向测试；`uv run python -m pytest -q`；Ruff、mypy。
- 验证结果：迁移降级/重升成功且无漂移，compose 可解析；双 Worker 仅一个领取、过期租约恢复、重复最终化仅一条媒体/一组确定性对象、禁用凭据续跑、重试封顶与错误脱敏、预停机不领取均通过；全套 60 项、2 项按环境跳过和 50 个子用例通过（65.84 秒），Worker 定向 5 项通过；Ruff/mypy 通过。
- 已知问题：正式上游任务仍受 P5-17 外部资料/凭据阻塞；未调用任何收费接口。缩略图失败不会遮蔽有效视频，后续 cleanup/repair job 可按确定性路径安全补建。
- 下一步：进入 P7-01，重构流式上传、真实媒体验证、私有下载和 tombstone 清理。

### 2026-08-03 — P7-01～P7-08 上传、媒体与存储安全

- 修改：上传按 1 MiB chunk 流式写入随机临时文件，在对应类型上限前终止；以文件魔数识别 JPEG/PNG/WebP/MP4/MP3/WAV，再用 Pillow 或 ffprobe 完整解码，校验像素数、视频时长和分辨率。最终对象键完全由服务端生成并原子落盘/从文件流入 OSS；任务引用的路径必须反查为当前用户未删除的媒体记录。浏览器下载只经 owner-scoped `/api/media/{id}/content`，OSS 给上游使用 15 分钟 HTTPS 签名 URL，不再提供公开 outputs/公共 URL helper。
- 存储与删除：媒体记录固化 `storage_backend`，避免开启 OSS 后误读本地生成结果；删除改为即时隐藏的 tombstone 与审计事件，独立 Worker 用可过期 cleanup lease 删除对象，失败仅记录错误类型并指数退避重试。第三方 ImgBB/TempFile 默认关闭，显式启用时生成器显示隐私提示。
- 迁移：新增 `0007_media_tombstones`（删除时间、cleanup 状态/尝试/下一次执行/错误/租约和 due 索引）与 `0008_media_storage_backend`（每对象 local/oss 后端）。
- 验证命令：PG 上 `alembic downgrade 0006_worker_leases`、`upgrade head`、`alembic check`；媒体安全/认证/Worker 定向测试；真实 PG/Redis `uv run python -m pytest -q`；Ruff、mypy。
- 验证结果：两次迁移降级/重升成功且无漂移；路径遍历、盘符、伪造 MIME/扩展名、截断图片、像素炸弹、超限无残留、视频限制、跨用户下载/删除、删除失败脱敏审计与成功重试均通过；全套 65 项、2 项按环境跳过和 53 个子用例通过（60.59 秒），Ruff/mypy 通过。
- 已知问题：正式 OSS 账号未提供，因此 OSS put/get/delete/sign 使用离线 mock 与代码路径验证，未访问真实存储；本地私有存储链路完成实际文件测试。
- 下一步：进入 P8-01，完成首次使用引导、统一前端错误处理、Playwright E2E 和移动端/可访问性检查。

### 2026-08-03 — P8-01～P8-10 前端整合与端到端体验

- 修改：登录后全局导航显示账号、设置、退出与管理员入口；首次用户获得无跳转的 API 配置引导；设置页完成凭据/模型新增、编辑、启停、默认和危险删除确认；生成器由服务端能力矩阵驱动显式凭据/模型参数。统一常见 HTTP 错误文案，移除前端 owner 参数；修复任务创建响应仍读取旧 `task_id` 导致无法轮询、初始化期间首页竞态覆盖用户导航、access token 过期后的草稿恢复、移动端退出入口、确认弹窗语义和移动端按钮可读名称。登录页补齐全局 border-box，390px 不再横向裁切。
- 迁移：无。
- 验证命令：`node --test tests/js/auth_singleflight.test.mjs`；真实 PostgreSQL/Redis 下 `uv run python -m pytest -q`；`$env:RUN_BROWSER_E2E='1'; uv run python -m pytest tests/e2e/test_product_flow.py -q`；`uv run ruff check .`；`uv run mypy`；应用内浏览器桌面/390×844 目视与 `scrollWidth` 检查；`rg "user_id|local_user" app/static app/template --glob '!lib/**'`。
- 验证结果：静态检查与 37 文件类型检查通过；全套 67 项、1 项按环境跳过和 53 个子用例通过；Playwright fake provider 全流程 1 项通过。注册→首次配置→创建→Worker 转存→媒体→退出、access 失效单次刷新和草稿恢复、第二用户任务/媒体空列表与跨用户媒体 404、移动端无溢出均通过；应用内浏览器把登录页 390px `scrollWidth` 从 425 修复并复验为 390；前端未发现 `user_id`/`local_user` owner 输入。
- 已知问题：E2E 使用本地 fake provider 和 mock 凭据探测，未产生真实上游费用；正式 Provider smoke 仍需外部测试凭据并保持人工授权。Playwright/uvicorn 上游依赖各有一条 websockets 弃用警告，不影响功能。
- 下一步：进入 P9-01，实施管理员、安全加固、结构化日志、指标和离线安全扫描。

### 2026-08-03 — P9-01～P9-11 管理、安全加固与可观测性

- 修改：新增管理员统计、用户搜索、禁用/恢复/软删除和审计查询，危险操作强制前后端二次确认，禁止自禁用/自删除并用行锁保护最后一个活动管理员；禁用/删除同步撤销会话。注册、登录、创建任务、上传和凭据测试均使用 Redis 原子 Lua 限流。新增全局请求体、并发和超时限制，以及 request ID、CSP、HSTS、nosniff、Referrer、frame、Permissions 和 COOP 响应头。
- 可观测性：日志改为 stdout 结构化 JSON，记录 request ID、哈希用户、任务、provider 和时延；只允许白名单结构化字段并统一脱敏。Prometheus 暴露请求/错误/时延、队列、Worker 租约/结果/时延、DB 池、Redis、数据库和存储状态，生产指标端点必须使用 Bearer token。异常告警仅发送最小诊断字段，递归过滤 Cookie、Authorization、API Key、密码、token、提示词和媒体 URL；移除旧 Microflow 日志中的提示词片段。
- 安全与合规：依赖升级到无已知漏洞的锁定版本；新增可重复的 `scripts/security_scan.py`（pip-audit、Bandit 高危、detect-secrets 审阅门禁）和 `scripts/basic_dast.py`。登录及工作区公开链接到服务条款、隐私政策、内容规则和数据删除说明，并在 `docs/` 保存部署方审阅基线。
- 迁移：无；P9 复用 users 的活动/管理员/软删除字段和现有安全审计表。
- 验证命令：`uv run ruff check .`；`uv run mypy`；`uv run python scripts/security_scan.py`；本地隔离服务上 `uv run python scripts/basic_dast.py --base-url http://127.0.0.1:8766`；真实 PG/Redis 下 `uv run alembic upgrade head && uv run alembic current` 与 `uv run python -m pytest -q`；`RUN_BROWSER_E2E=1 uv run python -m pytest -q tests/e2e/test_product_flow.py`。
- 验证结果：Ruff 与 40 文件 mypy 通过；pip-audit 无已知漏洞，Bandit 无高危，秘密扫描只有 17 个已审阅的文档示例/假测试夹具命中；基础 DAST 通过；PostgreSQL 位于 `0008_media_storage_backend (head)`；完整套件 71 项、1 项按环境跳过和 53 个子用例通过（133.73 秒），Playwright fake provider E2E 1 项通过。真实 Redis Lua 原子限流和 retry window 已由集成测试验证；抽样日志与告警不含测试秘密。
- 已知问题：CSP 为兼容当前本地 Tailwind runtime 与 Alpine 表达式仍最小范围允许 inline/eval，不能在未迁移构建链前移除；正式告警 webhook、生产域名和凭据属于部署外部配置，离线使用空 sink 验证，未发送外部请求。隔离测试环境使用新 lock；用户现有 8001 开发进程锁定默认 `.venv` 的 cryptography 文件，未中断该用户进程，部署镜像和新环境不受影响。
- 下一步：进入 P10-01，完成 Nginx/TLS compose、SQLite 数据迁移、备份恢复、负载测试和 staging 上线演练。

### 2026-08-03 — P10-01～P10-12 容器化、迁移、恢复与上线演练

- 修改：新增锁定 `uv.lock` 的多阶段非 root 应用镜像、独立 PostgreSQL 16.14 最小降权镜像，以及 PostgreSQL/Redis/Web/Worker/Nginx/一次性媒体卷初始化的完整 Compose。应用镜像固定 Python 3.12.13、FFmpeg/libav 8.1.2、SQLite 3.53.4 和修订后的 libsndfile；四个最终镜像经 Docker Scout 复扫均为 0 Critical/0 High。Nginx 配置 TLS、HTTP 跳转、上传/连接/请求速率限制、代理超时、安全头、静态缓存和健康检查；全部服务使用 `local` 日志驱动按 20 MiB × 30 文件轮转。生产秘密清单、分离备份口令、systemd 每日备份 timer、部署/运维/上线清单同步完成。
- 数据与恢复：新增只读 SQLite→PostgreSQL 迁移器，支持 checksum、dry-run、批次、确定性 ID、owner 校验、幂等、精确 manifest 回滚和 re-import，且不迁移 raw provider request/response。新增 PostgreSQL custom dump 与媒体 tar 的 scrypt + AES-256-GCM 流式加密、认证校验、显式恢复、保留期清理和媒体 missing/orphan/非法路径 inventory。无新业务 Schema；目标数据库仍为 `0008_media_storage_backend`。
- 运行时：增加可配置数据库连接池、生产注册关闭、写冻结 503、独立 Worker DB/Redis/存储健康检查和媒体命名卷 UID 10001 初始化。完整 Compose 实测发现并修复虚拟环境 shebang 迁移与首次命名卷 root 属主问题；最终 PostgreSQL、Redis、Web、Worker、Nginx 全部 healthy，HTTPS readiness 200，管理员登录→身份→列表→退出→失效为 200/200/200/204/401，注册关闭为 `registration_disabled` 403，受保护 Metrics 有/无 token 为 200/401。
- staging 演练：SQLite 四类业务记录 dry-run/import/verify/精确 rollback/re-import/幂等通过，raw provider sentinel 为 0；加密 PostgreSQL 备份恢复到独立数据库后 users/conversation/task/message/media 为 `1|1|1|1|1`，媒体恢复 SHA-256 与源一致。负载测试覆盖登录、任务/媒体列表、上传和轮询，共 110 请求、0 错误、40.44 req/s，最差 P95 606.87 ms（门槛 2,000 ms）；初始基线为 2 Web、每进程 pool 10 + overflow 20、1 Worker、batch 10。
- 验证命令：`docker compose --env-file <staging.env> config --quiet`；`docker compose run --rm web alembic upgrade head`；`docker compose up -d web worker nginx`；`uv run python -m scripts.basic_dast --base-url https://localhost:18443 --ca-file <staging-cert>`；`docker scout cves local://<image> --only-severity critical,high`；`uv run ruff check .`；`uv run mypy`；`uv run python -m scripts.security_scan`；注入真实测试 PG/Redis 后 `uv run python -m pytest -q`；`node --test tests/js/auth_singleflight.test.mjs`；`RUN_BROWSER_E2E=1 uv run python -m pytest -q tests/e2e/test_product_flow.py`；`uv run alembic current && uv run alembic check`。
- 验证结果：Alembic 可从空库顺序升级到 `0008_media_storage_backend (head)` 且无模型漂移；Ruff 全仓与 40 文件 mypy 通过；依赖审计无已知漏洞、Bandit 无高危、秘密扫描仅 18 个已审阅 fixture/example 命中；HTTPS DAST 通过；最终完整套件 75 项、1 项默认 E2E 跳过和 53 个子用例通过（147.11 秒），JS 1 项通过，Playwright fake provider E2E 1 项通过（44.74 秒）。应用/PostgreSQL/Redis/Nginx 最终镜像摘要前缀分别为 `6073f5f72630`、`6d2de3b9c6f1`、`6ab0b6e73817`、`97d490c12ba5`，均为 0C/0H；应用同时为 0M/0L。
- 外部阻塞：P10-10～12 尚需部署方提供真实旧生产数据面与切流窗口、生产域名和 CA 证书、告警 webhook 与具名联系人、命名灰度用户和观察时长，并明确授权任何真实/可能收费的 provider smoke。P5-17 仍需正式 Volcengine 文档、测试凭据和非收费验证方法。未提交任何真实上游视频任务，注册保持关闭。
- 下一步：部署方补齐上述外部条件后，按 `docs/GO_LIVE_CHECKLIST.md` 执行生产冻结、最终备份/迁移、命名灰度和观察；所有生产证据签字前，P10 不标记“完成”。

### 2026-08-03 — 最终完成审计补充

- 审计修正：新增 `/help` BYOK/非收费测试/费用确认/协议边界指南与 `/faq`，并从登录页、工作区和设置页公开链接；旧运维清单逐项区分 staging 已验证与真实生产外部条件。
- 可观测性补强：Web 两个 Uvicorn 进程使用 Prometheus multiprocess 聚合；独立 Worker 在 Compose 私网 `:9100` 暴露租约、结果、时延和 `seedance_worker_up`，不经 Nginx/主机发布。新增存储总量/剩余量/剩余比例、可加载的 Prometheus 主机/DB/队列/重试/磁盘/备份/证书规则，以及备份 timer 原子写入 node-exporter textfile 的工具。
- 最终运行证据：五个长期 Compose 服务全部 healthy；`/help`、`/faq`、HTTPS readiness 和带 token metrics 为 200，无 token metrics 为 401；Worker 指标为 200 且 `seedance_worker_up=1`；Web 聚合产生 8 个 multiprocess 文件并无 `pid` 标签；五服务实配日志均为 `local/20m/30`。
- 供应链记录：最终可构建镜像保持精确基础 digest 与精确安全包版本并已复扫。尝试四次拉取已发布的 `python:3.12.13-alpine3.24` 均被本机 DaoCloud 镜像代理在同一 blob 上 EOF 阻断，因此未把未经本地构建/扫描的替代基线写入仓库；后续维护窗口应在注册表恢复后重新评估稳定分支，但这不改变当前 0C/0H 门禁结果。
- 完成证据与唯一剩余外部条件统一见 `docs/COMPLETION_AUDIT_2026-08-03.md`；没有提交任何真实或可能收费的上游视频任务。

---

## 16. 最终完成定义

只有同时满足以下条件，公网产品化任务才算完成：

- 用户可以注册、登录、刷新会话、退出并安全管理多套 API 凭据。
- 至少 Microflow 内置适配器、兼容协议适配器和声明式 REST 适配器通过完整 contract test；其他宣称支持的提供商逐一通过相同门槛。
- 多租户负向测试证明任何普通用户无法越权访问其他用户资源。
- PostgreSQL、Redis、Web、Worker、Nginx 可由 Docker 重复部署。
- SQLite 数据和媒体迁移经过数量、关系和文件校验。
- 两个 Worker 并发和崩溃恢复不会导致重复收费或重复媒体记录。
- 安全、备份、恢复、日志脱敏、监控和证书续期完成实际演练。
- staging 全流程和生产 smoke test 通过。
- README、用户引导、隐私说明、运维手册和本执行状态同步更新。
