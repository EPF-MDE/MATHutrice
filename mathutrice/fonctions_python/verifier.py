import ast
import logging
import re
import sys
import time
from contextlib import contextmanager
from decimal import Decimal
from itertools import count
from tokenize import TokenError

import sympy
from sympy import (
    sympify, simplify, trigsimp, cancel, cos, sin, tan, pi, sqrt, I,
    Rational, symbols, diff, expand, Abs, arg, conjugate, im, re as Re,
    SympifyError
)
from sympy.parsing.sympy_parser import (
    eval_expr, implicit_multiplication_application, standard_transformations,
    stringify_expr
)

logger = logging.getLogger(__name__)

TRANSFORMATIONS = standard_transformations + (implicit_multiplication_application,)

x = symbols('x')


FUNCTIONS = (
    "sqrt", "cbrt", "exp", "log", "ln", "Abs", "cos", "sin", "tan", "cot", "sec",
    "csc", "acos", "asin", "atan", "cosh", "sinh", "tanh", "conjugate", "arg", "re",
    "im", "Rational", "factorial",
)
NUMBERS = ("Integer", "Float", "I", "E", "pi")
KNOWN_NAMES = {
    "__builtins__": {},
    "abs": sympy.Abs,
    "Symbol": sympy.Symbol,
    "Function": sympy.Function,
    **{name: getattr(sympy, name) for name in FUNCTIONS + NUMBERS},
}
ALLOWED_TEXT = re.compile(r"(?:[^\W_]|[-+*/^()!,. ])+")
MAX_LENGTH = 100
MAX_BITS = 512
MAX_QUESTION_LENGTH = 2000
MAX_SECONDS = 1.0


class TooLong(BaseException):
    pass


@contextmanager
def limited_time():
    deadline = time.thread_time() + MAX_SECONDS
    previous = sys.getprofile()
    events = count()

    def stop_after_deadline(_frame, event, _argument):
        if next(events) % 255 == 0 and time.thread_time() > deadline:
            if event in ("call", "c_call"):
                raise TooLong

    sys.setprofile(stop_after_deadline)
    try:
        yield
    finally:
        sys.setprofile(previous)


def bits_bound(node) -> int:
    match node:
        case ast.Expression(body=body):
            bits = bits_bound(body)
        case ast.Constant(value=int() as number):
            bits = number.bit_length()
        case ast.Name(id="I" | "E" | "pi"):
            bits = 2
        case ast.Call(func=ast.Name(id="Symbol"), args=[ast.Constant()]):
            bits = 1
        case ast.Call(
            func=ast.Call(func=ast.Name(id="Function"), args=[ast.Constant()]),
            args=arguments,
            keywords=[],
        ):
            bits = max(map(bits_bound, arguments), default=1)
        case ast.Call(func=ast.Name(id="Float"), args=[ast.Constant(value=str() as text)]):
            number = Decimal(text)
            bits = 4 * (len(number.as_tuple().digits) + abs(number.adjusted()))
        case ast.Call(func=ast.Name(id=name), args=arguments, keywords=[]):
            if name not in KNOWN_NAMES:
                raise ValueError(name)
            bits = sum(map(bits_bound, arguments))
            if name in ("exp", "factorial", "cosh", "sinh", "tanh"):
                bits = max(bits, 2) * 2 ** bits
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=operand):
            bits = bits_bound(operand)
        case ast.BinOp(op=ast.Add() | ast.Sub(), left=left, right=right):
            bits = max(bits_bound(left), bits_bound(right)) + 1
        case ast.BinOp(op=ast.Mult() | ast.Div(), left=left, right=right):
            bits = bits_bound(left) + bits_bound(right)
        case ast.BinOp(op=ast.Pow(), left=left, right=right):
            bits = bits_bound(left) * 2 ** bits_bound(right)
        case _:
            raise ValueError(type(node).__name__)
    if bits > MAX_BITS:
        raise ValueError("too large")
    return bits


def parse_expression(expr_str: str):
    s = expr_str.strip().replace("√", "sqrt")
    if len(s) > MAX_LENGTH or not ALLOWED_TEXT.fullmatch(s):
        return None

    try:
        code = stringify_expr(s.replace("^", "**"), {}, KNOWN_NAMES, TRANSFORMATIONS)
        bits_bound(ast.parse(code.strip(), mode="eval"))
        return eval_expr(code, {}, KNOWN_NAMES)
    except (SympifyError, TypeError, SyntaxError, ValueError, ArithmeticError, TokenError):
        return None


def expressions_equal(a_str: str, b_str: str) -> bool:
    a = parse_expression(a_str)
    b = parse_expression(b_str)
    if a is None or b is None:
        return False
    try:
        return simplify(a - b) == 0
    except Exception:
        return False


def find_matching_option(computed, options: list[str]) -> str | None:
    for opt in options:
        opt_expr = parse_expression(opt)
        if opt_expr is None:
            continue
        try:
            if simplify(computed - opt_expr) == 0:
                return opt
        except Exception:
            continue
    return None


def detect_question_type(question: str) -> str:
    q = question.lower()

    if any(k in q for k in ["dérivée", "dériver", "f'(x)", "d/dx", "derive"]):
        return "derivee"

    if any(k in q for k in ["cos(", "sin(", "tan(", "cos ", "sin ", "tan ",
                              "cosinus", "sinus", "tangente"]):
        return "trigonometrie"

    if any(k in q for k in ["module", "|z|", "argument", "arg(", "conjugué",
                              "partie réelle", "partie imaginaire", "forme algébrique",
                              "nombre complexe", "complexe"]):
        return "complexe"

    if any(k in q for k in ["fraction", "simplif", "/", "pgcd", "irreductible"]):
        return "fraction"

    return "inconnu"


def verify_trigonometrie(question: str, options: list[str], answer: str) -> dict:
    pattern = r"(cos|sin|tan)\s*\(([^)]+)\)"
    match = re.search(pattern, question, re.IGNORECASE)

    if not match:
        return {"status": "unverifiable", "reason": "Expression trig non extraite"}

    func_name = match.group(1).lower()
    arg_str   = match.group(2).strip()

    arg_str = arg_str.replace("π", "pi").replace("^", "**")
    arg_expr = parse_expression(arg_str)

    if arg_expr is None:
        return {"status": "unverifiable", "reason": f"Argument non parseable : '{arg_str}'"}

    func_map = {"cos": cos, "sin": sin, "tan": tan}
    try:
        computed = trigsimp(func_map[func_name](arg_expr))
    except Exception as e:
        return {"status": "unverifiable", "reason": f"Calcul SymPy échoué : {e}"}

    matching = find_matching_option(computed, options)

    if matching is None:
        return {
            "status": "unverifiable",
            "reason": f"Résultat calculé ({computed}) ne correspond à aucune option"
        }

    if matching == answer:
        return {"status": "correct"}
    else:
        return {
            "status": "wrong",
            "computed_answer": matching,
            "reason": f"Mistral dit '{answer}', SymPy calcule '{matching}' ({computed})"
        }


def verify_derivee(question: str, options: list[str], answer: str) -> dict:
    pattern = r"f\s*\(x\)\s*=\s*([^\n,\.?]+)"
    match = re.search(pattern, question, re.IGNORECASE)

    if not match:
        return {"status": "unverifiable", "reason": "Expression f(x) non trouvée"}

    expr_str = match.group(1).strip()
    expr = parse_expression(expr_str)

    if expr is None:
        return {"status": "unverifiable", "reason": f"Expression non parseable : '{expr_str}'"}

    try:
        computed = diff(expr, x)
        computed = simplify(computed)
    except Exception as e:
        return {"status": "unverifiable", "reason": f"Dérivée échouée : {e}"}

    matching = find_matching_option(computed, options)

    if matching is None:
        return {
            "status": "unverifiable",
            "reason": f"Dérivée calculée ({computed}) ne correspond à aucune option"
        }

    if matching == answer:
        return {"status": "correct"}
    else:
        return {
            "status": "wrong",
            "computed_answer": matching,
            "reason": f"Mistral dit '{answer}', SymPy dérive '{matching}' ({computed})"
        }


def verify_fraction(question: str, options: list[str], answer: str) -> dict:
    pattern = r"([\d\s\+\-\*\/\(\)]+\/[\d\s\+\-\*\/\(\)]+)"
    match = re.search(pattern, question)

    if not match:
        return {"status": "unverifiable", "reason": "Expression fractionnaire non trouvée"}

    expr_str = match.group(1).strip()
    expr = parse_expression(expr_str)

    if expr is None:
        return {"status": "unverifiable", "reason": f"Fraction non parseable : '{expr_str}'"}

    try:
        computed = cancel(expr)
    except Exception as e:
        return {"status": "unverifiable", "reason": f"Simplification échouée : {e}"}

    matching = find_matching_option(computed, options)

    if matching is None:
        return {
            "status": "unverifiable",
            "reason": f"Résultat ({computed}) ne correspond à aucune option"
        }

    if matching == answer:
        return {"status": "correct"}
    else:
        return {
            "status": "wrong",
            "computed_answer": matching,
            "reason": f"Mistral dit '{answer}', SymPy calcule '{matching}' ({computed})"
        }


def verify_complexe(question: str, options: list[str], answer: str) -> dict:
    pattern = r"z\s*=\s*([\d\+\-\*\/\s\.ij]+)"
    match = re.search(pattern, question, re.IGNORECASE)

    if not match:
        return {"status": "unverifiable", "reason": "Nombre complexe z non trouvé"}

    z_str = match.group(1).strip()
    z_str = z_str.replace("i", "*I").replace("j", "*I")
    z_expr = parse_expression(z_str)

    if z_expr is None:
        return {"status": "unverifiable", "reason": f"z non parseable : '{z_str}'"}

    q = question.lower()
    try:
        if "module" in q or "|z|" in q:
            computed = simplify(Abs(z_expr))
        elif "argument" in q or "arg(" in q:
            computed = simplify(arg(z_expr))
        elif "conjugué" in q or "conjugate" in q:
            computed = conjugate(z_expr)
        elif "partie réelle" in q:
            computed = Re(z_expr)
        elif "partie imaginaire" in q:
            computed = im(z_expr)
        else:
            return {"status": "unverifiable", "reason": "Type de calcul complexe non identifié"}
    except Exception as e:
        return {"status": "unverifiable", "reason": f"Calcul complexe échoué : {e}"}

    matching = find_matching_option(computed, options)

    if matching is None:
        return {
            "status": "unverifiable",
            "reason": f"Résultat ({computed}) ne correspond à aucune option"
        }

    if matching == answer:
        return {"status": "correct"}
    else:
        return {
            "status": "wrong",
            "computed_answer": matching,
            "reason": f"Mistral dit '{answer}', SymPy calcule '{matching}' ({computed})"
        }


def verify_question(q: dict) -> dict:
    question = q["question"]
    options  = q["options"]
    answer   = q["answer"]

    if len(question) > MAX_QUESTION_LENGTH:
        return {"status": "unverifiable", "reason": "Question trop longue"}

    question_type = detect_question_type(question)
    logger.debug(f"Type détecté : {question_type} | Question : {question[:60]}...")

    verifiers = {
        "trigonometrie": verify_trigonometrie,
        "derivee":       verify_derivee,
        "fraction":      verify_fraction,
        "complexe":      verify_complexe,
    }

    if question_type not in verifiers:
        return {"status": "unverifiable", "reason": "Notion non couverte par SymPy"}

    try:
        with limited_time():
            result = verifiers[question_type](question, options, answer)
    except TooLong:
        result = {"status": "unverifiable", "reason": "Calcul SymPy trop long"}
    except Exception as e:
        logger.warning(f"Erreur inattendue dans verify_{question_type} : {type(e).__name__}")
        result = {"status": "unverifiable", "reason": f"Erreur interne : {e}"}

    status = result["status"]
    if status == "correct":
        logger.info(f"✅ Vérifié correct")
    elif status == "wrong":
        logger.warning(f"⚠  Réponse corrigée ({question_type})")
    else:
        logger.debug(f"🔵 Non vérifiable : {result.get('reason', '')}")

    return result


def apply_verification(q: dict) -> dict:
    result = verify_question(q)

    if result["status"] == "correct":
        return {**q, "verified": True}

    elif result["status"] == "wrong":
        corrected = {**q, "answer": result["computed_answer"], "verified": True, "corrected": True}
        logger.warning("Question corrigée automatiquement")
        return corrected

    else:
        return {**q, "verified": False, "unverified_reason": result.get("reason", "")}


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s | %(message)s")

    test_cases = [
        {
            "question": "Quelle est la valeur de cos(π/3) ?",
            "options": ["1/2", "sqrt(3)/2", "0", "1"],
            "answer": "1/2"
        },
        {
            "question": "Quelle est la valeur de cos(π/2) ?",
            "options": ["0", "1", "-1", "1/2"],
            "answer": "1"
        },
        {
            "question": "Quelle est la dérivée de f(x) = x**2 + 3*x ?",
            "options": ["2*x + 3", "x**2", "2*x", "3*x"],
            "answer": "2*x + 3"
        },
        {
            "question": "Simplifiez la fraction 6/8.",
            "options": ["3/4", "2/3", "1/2", "4/6"],
            "answer": "3/4"
        },
    ]

    print("\n" + "═" * 60)
    print("  TESTS UNITAIRES — verifier.py")
    print("═" * 60)

    for i, q in enumerate(test_cases, 1):
        print(f"\nTest {i} : {q['question']}")
        result = apply_verification(q)
        corrected = result.get("corrected", False)
        verified  = result.get("verified", False)

        if corrected:
            print(f"  ⚠  CORRIGÉE → nouvelle answer : '{result['answer']}'")
        elif verified:
            print(f"  ✅ VALIDÉE  → answer : '{result['answer']}'")
        else:
            print(f"  🔵 NON VÉRIFIABLE → {result.get('unverified_reason', '')}")

    print("\n" + "═" * 60 + "\n")
