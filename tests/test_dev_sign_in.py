import json
import os
import re
import subprocess
import sys
from base64 import b64decode
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlmodel import select

ROOT = Path(__file__).resolve().parent.parent
KEY = "test-dev-key"
LONG_AGO = datetime(2026, 1, 1)


@pytest.fixture
def key_set(browser, monkeypatch):
    from mathutrice import settings
    from mathutrice.templating import templates

    monkeypatch.setattr(settings, "DEV_LOGIN_KEY", KEY)
    monkeypatch.setitem(templates.env.globals, "dev_login_key_set", True)


@pytest.fixture
def add_user(db):
    from mathutrice import models

    def add(email, name="Alice Martin", role="Student"):
        db.add(
            models.User(
                sso_id=uuid4(),
                created_at=LONG_AGO,
                last_active=LONG_AGO,
                role=role,
                email=email,
                name=name,
            )
        )
        db.commit()

    return add


def sign_in(browser, email="alice@epf.fr", **fields):
    return browser.post("/dev/login", data={"email": email, **fields})


def stored_users(db):
    from mathutrice import models

    db.expire_all()
    return db.exec(select(models.User)).all()


def stored_progressions(db):
    from mathutrice import models

    db.expire_all()
    return db.exec(select(models.Progression)).all()


def session_of(response):
    from mathutrice import settings

    signed = TimestampSigner(settings.SESSION_SECRET).unsign(
        response.cookies["session"]
    )
    return json.loads(b64decode(signed))


def headings(page):
    return re.findall(r"<h2>(.*?)</h2>", page)


def test_the_page_shows_the_three_roles_even_without_any_user(browser):
    response = browser.get("/dev/login")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert headings(response.text) == [
        "Student (0)",
        "Teacher (0)",
        "Admin (0)",
        "Autre utilisateur",
    ]


def test_the_page_groups_the_users_by_role_and_counts_them(browser, add_user):
    add_user("a@epf.fr")
    add_user("b@epf.fr")
    add_user("c@epf.fr", role="Teacher")
    add_user("d@epf.fr", role="Ghost")

    assert headings(browser.get("/dev/login").text) == [
        "Student (2)",
        "Teacher (1)",
        "Admin (0)",
        "Ghost (1)",
        "Autre utilisateur",
    ]


def test_users_active_at_the_same_time_are_ordered_by_name_then_email(browser, add_user):
    add_user("1@epf.fr", name="Zoe")
    add_user("3@epf.fr", name="Bob")
    add_user("2@epf.fr", name="Bob")

    page = browser.get("/dev/login").text

    assert re.findall(r'name="email" value="(.*?)"', page) == [
        "2@epf.fr",
        "3@epf.fr",
        "1@epf.fr",
    ]


def listed(browser, **query):
    page = browser.get("/dev/login", params=query).text
    return re.findall(r'name="email" value="(.*?)"', page)


@pytest.fixture
def a_thousand_students(db):
    from mathutrice import models

    db.add_all(
        models.User(
            sso_id=uuid4(),
            created_at=LONG_AGO,
            last_active=LONG_AGO + timedelta(minutes=n),
            role="Student",
            email=f"eleve{n:04}@epfedu.fr",
            name=f"Eleve {(n * 7) % 1000:04}",
        )
        for n in range(1000)
    )
    db.commit()


def test_a_role_lists_its_50_most_recently_active_users(
    browser, add_user, a_thousand_students
):
    add_user("prof@epf.fr", role="Teacher")

    assert listed(browser) == [
        *(f"eleve{n:04}@epfedu.fr" for n in range(999, 949, -1)),
        "prof@epf.fr",
    ]


def test_a_role_shows_its_total_and_how_many_are_listed(browser, a_thousand_students):
    page = browser.get("/dev/login").text

    assert "Student (1000)" in headings(page)
    assert "50 affichés sur 1000" in page


def test_a_search_by_email_finds_any_student(browser, a_thousand_students):
    assert listed(browser, q="eleve0003@epfedu.fr") == ["eleve0003@epfedu.fr"]
    assert listed(browser, q=" ELEVE0003 ") == ["eleve0003@epfedu.fr"]


def test_a_search_lists_50_per_role_and_keeps_the_totals(
    browser, add_user, a_thousand_students
):
    add_user("eleve09@epf.fr", role="Teacher")
    add_user("prof@epf.fr", role="Teacher")

    page = browser.get("/dev/login", params={"q": "eleve09"}).text

    assert headings(page)[:2] == ["Student (1000)", "Teacher (2)"]
    assert "50 affichés sur 100" in page
    assert len(listed(browser, q="eleve09")) == 51


@pytest.mark.parametrize("q", ["%", "_", "personne"])
def test_a_search_is_plain_text_and_may_find_nobody(browser, add_user, q):
    add_user("alice@epf.fr")

    assert listed(browser, q=q) == []
    assert headings(browser.get("/dev/login", params={"q": q}).text)[0] == "Student (1)"


def test_an_empty_search_lists_everyone(browser, add_user):
    add_user("alice@epf.fr")

    assert listed(browser, q="  ") == ["alice@epf.fr"]


def test_a_user_who_never_signed_in_comes_last(browser, db, add_user):
    from mathutrice import models

    add_user("new@epf.fr", name="Aaron")
    user = db.exec(select(models.User)).one()
    user.last_active = None
    db.add(user)
    db.commit()
    add_user("old@epf.fr", name="Zoe")

    assert listed(browser) == ["old@epf.fr", "new@epf.fr"]


def test_the_search_stays_in_its_field_and_never_carries_the_key(browser, key_set):
    page = browser.get("/dev/login", params={"q": '"><script>'}).text
    [form] = re.findall(r'<form method="get".*?</form>', page, re.DOTALL)

    assert 'value="&#34;&gt;&lt;script&gt;"' in form
    assert "action=" not in form


def test_a_listed_user_is_signed_in_by_their_email_alone(browser, add_user):
    add_user("alice@epf.fr")

    page = browser.get("/dev/login").text
    forms = re.findall(r'<form method="post".*?</form>', page, re.DOTALL)

    assert re.findall(r'name="(.*?)"', forms[0]) == ["email"]


def test_the_page_asks_for_no_key_when_none_is_set(browser):
    assert 'name="key"' not in browser.get("/dev/login").text


def test_the_page_asks_for_the_key_when_one_is_set(browser, key_set):
    assert '<input id="key" name="key" type="password"' in browser.get("/dev/login").text


def test_the_page_says_who_is_signed_in(browser):
    assert "Connecté en tant que" not in browser.get("/dev/login").text

    sign_in(browser, name="Alice Martin", role="Teacher")

    assert (
        "Connecté en tant que Alice Martin (alice@epf.fr, Teacher)"
        in browser.get("/dev/login").text
    )


def test_the_page_has_a_warning_of_its_own_and_not_the_banner(browser):
    page = browser.get("/dev/login").text

    assert "devBanner" not in page
    assert "aucune authentification, ne jamais utiliser en production" in page


def test_a_new_address_becomes_a_student(browser, db):
    before = datetime.utcnow()

    response = sign_in(browser)

    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert "session" in response.cookies
    [user] = stored_users(db)
    assert (user.email, user.role) == ("alice@epf.fr", "Student")
    assert isinstance(user.sso_id, UUID)
    assert before <= user.created_at == user.last_active <= datetime.utcnow()


@pytest.mark.parametrize(
    "role, location", [("Student", "/"), ("Teacher", "/teacher"), ("Admin", "/teacher")]
)
def test_each_role_is_sent_to_its_page(browser, role, location):
    response = sign_in(browser, role=role)

    assert (response.status_code, response.headers["location"]) == (303, location)


@pytest.mark.parametrize("sent", ["teacher", "TEACHER", " Teacher "])
def test_a_role_is_stored_the_same_way_however_it_is_typed(browser, db, sent):
    response = sign_in(browser, role=sent)

    assert [user.role for user in stored_users(db)] == ["Teacher"]
    assert session_of(response)["user"]["role"] == "Teacher"


@pytest.mark.parametrize("fields", [{}, {"role": "   "}], ids=["none", "blank"])
def test_without_a_role_a_known_user_keeps_theirs(browser, db, add_user, fields):
    add_user("alice@epf.fr", role="Teacher")

    response = sign_in(browser, **fields)

    assert (response.status_code, response.headers["location"]) == (303, "/teacher")
    [user] = stored_users(db)
    assert user.role == "Teacher"
    assert user.created_at == LONG_AGO < user.last_active


def test_a_blank_role_makes_a_new_user_a_student(browser, db):
    assert sign_in(browser, role="   ").status_code == 303
    assert [user.role for user in stored_users(db)] == ["Student"]


def test_a_role_sent_for_a_known_user_replaces_theirs(browser, db, add_user):
    add_user("alice@epf.fr", role="Student")

    response = sign_in(browser, role="Admin")

    assert [user.role for user in stored_users(db)] == ["Admin"]
    assert session_of(response)["user"]["role"] == "Admin"


def test_the_spaces_around_an_address_are_dropped(browser, db):
    response = sign_in(browser, email=" alice@epf.fr ")

    assert [user.email for user in stored_users(db)] == ["alice@epf.fr"]
    assert session_of(response)["user"]["email"] == "alice@epf.fr"


def test_a_second_sign_in_replaces_the_first(browser):
    sign_in(browser, email="alice@epf.fr", role="Admin")

    response = sign_in(browser, email="bob@epf.fr")

    assert session_of(response) == {
        "user": {
            "email": "bob@epf.fr",
            "name": "Bob",
            "role": "Student",
            "impersonate": False,
        }
    }


def test_without_any_competence_a_sign_in_creates_no_progression(browser, db):
    assert sign_in(browser).status_code == 303
    assert stored_progressions(db) == []


def test_a_sign_in_creates_one_progression_per_competence_once(browser, db):
    from mathutrice import models

    notion_id, competence_id = uuid4(), uuid4()
    db.add(
        models.Notion(
            notion_id=notion_id,
            referentiel_key="trigonometrie",
            title="Trigonométrie",
            description="Angles",
        )
    )
    db.commit()
    db.add(
        models.Competence(
            competence_id=competence_id,
            referentiel_code="tr01",
            title="Le radian",
            level="basique",
            notion_id=notion_id,
        )
    )
    db.commit()

    sign_in(browser)
    sign_in(browser)

    [progression] = stored_progressions(db)
    [user] = stored_users(db)
    assert (progression.sso_id, progression.competence_id) == (
        user.sso_id,
        competence_id,
    )
    assert (progression.score, progression.level) == (Decimal("0.50"), "moyen")
    assert (progression.attempts_count, progression.updated_at) == (0, None)


@pytest.fixture
def assert_refused(db):
    def check(response, status):
        assert response.status_code == status
        assert "set-cookie" not in response.headers
        assert stored_users(db) == []
        assert stored_progressions(db) == []

    return check


def test_a_missing_key_is_refused(browser, key_set, assert_refused):
    assert_refused(sign_in(browser), 401)


def test_a_wrong_key_is_refused(browser, key_set, assert_refused):
    assert_refused(sign_in(browser, key="wrong"), 401)


def test_the_right_key_signs_in(browser, key_set):
    assert sign_in(browser, key=KEY).status_code == 303


def test_a_key_is_ignored_when_none_is_set(browser):
    assert sign_in(browser, key="anything").status_code == 303


def test_an_address_outside_epf_is_refused(browser, assert_refused):
    assert_refused(sign_in(browser, email="someone@gmail.com"), 403)


def test_a_blank_address_is_refused(browser, assert_refused):
    assert_refused(sign_in(browser, email="   "), 403)


def test_an_empty_address_is_refused(browser, assert_refused):
    assert_refused(sign_in(browser, email=""), 422)


def test_a_sign_in_without_an_address_is_refused(browser, assert_refused):
    assert_refused(browser.post("/dev/login", data={"role": "Admin"}), 422)


def test_the_key_is_checked_before_the_address(browser, key_set, assert_refused):
    assert_refused(sign_in(browser, email="someone@gmail.com"), 401)


def test_an_unknown_role_is_refused(browser, assert_refused):
    assert_refused(sign_in(browser, role="Wizard"), 400)


def test_the_address_is_checked_before_the_role(browser, assert_refused):
    assert_refused(sign_in(browser, email="someone@gmail.com", role="Wizard"), 403)


def test_the_session_holds_the_user_and_nothing_of_the_key(browser, key_set):
    response = sign_in(browser, name="Alice Martin", role="admin", key=KEY)

    assert session_of(response) == {
        "user": {
            "email": "alice@epf.fr",
            "name": "Alice Martin",
            "role": "Admin",
            "impersonate": False,
        }
    }


def test_a_name_sent_for_a_known_user_is_not_stored(browser, db, add_user):
    add_user("alice@epf.fr", name="Alice Martin")

    response = sign_in(browser, name="Someone Else")

    assert session_of(response)["user"]["name"] == "Someone Else"
    assert [user.name for user in stored_users(db)] == ["Alice Martin"]


def test_without_a_name_a_known_user_keeps_theirs(browser, add_user):
    add_user("alice@epf.fr", name="Alice Martin")

    assert session_of(sign_in(browser))["user"]["name"] == "Alice Martin"


@pytest.mark.parametrize(
    "email, name",
    [
        ("bob.leponge@epf.fr", "Bob Leponge"),
        ("bob_leponge@epfedu.fr", "Bob Leponge"),
        ("bob@epf.fr", "Bob"),
        ("BOB.LEPONGE@epf.fr", "Bob Leponge"),
        ("bob.leponge2@epf.fr", "Bob Leponge2"),
        ("bob2leponge@epf.fr", "Bob2Leponge"),
        ("bob.o'neil@epf.fr", "Bob O'Neil"),
    ],
)
def test_a_new_user_without_a_name_gets_one_from_their_address(
    browser, db, email, name
):
    response = sign_in(browser, email=email)

    assert session_of(response)["user"]["name"] == name
    assert [user.name for user in stored_users(db)] == [name]


def test_the_cookie_is_out_of_reach_of_scripts_and_works_over_http(browser):
    name_and_value, *attributes = sign_in(browser).headers["set-cookie"].split("; ")

    assert name_and_value.startswith("session=")
    assert {"path=/", "httponly", "samesite=lax"} <= {a.lower() for a in attributes}
    assert "secure" not in {a.lower() for a in attributes}


def test_signing_out_empties_the_session(browser):
    sign_in(browser)

    response = browser.get("/logout")

    assert (response.status_code, response.headers["location"]) == (307, "/")
    assert browser.get("/").headers["location"] == "/test_login"


def test_a_page_shows_who_is_signed_in_and_how_to_change(browser):
    sign_in(browser)

    page = browser.get("/").text

    assert 'id="devBanner"' in page
    assert "<code>alice@epf.fr</code> (<code>Student</code>)" in page
    assert "<a href=\"/dev/login\">Changer d'utilisateur</a>" in page


def test_the_banner_says_the_access_is_open_without_a_key(browser):
    sign_in(browser)

    assert "accès ouvert à tous" in browser.get("/").text


def test_the_banner_does_not_say_so_with_a_key(browser, key_set):
    sign_in(browser, key=KEY)

    page = browser.get("/").text

    assert 'id="devBanner"' in page
    assert "accès ouvert à tous" not in page


def test_the_banner_tells_a_visitor_they_are_not_signed_in(browser):
    from mathutrice.templating import templates

    banner = templates.get_template("_dev_banner.html").render(
        request=SimpleNamespace(session={})
    )

    assert "Non connecté" in banner


@pytest.mark.parametrize("path", ["/", "/teacher", f"/module?id={uuid4()}"])
def test_a_visitor_is_sent_to_the_sign_in(browser, path):
    response = browser.get(path)

    assert (response.status_code, response.headers["location"]) == (307, "/test_login")


def test_the_sign_in_is_the_dev_one(browser):
    response = browser.get("/test_login")

    assert (response.status_code, response.headers["location"]) == (307, "/dev/login")


def test_a_student_gets_the_home_page_and_not_the_teachers(browser):
    sign_in(browser, name="Alice Martin")

    home = browser.get("/")

    assert home.status_code == 200
    assert "Alice, Bienvenue !" in home.text
    assert browser.get("/teacher").headers["location"] == "/"


def test_a_teacher_gets_the_teacher_page_and_not_the_home(browser):
    sign_in(browser, role="Teacher")

    assert browser.get("/teacher").status_code == 200
    assert browser.get("/").headers["location"] == "/teacher"


def test_an_admin_gets_both_pages(browser):
    sign_in(browser, role="Admin")

    assert browser.get("/teacher").status_code == 200
    assert browser.get("/").status_code == 200


@pytest.mark.parametrize(
    "role, path", [("Student", "/"), ("Teacher", "/teacher"), ("Admin", "/teacher")]
)
def test_a_sign_in_ends_on_a_page_that_opens(app, browser, role, path):
    following = TestClient(app.app, follow_redirects=True)

    response = sign_in(following, role=role)

    assert (response.status_code, response.url.path) == (200, path)


ENTRA = {
    "CLIENT_ID": "c",
    "CLIENT_SECRET": "s",
    "TENANT_ID": "the-tenant",
    "REDIRECT_URL": "https://mathutrice.invalid/auth",
    "POST_LOGOUT_REDIRECT_URL": "https://mathutrice.invalid/test_login",
}
CONFIGURATIONS = {
    "dev": {"AUTH_MODE": "Dev"},
    "dev, blank key": {"AUTH_MODE": "DEV", "DEV_LOGIN_KEY": "   "},
    "dev, key": {"AUTH_MODE": " dev ", "DEV_LOGIN_KEY": KEY},
    "entra": {"AUTH_MODE": "entra", **ENTRA},
    "entra, key": {"AUTH_MODE": "entra", "DEV_LOGIN_KEY": KEY, **ENTRA},
}

PROBE = """
import json
import os
from base64 import b64encode
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from mathutrice import app
from mathutrice.templating import templates

app.create_db_and_tables()
user = {"email": "eleve@epfedu.fr", "name": "Eleve", "role": "Student"}
cookie = TimestampSigner(os.environ["SESSION_SECRET"]).sign(
    b64encode(json.dumps({"user": user}).encode())
).decode()
browser = TestClient(app.app, base_url="https://testserver", follow_redirects=False)
auth = None if os.environ["AUTH_MODE"] == "entra" else browser.get("/auth").status_code
sign_in = browser.post("/dev/login", data={"email": "eleve@epfedu.fr"})
browser.cookies.set("session", cookie)
home = browser.get("/")

print("PROBE " + json.dumps({
    "routes": [
        [method, route.path]
        for route in app.app.routes
        for method in getattr(route, "methods", None) or []
    ],
    "auth": auth,
    "sign_in": [sign_in.status_code, "set-cookie" in sign_in.headers],
    "home": [home.status_code, home.text],
    "logout": browser.get("/logout").headers["location"],
    "https_only": [
        m.kwargs["https_only"]
        for m in app.app.user_middleware
        if "https_only" in m.kwargs
    ],
    "globals": [
        templates.env.globals["auth_mode"],
        templates.env.globals["dev_login_key_set"],
    ],
}))
"""


@pytest.fixture(scope="module")
def started(tmp_path_factory):
    seen = {}

    def start(name):
        if name not in seen:
            database = tmp_path_factory.mktemp("started") / "test.db"
            run = subprocess.run(
                [sys.executable, "-c", PROBE],
                cwd=ROOT,
                env={
                    "PATH": os.environ["PATH"],
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHON_DOTENV_DISABLED": "1",
                    "SESSION_SECRET": "test-session-secret",
                    "DATABASE_URL": f"sqlite:///{database}",
                    "LLM_BASE_URL": "http://llm.invalid/v1",
                    "LLM_API_KEY": "k",
                    "LLM_MODEL": "m",
                    **CONFIGURATIONS[name],
                },
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
            )
            assert run.returncode == 0, run.stderr
            lines = run.stdout.splitlines()
            probe = next(x for x in lines if x.startswith("PROBE "))
            seen[name] = json.loads(probe.removeprefix("PROBE ")) | {
                "warnings": [x for x in lines if x.startswith("WARNING:")]
            }
        return seen[name]

    return start


DEV = ["dev", "dev, blank key", "dev, key"]
IN_ENTRA = ["entra", "entra, key"]


@pytest.mark.parametrize("name", DEV)
def test_dev_has_the_dev_sign_in_and_not_entras(started, name):
    seen = started(name)

    assert ["GET", "/dev/login"] in seen["routes"]
    assert ["POST", "/dev/login"] in seen["routes"]
    assert ["GET", "/auth"] not in seen["routes"]
    assert seen["auth"] == 404


@pytest.mark.parametrize("name", IN_ENTRA)
def test_entra_has_its_own_sign_in_and_not_the_dev_one(started, name):
    seen = started(name)

    assert "/dev/login" not in [path for _, path in seen["routes"]]
    assert ["GET", "/auth"] in seen["routes"]
    assert seen["sign_in"] == [404, False]


@pytest.mark.parametrize("name", ["dev", "entra"])
def test_both_modes_have_the_impersonation_routes(started, name):
    paths = [path for _, path in started(name)["routes"]]

    assert {"/impersonate/stop", "/impersonate/{email}"} <= set(paths)


@pytest.mark.parametrize(
    "name, key_status",
    [
        ("dev", "non défini"),
        ("dev, blank key", "non défini"),
        ("dev, key", "défini"),
    ],
)
def test_dev_warns_at_startup_and_says_whether_a_key_is_set(started, name, key_status):
    [warning] = started(name)["warnings"]

    assert "AUTH_MODE=dev" in warning
    assert warning.endswith(f", DEV_LOGIN_KEY {key_status}")


def test_entra_warns_that_a_key_is_ignored(started):
    assert started("entra")["warnings"] == []
    assert started("entra, key")["warnings"] == [
        "WARNING: DEV_LOGIN_KEY défini mais ignoré (AUTH_MODE=entra)"
    ]


@pytest.mark.parametrize(
    "name, status", [("dev", 303), ("dev, blank key", 303), ("dev, key", 401)]
)
def test_a_blank_key_protects_nothing(started, name, status):
    seen = started(name)

    assert seen["sign_in"][0] == status
    assert ("accès ouvert à tous" in seen["home"][1]) is (status == 303)


@pytest.mark.parametrize(
    "name, expected",
    [
        ("dev", ["dev", False]),
        ("dev, blank key", ["dev", False]),
        ("dev, key", ["dev", True]),
        ("entra", ["entra", False]),
    ],
)
def test_the_templates_know_the_mode_and_whether_a_key_is_set(started, name, expected):
    assert started(name)["globals"] == expected


def test_the_banner_is_on_the_pages_in_dev_only(started):
    for name, shown in {"dev": True, "entra": False}.items():
        status, page = started(name)["home"]

        assert status == 200
        assert ("devBanner" in page) is shown


def test_the_cookie_needs_https_in_entra_only(started):
    assert started("dev")["https_only"] == [False]
    assert started("entra")["https_only"] == [True]


def test_signing_out_of_entra_goes_through_microsoft(started):
    assert started("entra")["logout"] == (
        "https://login.microsoftonline.com/the-tenant/oauth2/v2.0/logout"
        "?post_logout_redirect_uri=https://mathutrice.invalid/test_login"
    )
