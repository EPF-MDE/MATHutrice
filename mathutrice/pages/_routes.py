import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import select

from mathutrice import models
from mathutrice.auth import get_current_user
from mathutrice.database import Session, get_session
from mathutrice.templating import templates

router = APIRouter()


# ------------------------------------------------------------------
# TEACHER PAGE
# ------------------------------------------------------------------


@router.get("/teacher", response_class=HTMLResponse)
async def teacher_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") not in ("Teacher", "Admin"):
        return RedirectResponse("/")

    return templates.TemplateResponse(
        "upload.html",
        {"request": request},
    )


# ------------------------------------------------------------------
# HOME
# ------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def home_page(
    request: Request,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    notions = session.exec(select(models.Notion.notion_id, models.Notion.title)).all()

    return templates.TemplateResponse(
        "home.html",
        {
            "request": request,
            "notions": notions,
            "name": user.get("name").split(" ")[0],
        },
    )


# ------------------------------------------------------------------
# MODULE PAGE
# ------------------------------------------------------------------

@router.get("/module", response_class=HTMLResponse)
async def module_page(
    request: Request,
    id: str,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    try:
        notion_uuid = uuid.UUID(id)
    except ValueError:
        return HTMLResponse(
            "<h2>Identifiant de module invalide</h2>",
            status_code=400,
        )

    notion = session.exec(
        select(models.Notion).where(models.Notion.notion_id == notion_uuid)
    ).first()

    if not notion:
        return HTMLResponse(
            "<h2>Module introuvable</h2>",
            status_code=404,
        )

    return templates.TemplateResponse(
        "module.html",
        {
            "request": request,
            "notion": notion,
            "module_id": str(notion.notion_id),
            "notion_key": notion.referentiel_key,
        },
    )

# ------------------------------------------------------------------
# QCM PAGE
# ------------------------------------------------------------------


@router.get("/qcm", response_class=HTMLResponse)
async def qcm_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    return templates.TemplateResponse(
        "qcm.html",
        {"request": request},
    )
