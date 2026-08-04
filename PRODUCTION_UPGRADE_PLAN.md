# Seedance 2.0 公网产品化升级计划

> **实施入口**：具体开发顺序、逐项任务、测试门槛、迁移和回滚要求见 [`DEVELOPMENT_EXECUTION_PLAN.md`](DEVELOPMENT_EXECUTION_PLAN.md)。后续开发应以该执行计划为施工主文档。

> **核心架构**：每个用户可保存多套视频生成 API 凭据，并在创建任务时选择提供商、端点和模型；平台通过适配器统一调用，API 费用由用户自己的账户承担
>
> 决策基准：开放注册 · httpOnly Cookie 认证 · PostgreSQL 数据库 · 自有服务器部署
>
> 文档创建：2026-07-16 | 更新：2026-08-03

> **实施状态（2026-08-03）**：以 `DEVELOPMENT_EXECUTION_PLAN.md` 为准，P0～P9 已完成；P10-01～P10-09 及全部可离线实施内容、staging 迁移/恢复/安全/负载/完整 Compose 演练和最终完成审计已通过。P10-10～P10-12 仍需真实生产数据面与切流窗口、域名/CA/秘密和告警目标、具名联系人、命名灰度用户/观察窗口，以及对任何真实上游调用的明确授权，因此生产签字前 P10 保持“离线完成（外部阻塞）”。证据见 `docs/COMPLETION_AUDIT_2026-08-03.md`。

---

## 总体目标

将当前单用户本地工具改造为支持多用户公网访问的生产级应用，具备完整的身份认证、数据隔离、安全防护和运维能力。

## 架构特点

**🔑 多提供商 BYOK（Bring Your Own Key）模式**

- 每个用户注册后可配置多套 API（例如 Microflow、火山引擎及后续接入的兼容服务）
- 同一用户可在不同任务中选择不同 API、端点和模型
- 视频生成费用直接从用户自己的账户扣除
- 平台无需承担任何 API 调用成本
- 无需复杂的配额管理系统
- 网站内部使用统一任务协议；不同上游 API 的请求、查询、取消和结果解析由提供商适配器完成

### 三级 API 适配体系

1. **内置代码适配器**：Microflow、火山引擎等已正式支持的提供商，由平台维护专用代码和完整测试。
2. **兼容协议适配器**：用户选择已支持协议，只需填写 API 地址、密钥和模型；协议兼容的代理服务可以直接接入。
3. **声明式自定义 REST 适配器**：用户通过可视化配置或导入 OpenAPI/示例请求，声明鉴权、创建任务、查询任务、取消任务、字段提取和状态映射，无需执行用户代码。

平台可以使用 AI 根据 API 文档、OpenAPI 文件或脱敏示例辅助生成声明式映射，但生成结果必须经过 Schema 校验、沙盒连接测试、完整任务流程验证和用户确认后才能启用。生产运行时不得让 AI临时猜测字段或动态生成调用逻辑。

> **能力边界**：目标是支持内置 API、兼容协议 API，以及通过可视化映射接入的常规 REST/JSON API，而不是承诺任何未知 API 都能零配置接入。OAuth、复杂签名、WebSocket/SSE、分片上传、多阶段工作流等复杂协议仍需要平台开发专用代码适配器。

---

## 阶段一：身份认证系统与多 API 凭据管理（预计 1.5~2 周）

### 目标

为所有 API 增加用户身份验证，实现基于 httpOnly Cookie 的 JWT 无状态认证方案。

### 数据库变更

新增用户、会话、API 凭据和模型配置表。API 凭据不能直接放在 `users` 表中，否则一个用户只能保存一套配置：

```sql
CREATE TABLE users (
    id                    TEXT PRIMARY KEY,
    username              TEXT UNIQUE NOT NULL,
    email                 TEXT UNIQUE NOT NULL,
    hashed_password       TEXT NOT NULL,
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    is_admin              BOOLEAN NOT NULL DEFAULT FALSE,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE user_sessions (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_token_hash TEXT UNIQUE NOT NULL,
    expires_at     TIMESTAMPTZ NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    revoked_at     TIMESTAMPTZ
);

CREATE TABLE user_api_credentials (
    id                TEXT PRIMARY KEY,
    user_id           TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name              TEXT NOT NULL,
    provider_type     TEXT NOT NULL, -- microflow / volcengine / openai_compatible / ...
    base_url          TEXT NOT NULL,
    encrypted_api_key TEXT NOT NULL,
    extra_config      JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_default        BOOLEAN NOT NULL DEFAULT FALSE,
    is_enabled        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, name)
);

CREATE TABLE user_api_models (
    id              TEXT PRIMARY KEY,
    credential_id   TEXT NOT NULL REFERENCES user_api_credentials(id) ON DELETE CASCADE,
    display_name    TEXT NOT NULL,
    upstream_model  TEXT NOT NULL,
    capabilities    JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_enabled      BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (credential_id, upstream_model)
);
```

**关键变化**：
- ❌ 移除 `quota_tokens` 和 `used_tokens` 字段（无需平台管理配额）
- ✅ API 凭据与用户表分离，一个用户可保存多套提供商配置
- ✅ API 密钥只保存密文；刷新令牌只保存哈希，不保存可直接使用的明文
- ✅ 是否完成 API 配置通过“是否存在已启用凭据”动态计算，避免冗余状态失真

### 新增后端文件

- `app/auth.py` — JWT 签发/验证，bcrypt 密码哈希，Cookie 读写工具函数
- `app/routers/auth.py` — 注册/登录/登出/刷新/当前用户接口
- `app/encryption.py` — API 密钥加密存储工具（使用 Fernet 对称加密）
- `app/providers/base.py` — 统一视频 API 适配器接口
- `app/providers/registry.py` — 提供商适配器注册表与白名单
- `app/providers/microflow.py` — 现有 Microflow/Seedance 调用适配器
- `app/providers/volcengine.py` — 火山引擎直连适配器（确认正式接口协议后实现）
- `app/providers/declarative.py` — 声明式 REST 适配器执行引擎
- `app/providers/mapping_schema.py` — 自定义鉴权、请求、响应和状态映射 Schema
- `app/providers/sandbox.py` — 自定义 API 映射的受限测试与验证

### 新增 API 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/register` | 开放注册（邮箱 + 用户名 + 密码） |
| POST | `/api/auth/login` | 登录，Set-Cookie 写入 access_token + refresh_token |
| POST | `/api/auth/logout` | 清除 Cookie，删除服务端 session 记录 |
| POST | `/api/auth/refresh` | 用 refresh_token 换新 access_token |
| GET  | `/api/auth/me` | 返回当前用户信息和 API 配置状态 |
| GET  | `/api/settings/api-credentials` | 获取当前用户的 API 配置列表（密钥仅返回掩码） |
| POST | `/api/settings/api-credentials` | 新增一套 API 配置 |
| PUT  | `/api/settings/api-credentials/{id}` | 更新本人 API 配置 |
| DELETE | `/api/settings/api-credentials/{id}` | 删除本人未被运行中任务使用的配置 |
| POST | `/api/settings/api-credentials/{id}/test` | 测试指定 API 配置是否有效 |
| GET | `/api/providers` | 返回平台已支持的提供商、字段和能力定义 |
| POST | `/api/provider-mappings/validate` | 静态验证自定义 REST 映射 |
| POST | `/api/provider-mappings/test` | 在受限沙盒中测试映射，不默认创建收费任务 |
| POST | `/api/provider-mappings/import` | 从 OpenAPI 或脱敏示例生成映射草稿 |
| PUT | `/api/provider-mappings/{id}` | 保存用户确认后的版本化映射 |

### 新增依赖（pyproject.toml）

```toml
python-jose[cryptography]>=3.5   # JWT
passlib[bcrypt]>=1.7             # 密码哈希
cryptography>=42.0               # API 密钥加密存储
slowapi>=0.2                     # 频率限制
python-magic>=0.4                # 文件 MIME 检测
```

### API 密钥安全存储

使用 Fernet 对称加密保护用户的 Seedance API 密钥：

```python
# app/encryption.py
from cryptography.fernet import Fernet

# 服务启动时从环境变量加载加密密钥
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")  # 32字节 base64 编码
cipher = Fernet(ENCRYPTION_KEY)

def encrypt_api_key(plain_key: str) -> str:
    return cipher.encrypt(plain_key.encode()).decode()

def decrypt_api_key(encrypted_key: str) -> str:
    return cipher.decrypt(encrypted_key.encode()).decode()
```

⚠️ **生产环境必须**：
- 生成强随机 `ENCRYPTION_KEY`（`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`）
- 将密钥写入 `.env` 文件并加入 `.gitignore`
- 密钥泄露需要立即重新生成并要求所有用户重新配置 API

### Cookie 安全属性

access_token 写入方式（30 分钟有效期）：

```python
response.set_cookie(
    key="access_token",
    value=token,
    httponly=True,    # 防 XSS，JS 无法读取
    secure=True,      # 仅 HTTPS 传输
    samesite="lax",   # 降低跨站请求风险；仍需配合 Origin/CSRF 校验
    max_age=1800,
)
```

refresh_token 同理，有效期 7 天。

### 前端改造

**新增页面：**
- `app/template/pages/login_view.html` — 登录 / 注册表单（含前端校验）
- `app/template/pages/settings_view.html` — 用户设置页（API 配置）

**改写 `app/static/js/pages/auth.js`**（当前为空占位文件）：
- 页面加载时检查登录态，未登录跳转登录页
- 所有 `fetch` 请求加 `credentials: 'include'` 携带 Cookie
- 拦截 401 响应 → 静默刷新 access_token → 自动重试原请求
- 登出按钮触发 `/api/auth/logout` 并跳转登录页
- 检查当前用户是否存在已启用的 API 凭据，未配置时顶部显示提示条引导用户前往设置页

**新增 `app/static/js/pages/settings.js`**：
- API 配置列表，可新增、编辑、测试、禁用和设置默认配置
- 根据 `provider_type` 动态展示密钥、端点和额外参数
- 密钥只允许覆盖，不从服务端回显明文
- “测试连接”调用指定凭据的测试端点

**首次使用流程：**
1. 用户注册 → 登录成功
2. 顶部横幅提示："请先配置您的 Seedance API 密钥"
3. 点击跳转到设置页 → 选择 API 提供商 → 填写端点和密钥 → 测试连接 → 保存
4. 返回生成器页面，选择 API 配置和模型后使用

### 路由保护

所有业务路由注入认证依赖：

```python
# app/auth.py
async def get_current_user(request: Request) -> User:
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401)
    ...

# 所有业务路由加上
current_user: User = Depends(get_current_user)
```

---

## 阶段二：多用户隔离与多 API 适配器（预计 1.5~2 周）

### 目标

1. 消除全部 `local_user` 硬编码，数据按用户隔离
2. 每个任务使用用户明确选择的 API 凭据与模型
3. 将现有调用逻辑从全局单例拆为统一接口 + 提供商适配器
4. 确保创建、查询、取消、下载始终落到同一提供商

### 统一提供商接口

**当前（全局单例模式）：**
```python
# app/volcano_api.py
class VolcanoVideoAPI:
    def __init__(self):
        self.seedance20_url = settings.SEEDANCE20_URL  # 全局配置
        self.seedance20_key = settings.SEEDANCE20_KEY

# 模块底部
volcano_api = VolcanoVideoAPI()  # 全局单例

# 使用时
await volcano_api.create_task(...)
```

**改造后（适配器注册表）：**
```python
# app/providers/base.py
class VideoProvider(ABC):
    @abstractmethod
    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask: ...

    @abstractmethod
    async def query_task(self, upstream_task_id: str) -> ProviderTaskStatus: ...

    async def cancel_task(self, upstream_task_id: str) -> None: ...
    async def test_connection(self) -> ProviderHealth: ...

# app/providers/registry.py
PROVIDERS = {
    "microflow": MicroflowProvider,
    "volcengine": VolcengineProvider,
    # 新提供商必须显式注册，不能根据用户输入动态 import
}

def build_provider(credential: UserApiCredential) -> VideoProvider:
    provider_class = PROVIDERS[credential.provider_type]
    return provider_class(
        base_url=validate_provider_url(credential.base_url),
        api_key=decrypt_api_key(credential.encrypted_api_key),
        extra_config=credential.extra_config,
    )
```

`UnifiedVideoRequest` 只包含站内统一字段。各适配器负责能力校验和字段转换，例如时长、分辨率、宽高比、首尾帧、参考图、音频及回调能力。前端根据 `/api/providers` 返回的能力矩阵禁用不受支持的组合。

### 任务表必须固化上游归属

为 `tasks` 增加以下字段：

```sql
ALTER TABLE tasks ADD COLUMN credential_id TEXT REFERENCES user_api_credentials(id);
ALTER TABLE tasks ADD COLUMN provider_type TEXT;
ALTER TABLE tasks ADD COLUMN upstream_model TEXT;
ALTER TABLE tasks ADD COLUMN upstream_task_id TEXT;
ALTER TABLE tasks ADD COLUMN provider_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb;
```

- `credential_id` 标识所用凭据；只能选择当前用户自己的凭据
- `provider_type`、`upstream_model` 和必要的非敏感配置快照用于审计与兼容后续配置变更
- `provider_snapshot` 严禁写入 API 密钥
- 运行中任务使用的凭据不允许硬删除，只能禁用；任务结束后可按保留策略处理

### 路由层改造（app/routers/tasks.py）

所有调用 `volcano_api` 的地方改为：

```python
@router.post("/api/create_task")
async def create_task(
    req: CreateTaskRequest,
    current_user: User = Depends(get_current_user)
):
    credential = await get_owned_credential(
        user_id=current_user.id,
        credential_id=req.credential_id,
    )
    provider = build_provider(credential)
    validate_capabilities(req, provider.capabilities)
    provider_result = await provider.create_task(to_unified_request(req))
```

### 后台轮询器改造（app/task_worker.py）

轮询任务状态时需要读取任务归属用户的 API 配置：

```python
async def _process_task(task: dict) -> None:
    credential = await get_owned_credential(
        user_id=task["user_id"],
        credential_id=task["credential_id"],
        include_disabled=True,
    )
    if not credential:
        logger.warning("任务 %s 的 API 凭据缺失", task["id"])
        return
    provider = build_provider(credential)
    provider_result = await provider.query_task(task["upstream_task_id"])
```

后台任务不能读取“用户当前默认 API”，否则用户修改默认配置后，旧任务会被错误地发送到新提供商。

### 数据库层（app/database.py）

- 所有函数的 `user_id` 参数去掉 `= _LOCAL_USER` 默认值，改为必填
- 所有 SELECT / UPDATE / DELETE 补充用户归属条件
- 删除模块顶部的 `_LOCAL_USER = "local_user"` 常量
- 查询凭据、模型和任务时都必须同时验证 `user_id`，禁止只凭资源 ID 访问

### 路由层（全局替换）

涉及文件及改动点数量：

| 文件 | 改动点（约） |
|---|---|
| `app/routers/tasks.py` | 12 处 |
| `app/routers/conversations.py` | 6 处 |
| `app/routers/media.py` | 5 处 |
| `app/task_worker.py` | 3 处（后台轮询，任务记录带 user_id） |

替换方式：

```python
# 改造前
tasks = await get_user_tasks(_LOCAL_USER, limit)

# 改造后
tasks = await get_user_tasks(current_user.id, limit)
```

### 文件存储隔离

所有文件路径加入用户 ID 前缀，防止不同用户文件路径冲突：

```
改造前：videos/local_user/{task_id}.mp4
改造后：videos/{user_id}/{task_id}.mp4
```

OSS 和本地存储路径逻辑统一在 `oss_client.py` 调整。

### 数据库隔离完整性检查

改造完成后用 SQL 验证所有业务表都有正确的用户隔离：

```sql
-- 以下查询应该全部返回 0
SELECT COUNT(*) FROM conversations WHERE user_id IS NULL;
SELECT COUNT(*) FROM tasks WHERE user_id IS NULL;
SELECT COUNT(*) FROM chat_messages WHERE user_id IS NULL;
SELECT COUNT(*) FROM media_library WHERE user_id IS NULL;
```

### ❌ 移除不需要的功能

由于采用"用户自带密钥"模式，以下功能全部不需要：

- ~~配额管理系统（`app/quota.py`）~~
- ~~Token 消耗统计~~
- ~~每日预算限制（`DAILY_BUDGET_USD` 配置项）~~
- ~~单任务费用上限（`MAX_TASK_ESTIMATED_USD` 配置项）~~

费用控制完全由用户自己的上游 API 账户负责。平台仍需保留频率限制、并发限制和文件存储限制，用于保护本站服务器资源。

### 改造工作量

| 文件 | 改动点（约） | 主要工作 |
|---|---|---|
| `app/volcano_api.py` | 重构 | 将现有逻辑迁入 Microflow 适配器并移除全局单例 |
| `app/providers/*` | 新增 | 统一接口、注册表、能力定义及各提供商适配器 |
| `app/routers/tasks.py` | 12+ 处 | 按 `credential_id` 构造适配器并保存上游归属 |
| `app/routers/conversations.py` | 6 处 | 移除 `_LOCAL_USER` 硬编码 |
| `app/routers/media.py` | 5 处 | 文件路径加 user_id 前缀 |
| `app/task_worker.py` | 3+ 处 | 按任务记录读取原 API 凭据与适配器 |
| `app/database.py` | 20+ 处 | 函数参数去掉默认值，增加凭据归属校验 |

---

## 阶段三：安全加固（预计 0.5 周）

### 输入验证（app/schemas.py）

```python
from pydantic import Field
from typing import Literal

class CreateTaskRequest(BaseModel):
    prompt: Optional[str] = Field(None, max_length=2000)
    duration: int = Field(5, ge=4, le=15)
    ratio: Literal["16:9", "9:16", "1:1", "21:9", "4:3", "3:4"]
    reference_inputs: Optional[List[dict]] = Field(None, max_length=5)
    credential_id: str
    model_id: str
```

通用 Schema 只做站内基础校验；提供商特有的范围和组合限制由对应适配器的能力定义二次校验。

### 文件上传安全（app/routers/media.py）

- 图片上限：20 MB
- 视频上限：200 MB
- 音频上限：50 MB
- 用 `python-magic` 检测真实 MIME type（不信任文件扩展名）
- 文件名净化：`os.path.basename` + 白名单字符过滤，防路径遍历攻击

### 频率限制策略（slowapi）

| 端点 | 限制 | 计数 key |
|---|---|---|
| POST `/api/auth/register` | 5 次 / 小时 | IP |
| POST `/api/auth/login` | 10 次 / 分钟 | IP |
| POST `/api/create_task` | 3 次 / 分钟 | user_id |
| POST `/api/upload` | 20 次 / 分钟 | user_id |

### CORS 配置（main.py）

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://your-domain.com"],
    allow_credentials=True,   # httpOnly Cookie 跨域必须设置
    allow_methods=["*"],
    allow_headers=["*"],
)
```

### Cookie、CSRF 与会话安全

- access token 使用 `HttpOnly + Secure + SameSite=Lax`，生产环境禁止通过 HTTP 访问
- 所有 POST / PUT / PATCH / DELETE 接口校验 `Origin` / `Referer`；若前后端跨站部署，增加双提交 CSRF Token
- refresh token 每次刷新后轮换，数据库仅保存 SHA-256/HMAC 哈希；检测旧令牌重放时撤销该会话族
- 登录、修改密码、修改 API 凭据后记录安全审计日志

### 自定义 API 端点安全

- `provider_type` 必须来自服务端注册表，禁止动态加载用户指定代码
- `base_url` 仅允许 HTTPS；解析并拦截回环、链路本地、私网、云元数据地址，防止 SSRF
- 重定向后再次校验目标地址，限制端口、响应大小和超时
- 日志、异常、审计记录和配置响应中统一脱敏 API 密钥与 Authorization 头

### 密码策略

注册时校验：长度 ≥ 8 位，包含字母和数字，不允许与用户名相同。

---

## 阶段四：SQLite → PostgreSQL 迁移（预计 1~1.5 周）

### 新增依赖

```toml
asyncpg>=0.30
sqlalchemy[asyncio]>=2.0
alembic>=1.16
```

### 迁移策略

统一采用 SQLAlchemy 2.x AsyncSession + asyncpg + Alembic，避免一部分业务使用裸 SQL、另一部分使用 ORM 所造成的事务和迁移割裂：

1. 为现有表建立 SQLAlchemy 模型，并用 Alembic 生成、人工审查首个迁移
2. 建立 Repository/Service 层，逐步替换 `aiosqlite` 与散落的裸 SQL
3. 编写一次性迁移脚本：从旧 SQLite 分批读取、校验并写入 PostgreSQL
4. 对记录数、主外键、用户归属、任务状态和文件索引做迁移校验
5. 在预发布环境完成回滚与恢复演练后正式切换

### 新增环境变量（.env）

```dotenv
# 数据库连接
DATABASE_URL=postgresql+asyncpg://seedance:yourpassword@localhost:5432/seedance

# JWT 签名密钥（随机生成，保密）
JWT_SECRET_KEY=your-random-secret-key-min-32-chars

# API 密钥加密（Fernet 密钥，使用上面的命令生成）
ENCRYPTION_KEY=your-fernet-key-base64-encoded

# 域名（用于 Cookie domain 设置）
DOMAIN=your-domain.com

# CORS 白名单
ALLOWED_ORIGINS=https://your-domain.com

# 移除不再需要的全局业务 API 配置
# ❌ SEEDANCE20_KEY=...      （改为用户保存多套 API 凭据）
# ❌ SEEDANCE20_URL=...
# ❌ MAX_TASK_ESTIMATED_USD   （不需要平台限制）
# ❌ DAILY_BUDGET_USD
```

### 密钥生成命令

```bash
# JWT Secret Key（至少 32 字符的随机字符串）
python -c "import secrets; print(secrets.token_urlsafe(48))"

# Fernet Encryption Key
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 连接池配置

```python
engine = create_async_engine(
    settings.DATABASE_URL,
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    pool_recycle=3600,
)
```

---

## 阶段五：管理后台（预计 0.5周，简化版）

### 目标

管理员可查看用户列表、禁用恶意账号、查看全局统计。

**注意**：由于用户自带密钥模式，管理后台无需配额管理功能，工作量大幅减少。

### 新增文件

- `app/routers/admin.py` — 管理 API（is_admin=1 才可访问）
- `app/template/pages/admin_view.html` — 管理面板前端页面

### 管理 API（简化版）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET    | `/admin/users` | 用户列表，支持分页和关键词搜索 |
| PUT    | `/admin/users/{id}/status` | 启用 / 停用账号（设置 is_active） |
| DELETE | `/admin/users/{id}` | 软删除账号并进入延迟清理流程，需二次确认和审计 |
| GET    | `/admin/stats` | 全局统计：注册数、活跃用户数、生成任务总数 |

### ❌ 不需要的功能

- ~~配额调整接口~~（用户自己充值 Seedance 账户）
- ~~费用监控面板~~（平台不承担费用）
- ~~Token 消耗统计~~

---

## 阶段六：容器化与服务器部署（预计 0.5 周）

### 新增文件列表

- `Dockerfile`
- `docker-compose.yml`
- `nginx.conf`
- `scripts/create_admin.py`

### Dockerfile 要点

```dockerfile
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y ffmpeg libmagic1
COPY pyproject.toml uv.lock ./
RUN pip install uv && uv sync --frozen --no-dev
COPY . .
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser
EXPOSE 8001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "2"]
```

### docker-compose.yml 服务结构

- **db**：PostgreSQL 16，数据卷持久化，健康检查
- **app**：FastAPI 应用，挂载 outputs/ 和 logs/ 目录
- **nginx**：反向代理 + SSL 终止 + 静态文件直接服务

### 服务器初始化步骤

```bash
# 1. 安装 Docker
curl -fsSL https://get.docker.com | sh
sudo apt install docker-compose-plugin

# 2. 申请 HTTPS 证书（域名 DNS 需先解析到此服务器 IP）
sudo apt install certbot
sudo certbot certonly --standalone -d your-domain.com

# 3. 配置生产环境变量
cp .env.example .env
# 填写：DB_PASSWORD / JWT_SECRET_KEY / ENCRYPTION_KEY / DOMAIN / ALLOWED_ORIGINS

# 4. 构建并启动
docker compose up -d --build

# 5. 初始化数据库表结构
docker compose exec app alembic upgrade head

# 6. 创建管理员账号
docker compose exec app python -m scripts.create_admin

# 7. 验证
curl https://your-domain.com/api/health
```

---

## 改动文件总览

### 新增文件（规模以实现和测试结果为准）

```
app/
├── auth.py                       # JWT + Cookie 工具（~150 行）
├── encryption.py                  # API 密钥加密与轮换工具
├── providers/
│   ├── base.py                    # 统一视频 API 接口
│   ├── registry.py                # 提供商注册表和能力定义
│   ├── microflow.py               # Microflow 适配器
│   └── volcengine.py              # 火山引擎直连适配器
├── routers/
│   ├── auth.py                   # 认证接口（~200 行）
│   ├── settings.py               # 多 API 凭据管理接口
│   └── admin.py                  # 管理员接口（~200 行）
└── template/pages/
    ├── login_view.html           # 登录/注册页（~150 行）
    ├── settings_view.html        # 多 API 配置页
    └── admin_view.html           # 管理面板（~200 行）
migrations/                       # Alembic 迁移文件目录
scripts/
└── create_admin.py               # 初始化管理员脚本
Dockerfile
docker-compose.yml
nginx.conf
```

### 修改文件

```
app/
├── config.py           # 新增 DATABASE_URL、JWT_SECRET_KEY、DOMAIN 等服务端配置
├── database.py         # 切换 PostgreSQL 驱动，去除 local_user 默认值
├── schemas.py          # 严格输入校验
├── task_worker.py      # 传入真实 user_id
├── routers/
│   ├── tasks.py        # 注入 current_user，替换 ~12 处 _LOCAL_USER
│   ├── conversations.py
│   └── media.py        # 文件安全校验
├── static/js/pages/
│   └── auth.js         # 完整实现登录态管理和 Token 刷新
├── template/index.html # 引入登录状态检查
main.py                 # CORS 中间件、频率限制注册
pyproject.toml          # 新增依赖
.env.example            # 补充新增必填字段说明
```

---

## 工作量与时间线（高层参考）

下表是产品阶段的粗略拆分。实际施工已在 `DEVELOPMENT_EXECUTION_PLAN.md` 中扩展为 P0～P10，并额外包含测试护栏、独立 Worker、迁移演练、安全验证和上线观察；后续排期以执行计划为准。

| 阶段 | 内容 | 预估工时 | 前置依赖 | 变化 |
|---|---|---|---|---|
| 一 | 身份认证系统 + 多 API 凭据管理 | 1.5 ~ 2 周 | — | 增加多配置页面和加密存储 |
| 二 | 多用户隔离 + 提供商适配器 | 1.5 ~ 2 周 | 阶段一 | 先迁移 Microflow，再逐个增加提供商 |
| 三 | 安全加固 | 0.5 周 | 阶段一、二 | 移除费用保护逻辑 |
| 四 | PostgreSQL 迁移 | 1 ~ 1.5 周 | 阶段二 | 统一 SQLAlchemy 数据访问层并迁移数据 |
| 五 | 管理后台 | 0.5 周 | 阶段一、二 | 简化（无配额管理） |
| 六 | 容器化与部署 | 0.5 周 | 全部 | 无变化 |
| **合计** | | **核心开发约 9 ~ 13 周；含上线演练约 11 ~ 16 周** | | 已包含声明式 REST 引擎；复杂未知协议仍需额外适配 |

---

## 核心架构优势对比

| 维度 | 平台统一密钥模式 | 用户自带密钥模式（✅ 本方案） |
|---|---|---|
| **平台成本** | 承担所有 API 费用 💸 | 零成本 ✅ |
| **配额管理** | 需要复杂的限额和监控 | 无需管理 ✅ |
| **风险** | 账单可能被恶意刷爆 ⚠️ | 用户自负风险 ✅ |
| **用户门槛** | 低（注册即用） | 中（需自备 API 密钥） |
| **开发复杂度** | 中 | 中高（加密存储、能力矩阵和适配器） |
| **扩展性** | 受平台预算限制 | 无限扩展 ✅ |

---

## 用户使用流程

```mermaid
graph TD
    A[注册账号] --> B[登录成功]
    B --> C{是否配置 API?}
    C -->|否| D[顶部提示条: 请配置 API]
    D --> E[进入设置页]
    E --> F[选择提供商并填写端点和 API Key]
    F --> G[测试连接]
    G -->|成功| H[保存配置]
    G -->|失败| F
    H --> I[选择 API 配置和模型并开始生成]
    C -->|是| I
```

---

## 上线前与上线后运维检查清单（更新版）

### 安全与合规
- [ ] 生产 HTTPS 证书有效，ACME 自动续期与到期告警已接入。（外部阻塞：需要生产域名、CA 证书和告警目标；staging TLS、续期命令与 runbook 已验证。）
- [ ] 生产 `ENCRYPTION_KEY` 和 `JWT_SECRET_KEY` 已存入独立秘密系统并完成恢复授权。（外部阻塞：需要部署方的生产秘密系统；应用强校验、轮换格式和不入镜像已验证。）
- [x] 服务条款、隐私政策、内容规则和数据删除页面已实现并由测试/HTTPS staging 验证；正式法律审阅与生产发布随切流完成。

### 数据库与备份
- [x] PostgreSQL 每日加密 custom dump 的 systemd timer、独立备份口令和 30 天保留已实现。
- [x] PostgreSQL 与媒体加密备份均已完成隔离恢复和内容/校验和核对。

### 存储与日志
- [x] 全部 Compose 服务启用 Docker `local` 日志轮转（20 MiB × 30 文件），结构化日志由 stdout 输出。
- [x] 导出存储总量、剩余字节、剩余比例和可写性指标，并定义 30%/15% 告警阈值。（生产告警路由仍需外部目标。）
- [x] 当前 production compose 使用私有本地命名卷，OSS 不适用；未来启用 OSS 前必须另做权限、CORS、生命周期和恢复验收。

### 功能验证
- [x] 自动化与 staging 已验证测试账号注册；production compose 默认关闭注册，待灰度签字后开放。
- [x] 自动化 contract/E2E 已验证同账号两套不同配置、创建/查询/取消和收费确认；未调用真实收费上游。
- [x] 修改默认 API 后，已有任务继续使用创建时冻结的凭据、提供商、模型和映射版本。
- [x] SSRF 矩阵阻止 localhost、IPv4/IPv6 私网、容器网络、DNS/重定向绕过和云元数据地址。
- [x] Redis 原子频率限制覆盖注册、登录、任务创建、上传和凭据测试，并验证重试窗口。
- [x] 管理员工作区与 API 已验证统计、搜索、禁用、恢复、软删除、二次确认和审计。
- [x] 跨用户矩阵已验证用户 A 无法查看或操作用户 B 的凭据、对话、任务和媒体。

### 监控告警
- [ ] 生产主机 CPU / 内存 / Docker 数据盘监控已接入。（外部阻塞：需要生产监控平台和主机。）
- [ ] 生产数据库连接池阈值告警已接入。（指标和阈值已实现；需要生产告警路由。）
- [ ] 生产应用错误告警已接入。（脱敏 webhook sink 和测试已完成；需要正式 webhook/错误平台。）

### 用户支持
- [x] `/help` 提供 BYOK、最小权限密钥、模型、非收费测试、费用确认和协议边界引导。
- [x] 设置页和统一 API 错误提供密钥缺失、鉴权、连接、SSRF、限流和上游状态等清晰提示。
- [x] `/faq` 说明收费归属、密钥保护、未知提交、任务快照、删除、隔离、媒体保留和安全支持信息。

---

## 附录：用户引导文档模板

### 如何配置视频生成 API

1. 在本平台“设置 → API 配置”中选择已支持的提供商
2. 前往该提供商的官方控制台创建 API 密钥，并确认已开通目标模型
3. 按设置页说明填写 API 端点、密钥和模型标识
4. 点击“测试连接”，确认鉴权和端点有效
5. 保存后，可在生成器中选择这套 API 配置和模型

火山引擎直连、Microflow 等服务的密钥和请求协议可能不同，必须选择正确的提供商类型。不要把一个服务的密钥填入另一服务的端点。

**注意事项：**
- API 密钥将被加密存储在服务器，但请妥善保管
- 密钥泄露可能导致您的账户被他人使用
- 定期更换密钥可提升安全性
- 生成视频的费用将从所选 API 提供商的个人账户扣除

---

## 下一步行动

确认本计划后，从 **阶段一：身份认证系统 + 多 API 凭据管理** 开始实施。阶段二首先把当前 Microflow 调用迁移为第一个适配器，保持现有功能不回退；之后依据已确认的官方 API 文档逐个增加提供商。

建议在 Git 分支 `feature/multi-user-byok` 上开发，完成本地测试后合并主分支，再继续后续阶段。

---

**文档版本**: v2.2（三级 API 适配架构）
**最后更新**: 2026-08-03
