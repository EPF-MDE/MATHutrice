import os

from fastapi.templating import Jinja2Templates

from mathutrice import settings

templates = Jinja2Templates(
    directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
)
templates.env.globals["auth_mode"] = settings.AUTH_MODE
templates.env.globals["dev_login_key_set"] = bool(settings.DEV_LOGIN_KEY)
