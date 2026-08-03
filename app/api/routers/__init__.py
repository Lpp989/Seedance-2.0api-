from app.api.routers.auth import router as auth_router
from app.api.routers.admin import router as admin_router
from app.api.routers.conversations import router as conversations_router
from app.api.routers.health import router as health_router
from app.api.routers.media import router as media_router
from app.api.routers.metrics import router as metrics_router
from app.api.routers.credentials import router as credentials_router
from app.api.routers.tasks import router as tasks_router

__all__ = ["admin_router", "auth_router", "conversations_router", "credentials_router", "health_router", "media_router", "metrics_router", "tasks_router"]
