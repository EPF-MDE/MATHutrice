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
