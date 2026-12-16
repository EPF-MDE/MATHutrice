import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_llm_routes import LLM_ROUTES
from test_other_users_are_not_blocked import FEEDBACK, SECOND_FEEDBACK, wait_for

EVALUATION = "/session/evaluation"
TESTS = [EVALUATION, "/session/positioning"]
TOO_LONG = 8


@pytest.fixture
def limits(monkeypatch):
    from mathutrice import settings

    def set_limits(call=30, request=30, places=16):
        monkeypatch.setattr(settings, "LLM_CALL_TIMEOUT", call, raising=False)
        monkeypatch.setattr(settings, "LLM_REQUEST_DEADLINE", request, raising=False)
        monkeypatch.setattr(settings, "LLM_MAX_PARALLEL_CALLS", places)

    return set_limits


@pytest.fixture
def alice(sign_in):
    return sign_in("alice@epf.fr")


def ask(browser, path, body=None):
    start = time.monotonic()
    response = browser.post(path, json=body or LLM_ROUTES[path], timeout=TOO_LONG)
    return response, time.monotonic() - start


def fail_first(llm_stub, mode, calls=1):
    llm_stub.mode_of_call = lambda number: mode if number <= calls else "normal"


def assert_the_page_gets_an_error(response):
    assert response.status_code == 503
    assert response.json()["ok"] is False
    assert response.json()["error"].startswith("Aucune question")


@pytest.mark.parametrize("path", TESTS)
@pytest.mark.parametrize("mode", ["hang", "trickle"])
def test_a_test_ends_at_its_deadline_when_the_llm_never_finishes(
    alice, llm_stub, limits, path, mode
):
    limits(request=1.5)
    llm_stub.mode = mode

    response, seconds = ask(alice, path)

    assert_the_page_gets_an_error(response)
    assert 1.4 < seconds < 4


@pytest.mark.parametrize("path", TESTS)
def test_a_test_holds_the_questions_ready_at_its_deadline(
    alice, llm_stub, limits, path
):
    limits(request=2)
    llm_stub.mode_of_call = lambda number: "normal" if number <= 2 else "hang"

    response, _ = ask(alice, path)

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert len(response.json()["questions"]) == 2


@pytest.mark.parametrize("mode", ["hang", "trickle"])
def test_one_call_too_long_costs_one_question_and_is_not_retried(
    alice, llm_stub, limits, mode
):
    limits(call=0.5)
    complete_test, _ = ask(alice, EVALUATION)
    calls = llm_stub.calls
    llm_stub.mode_of_call = lambda number: mode if number == calls + 1 else "normal"

    response, _ = ask(alice, EVALUATION)

    assert response.status_code == 200
    assert 0 < len(response.json()["questions"]) <= len(
        complete_test.json()["questions"]
    )
    assert llm_stub.calls == 2 * calls


@pytest.mark.parametrize("path", TESTS)
def test_without_budget_a_test_answers_at_once_and_the_log_says_why(
    alice, llm_stub, limits, caplog, path
):
    limits()
    llm_stub.mode = "402"

    response, seconds = ask(alice, path)

    assert_the_page_gets_an_error(response)
    assert seconds < 4
    assert "402" in caplog.text


@pytest.mark.parametrize("mode", ["429", "503"])
def test_a_call_refused_once_costs_no_question(alice, llm_stub, limits, mode):
    limits()
    llm_stub.retry_after = 0
    fail_first(llm_stub, mode)

    response, _ = ask(alice, EVALUATION)

    assert response.status_code == 200
    assert llm_stub.calls == 1 + 5


def test_a_wait_asked_by_the_llm_past_the_deadline_is_not_waited(
    alice, llm_stub, limits
):
    limits(request=5)
    llm_stub.mode = "429"
    llm_stub.retry_after = 6

    response, seconds = ask(alice, EVALUATION)

    assert_the_page_gets_an_error(response)
    assert seconds < 3


def test_a_refused_call_leaves_its_place_while_it_waits(
    sign_in, alice, llm_stub, limits
):
    limits(places=1)
    llm_stub.retry_after = 3
    fail_first(llm_stub, "429")
    bob = sign_in("bob@epf.fr")

    with ThreadPoolExecutor(1) as pool:
        test = pool.submit(ask, alice, EVALUATION)
        wait_for(lambda: llm_stub.calls == 1)
        answer, seconds = ask(bob, "/chat/stream")
        _, test_seconds = test.result()

    assert answer.text.startswith("data: réponse\n\n")
    assert seconds < 2
    assert test_seconds > 3


def test_a_test_that_never_gets_a_place_ends_too_and_the_queue_survives(
    sign_in, alice, llm_stub, limits
):
    limits(request=1.5, places=1)
    llm_stub.mode = "hang"
    bob = sign_in("bob@epf.fr")

    with ThreadPoolExecutor(2) as pool:
        tests = list(pool.map(lambda user: ask(user, EVALUATION), [alice, bob]))

    for response, seconds in tests:
        assert_the_page_gets_an_error(response)
        assert seconds < 4

    llm_stub.mode = "normal"
    answer, _ = ask(bob, "/chat/stream")
    assert answer.text.startswith("data: réponse\n\n")


def test_the_two_calls_of_a_feedback_share_one_deadline(alice, llm_stub, limits):
    limits(request=2)
    llm_stub.delay = 1.5
    llm_stub.mode_of_call = lambda number: "normal" if number == 1 else "hang"

    response, seconds = ask(alice, FEEDBACK, SECOND_FEEDBACK)

    assert response.json()["feedback"]
    assert seconds < 3.2


def test_a_training_question_still_reports_the_llm_failure(alice, llm_stub, limits):
    limits(call=0.5)
    llm_stub.mode = "hang"

    response, _ = ask(alice, "/session/next")

    assert response.status_code == 500
    assert response.json()["ok"] is False


def test_an_empty_reply_is_asked_again(alice, llm_stub, limits):
    limits()
    fail_first(llm_stub, "empty")

    response, _ = ask(alice, EVALUATION)

    assert response.status_code == 200
    assert llm_stub.calls == 1 + 5


def test_a_chat_ends_when_the_llm_hangs_and_is_retried_when_refused(
    alice, llm_stub, limits
):
    limits(call=0.5)
    llm_stub.retry_after = 0
    fail_first(llm_stub, "429")
    refused_once, _ = ask(alice, "/chat/stream")
    llm_stub.mode_of_call = lambda number: "hang"
    hanging, seconds = ask(alice, "/chat/stream")

    assert refused_once.text.startswith("data: réponse\n\n")
    assert hanging.text.startswith("data: Erreur")
    assert seconds < 4


def test_a_chat_ends_at_its_deadline_when_the_llm_only_keeps_the_line_open(
    sign_in, alice, llm_stub, limits
):
    limits(request=1.5, places=1)
    fail_first(llm_stub, "keep-alive")
    bob = sign_in("bob@epf.fr")

    silent, seconds = ask(alice, "/chat/stream")
    answer, seconds_after = ask(bob, "/chat/stream")

    assert silent.text.startswith("data: Erreur")
    assert 1.4 < seconds < 4
    assert answer.text.startswith("data: réponse\n\n")
    assert seconds_after < 1
