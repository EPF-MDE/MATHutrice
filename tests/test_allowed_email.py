"""Who may sign in: an address whose domain, the part after its last @, is
epf.fr or epfedu.fr whatever its case, with something before that @.

Run with: uv run pytest tests/test_allowed_email.py
"""

import pytest
from fastapi.testclient import TestClient

ACCEPTED = [
    "alice@epf.fr",
    "alice@epfedu.fr",
    "alice@EPF.FR",
    "Alice.Martin@Epf.Fr",
    "alice@EPFEDU.fr",
]

REFUSED = [
    "attacker@notepf.fr",
    "x@myepf.fr",
    "alice@epf.fr.evil.com",
    "alice@sub.epf.fr",
    "attacker@evil.com@epf.fr",
    "@epf.fr",
    "someone@gmail.com",
    "",
    None,
]


@pytest.fixture
def is_allowed_email(app):
    from mathutrice.auth import is_allowed_email

    return is_allowed_email


@pytest.mark.parametrize("email", ACCEPTED)
def test_an_epf_address_is_allowed_whatever_the_case_of_its_domain(
    is_allowed_email, email
):
    assert is_allowed_email(email) is True


@pytest.mark.parametrize("email", REFUSED)
def test_any_other_address_is_refused(is_allowed_email, email):
    assert is_allowed_email(email) is False


def test_an_upper_case_domain_signs_in(app):
    browser = TestClient(app.app, follow_redirects=False)

    response = browser.post("/dev/login", data={"email": "alice@EPF.FR"})

    assert response.status_code == 303


def test_a_malformed_address_gets_the_same_refusal_as_before(app):
    browser = TestClient(app.app, follow_redirects=False)

    response = browser.post("/dev/login", data={"email": "attacker@evil.com@epf.fr"})

    assert response.status_code == 403
    assert "Adresse EPF obligatoire" in response.text
