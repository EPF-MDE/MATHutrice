import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_llm_routes import LLM_ROUTES, NOTION

FEEDBACK = "/session/feedback"
COMPETENCE = {"code": "tr01", "nom": "Cosinus", "niveau": "basique"}
SECOND_FEEDBACK = {
    **LLM_ROUTES[FEEDBACK],
    "attempt": 2,
    "notion_key": NOTION,
    "competence": COMPETENCE,
}
WAITS = [(path, body, 1) for path, body in LLM_ROUTES.items()]
WAITS += [
    (FEEDBACK, SECOND_FEEDBACK, 2),
    ("/session/evaluation", LLM_ROUTES["/session/evaluation"], 3),
]


@pytest.fixture
def pool():
    with ThreadPoolExecutor(60) as pool:
        yield pool


def wait_for(condition):
    for _ in range(500):
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("never happened")


def hang_from(llm_stub, call):
    llm_stub.mode_of_call = lambda number: "hang" if number >= call else "normal"


@pytest.mark.parametrize("path, body, call", WAITS)
def test_while_the_llm_answers_one_user_the_pages_answer_another(
    sign_in, llm_stub, engine, pool, path, body, call
):
    alice, bob = sign_in("alice@epf.fr"), sign_in("bob@epf.fr")
    hang_from(llm_stub, call)
    waiting = pool.submit(alice.post, path, json=body)
    wait_for(lambda: llm_stub.calls == call)

    try:
        page = bob.get("/", timeout=1)
        wait_for(lambda: engine.pool.checkedout() == 0)
    finally:
        llm_stub.released.set()

    assert page.status_code == 200
    assert waiting.result().status_code == 200


def test_the_whole_app_never_exceeds_its_limit_of_parallel_llm_calls(
    sign_in, llm_stub, pool, monkeypatch
):
    from mathutrice import settings

    monkeypatch.setattr(settings, "LLM_MAX_PARALLEL_CALLS", 3)
    llm_stub.delay = 0.05
    alice = sign_in("alice@epf.fr")

    waiting = [
        pool.submit(alice.post, path, json=body)
        for path, body in LLM_ROUTES.items()
        for _ in range(3)
    ]

    assert {response.result().status_code for response in waiting} == {200}
    assert llm_stub.most_running == 3


def test_a_chat_does_not_wait_for_the_tests_asked_before_it(
    sign_in, llm_stub, pool, monkeypatch
):
    from mathutrice import settings

    monkeypatch.setattr(settings, "LLM_MAX_PARALLEL_CALLS", 1)
    llm_stub.delay = 0.1
    alice, bob = sign_in("alice@epf.fr"), sign_in("bob@epf.fr")
    body = {"notion_key": NOTION, "n_questions": 20}
    test = pool.submit(alice.post, "/session/evaluation", json=body)
    wait_for(lambda: llm_stub.calls >= 1)

    start = time.monotonic()
    answer = bob.post("/chat/stream", json={"message": "bonjour"})

    assert answer.text.startswith("data: réponse\n\n")
    assert time.monotonic() - start < 0.6
    assert not test.done()
    assert len(test.result().json()["questions"]) > 5


@pytest.mark.parametrize("path", ["/chat/stream", "/session/evaluate_qro"])
def test_many_waiting_requests_leave_the_pages_their_threads(
    sign_in, llm_stub, pool, monkeypatch, path
):
    from mathutrice import settings

    monkeypatch.setattr(settings, "LLM_MAX_PARALLEL_CALLS", 1)
    llm_stub.mode = "hang"
    alice, bob = sign_in("alice@epf.fr"), sign_in("bob@epf.fr")
    waiting = [pool.submit(alice.post, path, json=LLM_ROUTES[path]) for _ in range(50)]
    wait_for(lambda: llm_stub.calls >= 1)
    time.sleep(0.5)

    try:
        assert bob.get("/", timeout=1).status_code == 200
    finally:
        llm_stub.released.set()

    assert {response.result().status_code for response in waiting} == {200}


def test_a_closed_chat_gives_its_place_back(sign_in, llm_stub, monkeypatch):
    from mathutrice import settings

    monkeypatch.setattr(settings, "LLM_MAX_PARALLEL_CALLS", 1)
    alice = sign_in("alice@epf.fr")

    for _ in range(3):
        with alice.stream("POST", "/chat/stream", json={"message": "bonjour"}):
            pass

    answer = alice.post("/chat/stream", json={"message": "bonjour"}, timeout=5)

    assert answer.text.startswith("data: réponse\n\n")
