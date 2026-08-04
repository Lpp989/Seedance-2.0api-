from fastapi import APIRouter
from . import config, pages

page_router = APIRouter()
business_router = APIRouter()
router = APIRouter()

page_router.include_router(pages.router)
business_router.include_router(config.router)
router.include_router(page_router)
router.include_router(business_router)
