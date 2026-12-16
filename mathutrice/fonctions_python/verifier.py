import re
import logging
from sympy import (
    sympify, simplify, trigsimp, cancel, cos, sin, tan, pi, sqrt, I,
    Rational, symbols, diff, expand, Abs, arg, conjugate, im, re as Re,
    parse_expr, SympifyError
)
from sympy.parsing.sympy_parser import (
    standard_transformations, implicit_multiplication_application
)

logger = logging.getLogger(__name__)

TRANSFORMATIONS = standard_transformations + (implicit_multiplication_application,)

x = symbols('x')


def parse_expression(expr_str: str):
    s = expr_str.strip()
    s = s.replace("^", "**")
    s = s.replace("√", "sqrt")
    s = re.sub(r'\bpi\b', 'pi', s)

    try:
        return parse_expr(s, transformations=TRANSFORMATIONS)
    except (SympifyError, TypeError, SyntaxError):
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
        result = verifiers[question_type](question, options, answer)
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
