from fastapi import APIRouter
from app.api.routes.health import router as health_router
from app.api.routes.accounts import router as accounts_router
from app.api.routes.pools import router as pools_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["system"])
api_router.include_router(accounts_router, tags=["sending accounts"])
api_router.include_router(pools_router, tags=["sending pools"])

from app.api.routes.audiences import router as audiences_router
from app.api.routes.campaigns import router as campaigns_router
api_router.include_router(audiences_router, tags=["audiences"])
api_router.include_router(campaigns_router, tags=["campaigns"])

from app.api.routes.unsubscribe import router as unsubscribe_router
api_router.include_router(unsubscribe_router, tags=["unsubscribe"])

from app.api.routes.analytics import router as analytics_router
api_router.include_router(analytics_router, tags=["delivery analytics"])

from app.api.routes.automations import router as automations_router
api_router.include_router(automations_router, tags=["marketing automations"])

from app.api.routes.intelligence import router as intelligence_router
api_router.include_router(intelligence_router)

from app.api.routes.reports import router as reports_router
api_router.include_router(reports_router)

from app.api.routes.auth import router as auth_router
api_router.include_router(auth_router, tags=["authentication"])

from app.api.routes.templates import router as templates_router
from app.api.routes.dashboard import router as dashboard_router
api_router.include_router(templates_router, tags=["templates"])
api_router.include_router(dashboard_router, tags=["dashboard"])

from app.api.routes.settings import router as settings_router
api_router.include_router(settings_router, tags=["settings"])
