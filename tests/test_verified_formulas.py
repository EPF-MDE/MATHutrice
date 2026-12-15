import subprocess
import sys
import time
from pathlib import Path

import pytest

from mathutrice.fonctions_python.verifier import (
    TooLong,
    apply_verification,
    limited_time,
    parse_expression,
)

ROOT = Path(__file__).resolve().parent.parent
CHECKED = [
    ("Que vaut cos(π/3) ?", "1/2"),
    ("Que vaut sin(2π/3) ?", "√(3)/2"),
    ("Simplifier cos(π - θ).", "-cos(θ)"),
    ("Dérivée de f(x) = x^2*exp(3x) ?", "(3x^2+2x)exp(3x)"),
    ("Dérivée de f(x) = ln(x^2+1) ?", "2x/(x^2+1)"),
    ("Dérivée de f(x) = x^n ?", "n*x^(n-1)"),
    ("Dérivée de f(x) = E^(2x) ?", "2E^(2x)"),
    ("Calculer 2/3 + 5/4", "23/12"),
    ("Module de z = 3+4i ?", "5"),
    ("Le conjugué du nombre complexe z = 2-3i ?", "2+3*I"),
    ("Que vaut 6/2 ?", "log(8, 2)"),
    ("Que vaut 12/2 ?", "3!"),
]


def question(text, *options):
    return {"question": text, "options": list(options), "answer": options[0]}


@pytest.mark.parametrize("text, answer", CHECKED)
def test_a_usual_formula_is_checked(text, answer):
    checked = apply_verification(question(text, answer, "7", "8", "9"))

    assert checked["verified"] and checked["answer"] == answer


def test_an_option_that_is_not_a_formula_stays_text(capsys):
    checked = apply_verification(question("Que vaut cos(0) ?", "print(7)", "2"))

    assert not checked["verified"]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "text", ["x.real", "x_1", "[x]", "x if x else x", "1 or x", "'x'", "x" * 101]
)
def test_only_formulas_are_read(text):
    assert parse_expression(text) is None


@pytest.mark.parametrize(
    "text", ["9**9**9", "9**(9*9*9)", "((9**99)**99)**99", "99999999!", "1e999999999"]
)
def test_a_number_too_large_is_left_unread(text):
    code = (
        "import sys; from mathutrice.fonctions_python.verifier import parse_expression;"
        "sys.exit(parse_expression(sys.argv[1]) is not None)"
    )

    done = subprocess.run([sys.executable, "-c", code, text], cwd=ROOT, timeout=20)

    assert done.returncode == 0


def test_a_long_calculation_stops_and_leaves_the_question_unverified():
    code = """
import sys, time
from mathutrice.fonctions_python.verifier import apply_verification
text = "Dérivée de f(x) = (x+1)^99 + tan(a+b+c+d+x) ?"
start = time.thread_time()
checked = apply_verification({"question": text, "options": ["1", "x"], "answer": "1"})
assert checked["unverified_reason"] == "Calcul SymPy trop long"
assert time.thread_time() - start < 2
assert sys.getprofile() is None
"""

    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=20)

    assert done.returncode == 0


def flat_loop():
    start = time.thread_time()
    while time.thread_time() - start < 3:
        pass


@pytest.mark.parametrize("loop", [flat_loop, lambda: flat_loop()])
def test_a_flat_loop_stops_whatever_its_depth(loop):
    with pytest.raises(TooLong), limited_time():
        loop()
