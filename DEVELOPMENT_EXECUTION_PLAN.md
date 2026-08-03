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

- [ ] P0-01 记录 Python、uv、FFmpeg 和当前测试结果。
- [ ] P0-02 为现有所有 API 路由生成端点清单和最小烟雾测试。
- [ ] P0-03 补齐现有任务幂等、状态转换、取消、转存的单元测试。
- [ ] P0-04 补齐对话、消息、媒体 CRUD 的仓储测试，明确当前预期行为。
- [ ] P0-05 增加 Ruff，并只启用不会造成大规模噪声的规则；增加基础类型检查范围。
- [ ] P0-06 建立测试环境变量文件和禁止真实网络调用的默认 fixture。
- [ ] P0-07 更新 README 的测试命令和开发依赖说明。

退出门槛：

- 当前功能测试全部通过。
- 默认测试运行不会访问真实 Microflow、OSS、ImgBB 或 TempFile。
- 已记录基线覆盖率；本阶段不要求追求固定百分比。

回滚：仅新增测试和开发配置，可直接撤销，不改运行时数据。

### P1：配置、应用工厂和数据库基础（预计 4～6 天）

目标：建立生产配置边界和可测试的 PostgreSQL 数据访问框架。

任务：

- [ ] P1-01 将配置改为 Pydantic Settings，按 `development/test/production` 校验。
- [ ] P1-02 生产环境缺少 `DATABASE_URL`、`JWT_SECRET_KEY`、加密密钥时启动失败。
- [ ] P1-03 创建 FastAPI app factory，测试可以注入数据库和外部客户端。
- [ ] P1-04 添加 SQLAlchemy async engine、session dependency 和事务边界。
- [ ] P1-05 初始化 Alembic，建立当前业务表的 PostgreSQL baseline migration。
- [ ] P1-06 创建模型和 Repository；先保持旧路由可通过兼容层访问。
- [ ] P1-07 添加 PostgreSQL 集成测试 fixture，测试结束自动回滚或清库。
- [ ] P1-08 添加 Redis 客户端与健康检查，但本阶段不承载核心状态。
- [ ] P1-09 `/health/live` 仅检查进程；`/health/ready` 检查 DB、Redis 和必要目录。

退出门槛：

- 全新 PostgreSQL 可从零执行 `alembic upgrade head`。
- `alembic downgrade` 至少可回退最近一个非破坏性迁移。
- Repository 集成测试通过，路由测试可注入事务化测试数据库。
- 生产配置不再回退到弱默认秘密。

回滚：Web 仍可在开发分支使用旧 SQLite 兼容层；未完成迁移前不删除原数据库代码。

### P2：用户、认证、会话与 CSRF（预计 5～7 天）

目标：完成可审计、可撤销、Cookie 化的认证闭环。

任务：

- [ ] P2-01 创建 users、sessions、audit events 模型和迁移。
- [ ] P2-02 实现用户名/邮箱规范化、密码策略和 Argon2id 哈希。
- [ ] P2-03 实现注册、登录、refresh 轮换、登出、全部登出和 `/me`。
- [ ] P2-04 Cookie 设置封装并覆盖开发/生产差异测试。
- [ ] P2-05 实现 refresh token 重放检测与会话族撤销。
- [ ] P2-06 为修改状态的请求实现 Origin 校验；确认单域部署策略。
- [ ] P2-07 登录/注册采用 Redis 分布式限流，并记录不含秘密的安全事件。
- [ ] P2-08 添加登录/注册页面以及前端统一 `apiFetch`：携带 Cookie、单次静默刷新、重试原请求。
- [ ] P2-09 多个并发 401 只允许触发一个 refresh 请求，避免刷新风暴。
- [ ] P2-10 管理员创建脚本从交互输入或安全环境变量读取密码，不在命令行参数中暴露。

退出门槛：

- 注册、登录、刷新、退出、禁用账号、过期和重放测试全部通过。
- 浏览器 JavaScript 无法读取认证 Cookie。
- 未登录用户不能调用业务 API；登录页和健康检查除外。
- 认证错误不泄露“邮箱是否存在”等不必要信息。

回滚：迁移可保留用户表但关闭认证路由；不得通过生产环境开关绕过业务鉴权。

### P3：多租户数据隔离（预计 6～8 天）

目标：彻底消除 `local_user`，确保任何业务资源只能由所属用户访问。

任务：

- [ ] P3-01 所有业务表 user_id 改为用户外键，Repository 方法强制 user_id 参数。
- [ ] P3-02 删除 `_LOCAL_USER` 常量和所有默认 user_id。
- [ ] P3-03 任务、对话、消息、媒体的查改删 SQL 同时过滤资源 ID 和 user ID。
- [ ] P3-04 禁止路由接受客户端 user_id；只使用 `Depends(get_current_user)`。
- [ ] P3-05 创建消息前校验 conversation 属于当前用户；引用 task/media 时同样校验。
- [ ] P3-06 文件路径改为 `users/{user_id}/...`，文件名使用服务端 UUID。
- [ ] P3-07 增加跨用户矩阵测试：列表、读取、修改、删除、下载、引用和取消。
- [ ] P3-08 对越权资源统一返回 404。
- [ ] P3-09 管理员跨用户读取使用独立接口、依赖和审计事件，不复用普通仓储捷径。

退出门槛：

- `rg "local_user|_LOCAL_USER" app tests` 只允许出现在明确的旧数据迁移 fixture 中。
- 用户 A 无法通过猜测用户 B 的任何 ID 获取、修改、引用或删除数据。
- 所有业务表 `user_id IS NULL` 数量为 0，且无孤儿外键。

回滚：保留迁移前数据库备份；从 UUID 用户归属回退前必须停写。

### P4：多 API 凭据、映射管理与密钥加密（预计 7～10 天）

目标：用户可安全保存、测试、选择多套 API 配置。

任务：

- [ ] P4-01 创建 credentials、models 表和索引迁移。
- [ ] P4-02 实现版本化加密服务；密钥只在调用适配器的最短作用域内解密。
- [ ] P4-03 实现提供商注册表和 `/api/providers` 能力响应。
- [ ] P4-04 实现凭据 CRUD、软删除、默认凭据和密钥覆盖语义。
- [ ] P4-05 API 响应只返回密钥掩码，不返回密文、长度或可推断秘密的信息。
- [ ] P4-06 实现 HTTPS URL 校验、私网/本机/元数据地址阻断和重定向复检。
- [ ] P4-07 凭据测试设置严格超时，不创建收费任务，并对结果脱敏。
- [ ] P4-08 设置页支持多凭据列表、动态字段、模型管理、测试和默认选择。
- [ ] P4-09 实现加密密钥轮换命令，支持 dry-run、批处理和失败恢复。
- [ ] P4-10 创建 provider_mappings 表、版本约束和用户归属索引。
- [ ] P4-11 定义声明式映射的严格 Pydantic/JSON Schema，拒绝未知字段和可执行表达式。
- [ ] P4-12 设置页增加“兼容协议”和“自定义 REST”入口，并明确能力边界。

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

- [ ] P5-01 定义统一请求、任务状态、错误、能力和健康检查 Schema。
- [ ] P5-02 将 `VolcanoVideoAPI` 的 Microflow 逻辑迁入 `MicroflowProvider`。
- [ ] P5-03 移除全局 `volcano_api`；通过注册表按凭据构造适配器。
- [ ] P5-04 创建任务请求增加 credential/model，服务端校验归属和能力。
- [ ] P5-05 tasks 表保存 provider、credential、model、upstream task ID 和脱敏快照。
- [ ] P5-06 幂等键和请求指纹加入 user 与 credential 作用域。
- [ ] P5-07 映射 Microflow 状态到站内统一状态机。
- [ ] P5-08 原始请求/响应改为白名单脱敏保存；清除 Authorization、签名 URL 和秘密。
- [ ] P5-09 前端生成器从服务端能力矩阵渲染 API/模型选项和参数可用性。
- [ ] P5-10 为 Microflow 添加 mock contract tests，覆盖创建、未知提交、查询、取消、完成和错误。
- [ ] P5-11 实现兼容协议适配器，允许安全自定义端点和模型，但固定协议结构。
- [ ] P5-12 实现声明式 REST 引擎第一版：Bearer/Header Key + JSON/form-data + 异步轮询 + JSONPath 提取。
- [ ] P5-13 实现映射验证沙盒、网络/响应/时间/重试限制和请求预览。
- [ ] P5-14 实现 OpenAPI/脱敏样例导入；AI 只生成映射草稿，服务端按不可信输入处理。
- [ ] P5-15 实现映射版本冻结，任务记录并使用创建时的 mapping_id + version。
- [ ] P5-16 为声明式引擎添加恶意映射、异常响应、错误状态和收费流程确认测试。
- [ ] P5-17 取得正式文档和测试环境后，再作为独立任务实现 VolcengineProvider。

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

- [ ] P6-01 从 FastAPI lifespan 移除 `background_poller()`。
- [ ] P6-02 新建独立 Worker 入口和 Docker service。
- [ ] P6-03 使用 `FOR UPDATE SKIP LOCKED` 或原子 UPDATE 实现带过期时间的任务租约。
- [ ] P6-04 查询、下载、缩略图、入库分别保持幂等；沿用并强化 finalization lock。
- [ ] P6-05 对 429、5xx、网络超时使用有上限的退避和抖动。
- [ ] P6-06 记录 next_poll_at、attempt_count、last_provider_error，避免固定频率打爆上游。
- [ ] P6-07 实现优雅停机：停止领取新任务，允许当前步骤在期限内结束。
- [ ] P6-08 增加两个 Worker 并发领取、崩溃续租、重复消息和重启恢复测试。
- [ ] P6-09 用户凭据被禁用时允许已运行任务查询；凭据被安全删除前阻止运行中引用。

退出门槛：

- 两个 Worker 并发运行时，同一任务只转存一次、只新增一个媒体记录。
- Web 横向扩容不会额外启动轮询器。
- Worker 在任意主要步骤崩溃后可恢复，且不会重复收费创建任务。

回滚：Worker 可缩容到单实例；不能把轮询器重新放回每个 Web 进程。

### P7：上传、媒体和存储安全（预计 4～6 天）

目标：建立流式、安全、按用户隔离的媒体链路。

任务：

- [ ] P7-01 上传改为流式读取，在写满限制前终止，不把大文件整体留在内存。
- [ ] P7-02 使用真实 MIME 检测、允许列表和媒体解码验证；扩展名仅用于展示。
- [ ] P7-03 限制图片 20 MB、音频 50 MB、视频 200 MB，并允许管理员下调。
- [ ] P7-04 图像像素数、视频时长/分辨率和压缩炸弹防护。
- [ ] P7-05 所有下载经授权检查或短期签名 URL；禁止任意路径读取。
- [ ] P7-06 删除采用 tombstone + cleanup job，失败重试并可审计。
- [ ] P7-07 临时第三方托管在 UI 明示隐私影响，并可由生产配置禁用。
- [ ] P7-08 增加路径遍历、伪造 MIME、超限、跨用户下载和对象删除失败测试。

退出门槛：

- 文件路径不能被客户端控制。
- 用户 A 无法下载或删除用户 B 的物理对象。
- 超限和非法媒体不会产生永久残留文件。

回滚：保留原 Storage adapter 的只读兼容路径，用于读取迁移前对象；新上传不得写入旧扁平路径。

### P8：前端整合与端到端体验（预计 5～7 天）

目标：完成从注册到多 API 生成、历史和设置的完整用户流程。

任务：

- [ ] P8-01 登录/注册页包含前端提示但以服务端校验为准。
- [ ] P8-02 全局导航显示用户、设置、登出和管理员入口。
- [ ] P8-03 未配置凭据显示引导横幅，不进入无限跳转。
- [ ] P8-04 设置页完成凭据与模型 CRUD、测试、默认项和危险操作确认。
- [ ] P8-05 生成器明确选择 API 和模型，参数随能力矩阵变化。
- [ ] P8-06 移除所有前端 `user_id` query 参数和硬编码用户对象。
- [ ] P8-07 统一处理 401、403、404、409、422、428、429 和上游错误。
- [ ] P8-08 添加 Playwright E2E：注册、登录、配置 mock API、创建任务、轮询成功、媒体查看、退出。
- [ ] P8-09 添加跨用户 E2E 和移动端关键页面检查。
- [ ] P8-10 可访问性：表单 label、键盘操作、焦点、错误提示和对比度。

退出门槛：

- 新用户不看文档也能完成首次配置和 mock 生成流程。
- 页面刷新和 access token 过期不会丢失未提交表单，也不会反复刷新令牌。
- 前端不再发送 user_id 决定资源归属。

回滚：可暂时隐藏某个新提供商，但认证和多租户上下文不能回退。

### P9：管理、安全加固与可观测性（预计 5～7 天）

目标：达到公网试运行的最低安全和运维标准。

任务：

- [ ] P9-01 管理员列表、搜索、禁用、恢复、软删除和统计接口。
- [ ] P9-02 管理员不能删除自己；最后一个管理员不能被禁用。
- [ ] P9-03 管理员操作二次确认并写入审计日志。
- [ ] P9-04 Redis 分布式限流覆盖注册、登录、创建任务、上传、测试凭据。
- [ ] P9-05 增加安全响应头：HSTS、CSP、X-Content-Type-Options、Referrer-Policy 等。
- [ ] P9-06 限制请求体、超时、并发连接和上传速率。
- [ ] P9-07 结构化日志加入 request_id、user_id 哈希/ID、task_id、provider、latency；统一脱敏。
- [ ] P9-08 暴露 Prometheus 指标或等价监控：请求、错误、队列、任务时延、Worker 租约、DB 池、存储。
- [ ] P9-09 接入异常告警；发送前过滤 Cookie、Authorization、API Key、提示词和媒体 URL。
- [ ] P9-10 依赖漏洞、秘密扫描、静态安全检查和基础 DAST。
- [ ] P9-11 补充服务条款、隐私政策、内容规则、用户数据删除说明。

退出门槛：

- 安全测试清单通过，无高危未处理项。
- 日志和错误平台抽样确认不含秘密。
- 可从监控判断 Web、DB、Redis、Worker、上游和存储哪一层故障。

回滚：管理功能可关闭；安全头若影响第三方脚本只能按最小范围调整 CSP，不整体关闭。

### P10：容器化、数据迁移与上线（预计 6～9 天）

目标：可重复部署、可恢复、可灰度回滚。

任务：

- [ ] P10-01 Dockerfile 使用非 root 用户、多阶段构建和固定 lockfile。
- [ ] P10-02 compose 包含 postgres、redis、web、worker、nginx；健康检查和持久卷齐全。
- [ ] P10-03 Nginx 配置 TLS、上传限制、代理超时、安全头和 Web/静态资源策略。
- [ ] P10-04 编写 `.env.example` 和生产秘密清单；秘密不烘焙进镜像。
- [ ] P10-05 编写 SQLite→PostgreSQL 迁移命令，支持 dry-run、批次、校验和恢复。
- [ ] P10-06 完成 staging 全量演练：备份、迁移、验证、回滚、再次迁移。
- [ ] P10-07 PostgreSQL 每日备份并加密，保留周期明确；实际执行一次恢复演练。
- [ ] P10-08 媒体文件备份/生命周期策略和 orphan 清理 dry-run。
- [ ] P10-09 负载测试覆盖登录、列表、上传和任务轮询；确定连接池与 Worker 数量。
- [ ] P10-10 上线前冻结写入，备份 SQLite/媒体/.env，迁移并运行核对脚本。
- [ ] P10-11 先灰度管理员和少量测试用户，观察至少一个完整任务周期后开放注册。
- [ ] P10-12 配置证书续期、磁盘/备份/错误告警和应急联系人。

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
| P0 基线与护栏 | 未开始 | | | | |
| P1 配置与数据库 | 未开始 | | | | |
| P2 认证与会话 | 未开始 | | | | |
| P3 多租户隔离 | 未开始 | | | | |
| P4 多 API 凭据与映射 | 未开始 | | | | |
| P5 Provider 与声明式引擎 | 未开始 | | | | |
| P6 独立 Worker | 未开始 | | | | |
| P7 媒体安全 | 未开始 | | | | |
| P8 前端与 E2E | 未开始 | | | | |
| P9 安全与运维 | 未开始 | | | | |
| P10 迁移与上线 | 未开始 | | | | |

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
