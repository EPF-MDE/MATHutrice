from types import SimpleNamespace

import pytest

EVALUATION = "/session/evaluation"
POSITIONING = "/session/positioning"


def codes(question):
    one = question.get("competence_cible")
    competences = [one] if one else question["competences_cibles"]
    return sorted(competence["code"] for competence in competences)


@pytest.fixture
def generators(app, monkeypatch):
    from mathutrice.fonctions_python import main

    fakes = SimpleNamespace(only_competence=None)

    def qcm_or_qro(notion_nom, choices):
        return [{"competence_cible": fakes.only_competence or c} for c in choices]

    def steps(notion_nom, choices):
        only = fakes.only_competence and [fakes.only_competence]
        return [{"competences_cibles": only or group} for group in choices]

    monkeypatch.setattr(main, "generate_qcm_test", qcm_or_qro)
    monkeypatch.setattr(main, "generate_qro_test", qcm_or_qro)
    monkeypatch.setattr(main, "generate_steps_test", steps)
    return fakes


@pytest.fixture
def take_a_test(browser, seeded):
    browser.post("/dev/login", data={"email": "alice@epf.fr"})

    def take(path, notion="trigonometrie", asked=20):
        return browser.post(path, json={"notion_key": notion, "n_questions": asked})

    return take


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_step_by_step_exercises_on_different_competences_are_all_kept(
    take_a_test, generators, path
):
    questions = take_a_test(path, asked=15).json()["questions"]

    kept = [codes(q) for q in questions if q["type"] == "sbs"]
    assert len(kept) == 2
    assert kept[0] != kept[1]


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_two_questions_of_one_type_on_the_same_competence_are_duplicates(
    take_a_test, generators, path
):
    generators.only_competence = {"code": "tr01", "niveau": "basique"}

    questions = take_a_test(path).json()["questions"]

    assert sorted((q["type"], codes(q)) for q in questions) == [
        ("qcm", ["tr01"]),
        ("qro", ["tr01"]),
        ("sbs", ["tr01"]),
    ]


def numbers(response):
    test = response.json()
    assert len(test.get("questions", [])) == test["n_questions"]
    return test["n_questions"], test["n_questions_asked"]


@pytest.fixture
def everything_mastered(db, take_a_test):
    from sqlmodel import select

    from mathutrice.fonctions_python.session_generator import persist_score_update
    from mathutrice.models import User
    from mathutrice.referentiel import REFERENTIEL

    alice = db.exec(select(User.sso_id).where(User.email == "alice@epf.fr")).one()
    mastered = {c["code"]: True for c in REFERENTIEL["trigonometrie"]["competences"]}
    for _ in range(2):
        persist_score_update(alice, mastered, "qcm", "expert", db)


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_a_full_test_holds_the_number_asked(take_a_test, generators, path):
    assert numbers(take_a_test(path, asked=10)) == (10, 10)


@pytest.mark.parametrize("asked", range(5, 21))
def test_the_question_types_add_up_to_the_number_asked(
    take_a_test, monkeypatch, asked
):
    from mathutrice.fonctions_python import main

    planned = []
    monkeypatch.setattr(main, "choisir_competence", lambda *args: planned.append(args))

    take_a_test(EVALUATION, asked=asked)

    assert len(planned) == asked


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_the_competences_a_notion_lacks_are_counted(take_a_test, generators, path):
    delivered, asked = numbers(
        take_a_test(path, notion="equations_inequations", asked=10)
    )

    assert asked == 10
    assert 0 < delivered < asked


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_the_duplicates_removed_are_counted(take_a_test, generators, path):
    generators.only_competence = {"code": "tr01", "niveau": "basique"}

    assert numbers(take_a_test(path, asked=10)) == (3, 10)


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
@pytest.mark.parametrize("mode, calls", [("empty", 3), ("402", 1)])
def test_a_question_the_llm_fails_to_write_is_counted(
    sign_in, llm_stub, path, mode, calls
):
    llm_stub.mode_of_call = lambda number: mode if number <= calls else "normal"
    body = {"notion_key": "trigonometrie", "n_questions": 10}

    response = sign_in("alice@epf.fr").post(path, json=body)

    assert numbers(response) == (9, 10)


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_the_questions_missing_at_the_deadline_are_counted(
    sign_in, llm_stub, monkeypatch, path
):
    from mathutrice import settings

    monkeypatch.setattr(settings, "LLM_REQUEST_DEADLINE", 2)
    llm_stub.mode_of_call = lambda number: "normal" if number <= 2 else "hang"
    body = {"notion_key": "trigonometrie", "n_questions": 10}

    response = sign_in("alice@epf.fr").post(path, json=body)

    assert numbers(response) == (2, 10)


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_without_any_question_the_numbers_are_there_and_the_student_can_try_again(
    sign_in, llm_stub, path
):
    llm_stub.mode = "402"
    body = {"notion_key": "trigonometrie", "n_questions": 10}

    response = sign_in("alice@epf.fr").post(path, json=body)

    assert response.status_code == 503
    assert numbers(response) == (0, 10)
    assert response.json()["mastered"] is False
    assert "Réessaie dans quelques minutes" in response.json()["error"]


@pytest.mark.parametrize("path", [POSITIONING, EVALUATION])
def test_a_student_who_mastered_everything_is_not_told_to_try_again(
    take_a_test, everything_mastered, generators, path
):
    response = take_a_test(path, asked=10)

    assert response.json()["mastered"] is True
    assert "maîtrises" in response.json()["error"]
    assert "Réessaie" not in response.json()["error"]
    assert numbers(response) == (0, 10)
    assert response.status_code == 409
