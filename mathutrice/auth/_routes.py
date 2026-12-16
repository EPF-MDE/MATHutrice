import hmac
import json
import uuid
from datetime import datetime
from html import escape
from typing import Optional
from urllib.parse import unquote

import msal
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import func, select

from mathutrice import models, settings
from mathutrice.database import Session, get_session
from mathutrice.fonctions_python.session_generator import init_progressions_for_user
from mathutrice.templating import templates

router = APIRouter()


SCOPE = ["User.Read"]
AUTHORITY = f"https://login.microsoftonline.com/{settings.TENANT_ID}"


def get_msal_app():
    return msal.ConfidentialClientApplication(
        settings.CLIENT_ID,
        authority=AUTHORITY,
        client_credential=settings.CLIENT_SECRET,
    )


def get_current_user(request: Request):
    return request.session.get("user")


ALLOWED_EMAIL_DOMAINS = {"epf.fr", "epfedu.fr"}


def is_allowed_email(email: Optional[str]) -> bool:
    local_part, at, domain = (email or "").rpartition("@")
    return bool(at and local_part) and "@" not in local_part and (
        domain.lower() in ALLOWED_EMAIL_DOMAINS
    )


def sign_in(
    request: Request,
    session: Session,
    email: str,
    name: str,
    role: Optional[str] = None,
) -> str:
    now = datetime.utcnow()

    user = session.exec(
        select(models.User).where(models.User.email == email)
    ).first()

    if user:
        user.last_active = now
        if role:
            user.role = role

    else:
        user = models.User(
            sso_id=uuid.uuid4(),
            name=name,
            email=email,
            role=role or "Student",
            created_at=now,
            last_active=now,
        )

    session.add(user)
    session.commit()

    init_progressions_for_user(user.sso_id, session)

    request.session["user"] = {
        "email": email,
        "name": name,
        "role": user.role,
        "impersonate": False,
    }

    if user.role in ("Teacher", "Admin"):
        return "/teacher"

    return "/"


@router.get("/test_login")
async def login(request: Request):
    if settings.AUTH_MODE == "dev":
        return RedirectResponse("/dev/login")

    msal_app = get_msal_app()

    state = str(uuid.uuid4())
    request.session["oauth_state"] = state

    auth_url = msal_app.get_authorization_request_url(
        scopes=SCOPE,
        redirect_uri=settings.REDIRECT_URL,
        state=state,
    )

    return RedirectResponse(auth_url)


DEV_ROLES = {"student": "Student", "teacher": "Teacher", "admin": "Admin"}


def name_from_email(email: str) -> str:
    local_part = email.split("@")[0]
    return local_part.replace(".", " ").replace("_", " ").title()


DEV_USERS_PER_ROLE = 50


def dev_login_users(session: Session, search: str) -> list[dict]:
    totals = dict.fromkeys(DEV_ROLES.values(), 0) | dict(
        session.exec(
            select(models.User.role, func.count())
            .group_by(models.User.role)
            .order_by(models.User.role)
        ).all()
    )
    groups = []

    for role, total in totals.items():
        matching = select(models.User).where(
            models.User.role == role,
            models.User.email.icontains(search, autoescape=True),
        )
        users = session.exec(
            matching.order_by(
                models.User.last_active.desc().nulls_last(),
                models.User.name,
                models.User.email,
            ).limit(DEV_USERS_PER_ROLE)
        ).all()
        found = session.exec(
            select(func.count()).select_from(matching.subquery())
        ).one()
        groups.append({"role": role, "total": total, "found": found, "users": users})

    return groups


async def dev_login_page(
    request: Request,
    q: str = "",
    session: Session = Depends(get_session, scope="function"),
):
    search = q.strip()

    return templates.TemplateResponse(
        "dev_login.html",
        {
            "request": request,
            "groups": dev_login_users(session, search),
            "search": search,
            "roles": list(DEV_ROLES.values()),
            "current_user": get_current_user(request),
            "key_required": bool(settings.DEV_LOGIN_KEY),
        },
    )


async def dev_login(
    request: Request,
    email: str = Form(...),
    name: Optional[str] = Form(None),
    role: Optional[str] = Form(None),
    key: Optional[str] = Form(None),
    session: Session = Depends(get_session, scope="function"),
):
    if settings.DEV_LOGIN_KEY and not hmac.compare_digest(
        (key or "").encode(), settings.DEV_LOGIN_KEY.encode()
    ):
        return HTMLResponse(
            "<h2>🔒 Clé invalide</h2><p>Clé de connexion requise.</p>",
            status_code=401,
        )

    email = email.strip()

    if not is_allowed_email(email):
        return HTMLResponse(
            """
            <h2>⛔ Accès refusé</h2>
            <p>Adresse EPF obligatoire.</p>
            """,
            status_code=403,
        )

    role = (role or "").strip()

    if role:
        role = DEV_ROLES.get(role.lower())

        if not role:
            return HTMLResponse(
                "<h2>❌ Rôle invalide</h2><p>Student, Teacher ou Admin.</p>",
                status_code=400,
            )

    name = name.strip() if name else ""

    if not name:
        user = session.exec(
            select(models.User).where(models.User.email == email)
        ).first()
        name = user.name if user else name_from_email(email)

    redirect_path = sign_in(request, session, email, name, role)

    return RedirectResponse(redirect_path, status_code=303)


if settings.AUTH_MODE == "dev":
    router.get("/dev/login", response_class=HTMLResponse)(dev_login_page)
    router.post("/dev/login")(dev_login)


def take_oauth_state(request: Request, received: Optional[str]) -> bool:
    expected = request.session.pop("oauth_state", None)

    return bool(expected and received) and hmac.compare_digest(
        received.encode(), expected.encode()
    )


async def auth_callback(
    request: Request,
    code: str = None,
    state: str = None,
    error: str = None,
    session: Session = Depends(get_session, scope="function"),
):
    if not take_oauth_state(request, state):
        return HTMLResponse(
            """
            <h2>❌ Connexion expirée ou invalide</h2>
            <p><a href="/test_login">Recommencer la connexion</a></p>
            """,
            status_code=400,
        )

    if error:
        return HTMLResponse(
            f"<h2>❌ Erreur Azure</h2><pre>{escape(error)}</pre>",
            status_code=400,
        )

    msal_app = get_msal_app()

    result = msal_app.acquire_token_by_authorization_code(
        code,
        scopes=SCOPE,
        redirect_uri=settings.REDIRECT_URL,
    )

    if "error" in result:
        return HTMLResponse(
            f"""
            <h2>❌ Erreur token</h2>
            <pre>{escape(json.dumps(result, indent=2))}</pre>
            """,
            status_code=400,
        )

    claims = result.get("id_token_claims", {})
    email = claims.get("email") or claims.get("preferred_username")

    if not is_allowed_email(email):
        return HTMLResponse(
            """
            <h2>⛔ Accès refusé</h2>
            <p>Adresse EPF obligatoire.</p>
            """,
            status_code=403,
        )

    name = claims.get("name", "Unknown User")

    redirect_path = sign_in(request, session, email, name)

    return RedirectResponse(redirect_path, status_code=302)


if settings.AUTH_MODE == "entra":
    router.get("/auth")(auth_callback)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()

    if settings.AUTH_MODE == "dev":
        return RedirectResponse("/")

    logout_url = (
        f"https://login.microsoftonline.com/"
        f"{settings.TENANT_ID}/oauth2/v2.0/logout"
        f"?post_logout_redirect_uri="
        f"{settings.POST_LOGOUT_REDIRECT_URL}"
    )

    return RedirectResponse(logout_url)


@router.get("/impersonate/stop")
async def stop_impersonate(request: Request):
    current_user = get_current_user(request)

    if not current_user:
        return RedirectResponse("/test_login")

    if not current_user.get("impersonate"):
        return RedirectResponse("/")

    admin_email = current_user.get("real_admin")

    request.session["user"] = {
        "email": admin_email,
        "name": admin_email,
        "role": "Admin",
        "impersonate": False,
    }

    return RedirectResponse("/teacher")


@router.get("/impersonate/{email}")
async def impersonate(
    request: Request,
    email: str,
    session: Session = Depends(get_session, scope="function"),
):
    current_user = get_current_user(request)

    if not current_user or current_user.get("role") != "Admin":
        return HTMLResponse(
            "<h2>⛔ Accès refusé</h2>",
            status_code=403,
        )

    email = unquote(email)

    target = session.exec(select(models.User).where(models.User.email == email)).first()

    target_role = target.role if target else "Student"

    request.session["user"] = {
        "email": email,
        "name": target.name if target else email,
        "role": target_role,
        "impersonate": True,
        "real_admin": current_user["email"],
    }

    if target_role in ("Teacher", "Admin"):
        return RedirectResponse("/teacher", status_code=302)

    return RedirectResponse("/", status_code=302)
