from types import SimpleNamespace

import pytest

NOTION = "trigonometrie"
QUESTION = {
    "question": "Que vaut cos(0) ?",
    "correct_answer": "1",
    "user_answer": "l'unité",
}
LLM_ROUTES = {
    "/chat/stream": {"message": "bonjour"},
    "/session/positioning": {"notion_key": NOTION},
    "/session/next": {"notion_key": NOTION},
    "/session/next_targeted": {"notion_key": NOTION, "competence_code": "tr01"},
    "/session/evaluation": {"notion_key": NOTION, "n_questions": 5},
    "/session/evaluate_qro": QUESTION,
    "/session/feedback": {
        **QUESTION,
        "attempt": 1,
        "competence": {},
        "notion_nom": "Trigonométrie",
        "question_type": "qro",
    },
}
ANY_BODY = {k: v for body in LLM_ROUTES.values() for k, v in body.items()}


@pytest.fixture
def llm(app, monkeypatch):
    from mathutrice.llm_client import client

    received = []

    def create(messages, stream=False, **options):
        received.append(messages)
        part = SimpleNamespace(content="réponse")
        answer = SimpleNamespace(choices=[SimpleNamespace(delta=part, message=part)])
        return [answer] if stream else answer

    monkeypatch.setattr(client.chat.completions, "create", create)
    return received


@pytest.fixture
def seeded(db):
    from mathutrice.seed import seed_missing

    seed_missing(db.get_bind(), demo_accounts=False)


@pytest.mark.parametrize("path", LLM_ROUTES)
def test_signed_out_a_route_that_calls_the_llm_answers_401(browser, seeded, llm, path):
    response = browser.post(path, json=LLM_ROUTES[path])

    assert response.status_code == 401
    assert llm == []


@pytest.mark.parametrize("path", LLM_ROUTES)
def test_signed_in_the_same_request_reaches_the_llm(browser, seeded, llm, path):
    browser.post("/dev/login", data={"email": "alice@epf.fr"})

    browser.post(path, json=LLM_ROUTES[path])

    assert llm != []


def test_signed_out_no_route_at_all_reaches_the_llm(app, browser, seeded, llm):
    reached = []

    for route in app.app.routes:
        for method in getattr(route, "methods", None) or []:
            browser.cookies.clear()
            browser.request(method, route.path, json=ANY_BODY)
            if llm:
                reached.append(route.path)
                llm.clear()

    assert reached == []


@pytest.mark.parametrize("path", ["/chat/complete", "/chat/reset"])
def test_the_chat_routes_without_a_sign_in_are_gone(browser, path):
    assert browser.post(path, json={"message": "bonjour"}).status_code == 404


def test_the_chat_page_opens_and_its_chat_answers(browser, seeded, llm):
    browser.post("/dev/login", data={"email": "alice@epf.fr"})

    page = browser.get("/chat")
    answer = browser.post("/chat/stream", json={"message": "bonjour"})

    assert page.status_code == 200
    assert "/chat/stream" in page.text
    assert answer.status_code == 200
    assert answer.text.startswith("data: réponse\n\n")
    assert llm[0][-1] == {"role": "user", "content": "bonjour"}
