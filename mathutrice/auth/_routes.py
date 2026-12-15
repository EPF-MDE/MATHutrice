import hmac
import json
import uuid
from datetime import datetime
from typing import Optional
from urllib.parse import unquote

import msal
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import select

from mathutrice import models, settings
from mathutrice.database import Session, get_session
from mathutrice.fonctions_python.session_generator import init_progressions_for_user
from mathutrice.templating import templates

router = APIRouter()


# ------------------------------------------------------------------
# Azure AD configuration
# ------------------------------------------------------------------


SCOPE = ["User.Read"]
AUTHORITY = f"https://login.microsoftonline.com/{settings.TENANT_ID}"


# ------------------------------------------------------------------
# MSAL helper
# ------------------------------------------------------------------


def get_msal_app():
    return msal.ConfidentialClientApplication(
        settings.CLIENT_ID,
        authority=AUTHORITY,
        client_credential=settings.CLIENT_SECRET,
    )


# ------------------------------------------------------------------
# Session helper
# ------------------------------------------------------------------


def get_current_user(request: Request):
    return request.session.get("user")


# ------------------------------------------------------------------
# Sign-in helpers
# ------------------------------------------------------------------


ALLOWED_EMAIL_DOMAINS = {"epf.fr", "epfedu.fr"}


def is_allowed_email(email: Optional[str]) -> bool:
    """An address is allowed when its domain, the part after its last @, is
    one of EPF's whatever its case, and something comes before that @. Only
    the comparison ignores case: the address is stored as given."""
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


# ------------------------------------------------------------------
# LOGIN
# ------------------------------------------------------------------


@router.get("/test_login")
async def login(request: Request):
    if settings.AUTH_MODE == "dev":
        return RedirectResponse("/dev/login")

    msal_app = get_msal_app()

    #state en prod à activer dans /auth en prod
    state = str(uuid.uuid4())
    request.session["oauth_state"] = state

    print("STATE CREATED =", state)
    print("SESSION AFTER LOGIN =", dict(request.session))

    auth_url = msal_app.get_authorization_request_url(
        scopes=SCOPE,
        redirect_uri=settings.REDIRECT_URL,
        state=state,
    )

    return RedirectResponse(auth_url)


# ------------------------------------------------------------------
# DEV LOGIN (AUTH_MODE=dev)
# ------------------------------------------------------------------


DEV_ROLES = {"student": "Student", "teacher": "Teacher", "admin": "Admin"}


def name_from_email(email: str) -> str:
    local_part = email.split("@")[0]
    return local_part.replace(".", " ").replace("_", " ").title()


async def dev_login_page(
    request: Request,
    session: Session = Depends(get_session),
):
    users = session.exec(
        select(models.User).order_by(models.User.name, models.User.email)
    ).all()

    users_by_role = {role: [] for role in DEV_ROLES.values()}

    for user in users:
        users_by_role.setdefault(user.role, []).append(user)

    return templates.TemplateResponse(
        "dev_login.html",
        {
            "request": request,
            "users_by_role": users_by_role,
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
    session: Session = Depends(get_session),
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


# ------------------------------------------------------------------
# AUTH CALLBACK
# ------------------------------------------------------------------


async def auth_callback(
    request: Request,
    code: str = None,
    state: str = None,
    error: str = None,
    session: Session = Depends(get_session),
):
    if error:
        return HTMLResponse(
            f"<h2>❌ Erreur Azure</h2><pre>{error}</pre>",
            status_code=400,
        )

    # Vérification OAuth state désactivée temporairement en préprod
# À réactiver plus tard avec un state signé ou une session stable.
    # saved_state = request.session.get("oauth_state")

    # print("STATE URL =", state)
    # print("STATE SESSION =", saved_state)
    # print("SESSION CONTENT =", dict(request.session))

    # if not state or state != saved_state:
    #     return HTMLResponse("<h2>❌ Invalid OAuth state</h2>", status_code=400)

    # request.session.pop("oauth_state", None)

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
            <pre>{json.dumps(result, indent=2)}</pre>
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


# ------------------------------------------------------------------
# LOGOUT
# ------------------------------------------------------------------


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


# ------------------------------------------------------------------
# STOP IMPERSONATE
# ------------------------------------------------------------------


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


# ------------------------------------------------------------------
# IMPERSONATE
# ------------------------------------------------------------------


@router.get("/impersonate/{email}")
async def impersonate(
    request: Request,
    email: str,
    session: Session = Depends(get_session),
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
