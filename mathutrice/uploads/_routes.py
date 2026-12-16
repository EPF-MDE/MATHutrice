import os
import re
import shutil
from datetime import datetime
from typing import List as TList

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse

from mathutrice import settings
from mathutrice.auth import get_current_user

router = APIRouter()

os.makedirs(settings.UPLOAD_DIR, exist_ok=True)


def _stored_name(text):
    return re.sub(r"[/\\]", "_", text)


@router.post("/upload/pdf")
async def upload_pdf(
    request: Request,
    files: TList[UploadFile] = File(...),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(
            status_code=401,
            content={"detail": "Non connecté"},
        )

    if user.get("role") not in ("Teacher", "Admin"):
        return JSONResponse(
            status_code=403,
            content={"detail": "Accès refusé"},
        )

    email_prefix = user["email"].replace("@", "_at_")

    saved = []

    for file in files:
        if file.content_type != "application/pdf":
            continue

        filename = _stored_name(f"{email_prefix}__{file.filename}")
        dest = os.path.join(settings.UPLOAD_DIR, filename)

        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)

        saved.append(file.filename)

    return {
        "ok": True,
        "message": f"{len(saved)} fichier(s) uploadé(s).",
        "files": saved,
    }


@router.get("/upload/list")
async def list_pdfs(request: Request):
    user = get_current_user(request)

    if not user:
        return JSONResponse(
            status_code=401,
            content={"detail": "Non connecté"},
        )

    if user.get("role") not in ("Teacher", "Admin"):
        return JSONResponse(
            status_code=403,
            content={"detail": "Accès refusé"},
        )

    email_prefix = _stored_name(user["email"].replace("@", "_at_"))

    files = []

    for filename in os.listdir(settings.UPLOAD_DIR):
        if not filename.endswith(".pdf"):
            continue

        if user.get("role") == "Teacher" and not filename.startswith(email_prefix):
            continue

        path = os.path.join(settings.UPLOAD_DIR, filename)
        stat = os.stat(path)

        parts = filename.split("__", 1)

        display_name = parts[1] if len(parts) == 2 else filename
        uploader = parts[0].replace("_at_", "@") if len(parts) == 2 else "unknown"

        files.append(
            {
                "name": display_name,
                "uploader": uploader,
                "size": f"{stat.st_size / (1024 * 1024):.1f} MB",
                "date": datetime.fromtimestamp(stat.st_mtime).strftime(
                    "%d/%m/%Y %H:%M"
                ),
            }
        )

    files.sort(
        key=lambda x: x["date"],
        reverse=True,
    )

    return {
        "ok": True,
        "files": files,
    }
