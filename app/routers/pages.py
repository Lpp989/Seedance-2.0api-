from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()
templates = Jinja2Templates(directory="app/template")

LEGAL_PAGES = {
    "terms": ("服务条款", "terms"),
    "privacy": ("隐私政策", "privacy"),
    "content": ("内容规则", "content"),
    "data-deletion": ("用户数据删除说明", "data-deletion"),
}

SUPPORT_PAGES = {
    "help": ("使用指南", "user-guide"),
    "faq": ("常见问题", "faq"),
}

@router.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """返回主页面"""
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "storage_bucket": request.app.state.settings.STORAGE_BUCKET,
            "thumbnail_bucket": request.app.state.settings.THUMBNAIL_BUCKET,
            "third_party_hosting_enabled": (
                request.app.state.settings.TEMPFILE_ENABLED
                or request.app.state.settings.IMGBB_ENABLED
            ),
        }
    )


@router.get("/login", response_class=HTMLResponse)
async def login(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="pages/login_view.html",
        context={"registration_enabled": request.app.state.settings.REGISTRATION_ENABLED},
    )


@router.get("/legal/{document}", response_class=HTMLResponse)
async def legal_document(request: Request, document: str):
    page = LEGAL_PAGES.get(document)
    if page is None:
        return HTMLResponse("Not Found", status_code=404)
    title, template_name = page
    return templates.TemplateResponse(
        request=request,
        name=f"legal/{template_name}.html",
        context={"title": title},
    )


def _support_response(request: Request, document: str):
    title, template_name = SUPPORT_PAGES[document]
    return templates.TemplateResponse(
        request=request,
        name=f"support/{template_name}.html",
        context={"title": title},
    )


@router.get("/help", response_class=HTMLResponse)
async def help_document(request: Request):
    return _support_response(request, "help")


@router.get("/faq", response_class=HTMLResponse)
async def faq_document(request: Request):
    return _support_response(request, "faq")
