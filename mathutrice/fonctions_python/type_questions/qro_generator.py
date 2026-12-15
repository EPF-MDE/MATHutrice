from mathutrice import rag
from mathutrice.fonctions_python.base_generator import (
    call_llm,
    generate_test,
    display_score,
    print_test_header,
    print_question_header,
    parse_json,
    logger,
)
from mathutrice.llm_client import complete
from mathutrice.production_signals import described, report_caught_exception


QRO_FORMAT = """
{
  "question": "Texte de la question",
  "correct_answer": "La réponse attendue (complète et précise)"
}
"""


def build_prompt(notion_nom: str, competence: dict, contexte: str = "") -> str:
    return f"""
Tu es un tuteur de mathématiques pour des étudiants de première année d'université.
Ta tâche est de générer UNE question à réponse ouverte (QRO) de mathématiques.

Informations :
- Notion : {notion_nom}
- Code compétence : {competence["code"]}
- Compétence ciblée : {competence["nom"]}
- Niveau : {competence["niveau"]}
- Score actuel : {competence["score"]}

Contraintes pédagogiques :
- La question doit évaluer principalement la compétence ciblée.
- La question doit être adaptée au niveau de la compétence.
- La question doit appeler une réponse courte et précise.
- La réponse attendue doit être concise : un résultat, une formule ou une expression.
- Les calculs doivent être mathématiquement corrects.
- Évite les questions trop générales ou qui nécessitent un long développement.

{contexte}Règles de sortie — TRÈS IMPORTANT :
- Réponds UNIQUEMENT avec un JSON valide, rien d'autre.
- Pas de texte avant ou après le JSON.
- Pas de markdown, pas de balises ```json.
- Ne génère pas de champ "options" ni "answer".

Format attendu :
{QRO_FORMAT}
"""


def build_correction_prompt(
    question: str, correct_answer: str, user_answer: str
) -> str:
    return f"""
Tu es un correcteur de mathématiques strict mais juste.

Question posée : {question}
Réponse attendue : {correct_answer}
Réponse de l'étudiant : {user_answer}

Ta tâche : dire si la réponse de l'étudiant est correcte ou non.

Règles :
- Accepte les réponses mathématiquement équivalentes (ex: "6x" et "6·x" sont identiques).
- Accepte les différences de notation mineures (ex: "1/2" et "0.5").
- Refuse les réponses incomplètes ou approximatives.
- Réponds UNIQUEMENT avec un JSON valide.
- Pas de texte avant ou après le JSON.

Format attendu :
{{
  "correct": true,
  "feedback": "Explication courte (1 phrase)"
}}
"""


def parse_and_validate(raw: str) -> dict:
    data = parse_json(raw)

    question = data.get("question", "").strip()
    correct_answer = data.get("correct_answer", "").strip()

    if not question:
        raise ValueError("Le champ 'question' est vide.")

    if not correct_answer:
        raise ValueError("Le champ 'correct_answer' est vide.")

    if "options" in data:
        raise ValueError(
            "Format QRO invalide : champ 'options' présent (format QCM reçu)."
        )

    return {"question": question, "correct_answer": correct_answer}


def normalize(s: str) -> str:
    s = s.lower().strip()
    s = s.replace(" ", "").replace("*", "").replace("·", "")
    s = s.replace(",", ".").replace("−", "-")
    return s


def is_correct_simple(user_answer: str, correct_answer: str) -> bool:
    return normalize(user_answer) == normalize(correct_answer)


def is_correct_llm(
    question: str, correct_answer: str, user_answer: str
) -> tuple[bool, str]:
    prompt = build_correction_prompt(question, correct_answer, user_answer)
    try:
        data = parse_json(complete(prompt))

        correct = bool(data.get("correct", False))
        feedback = data.get("feedback", "").strip()
        return correct, feedback

    except Exception as e:
        report_caught_exception(e)
        logger.warning(
            f"Correction LLM échouée, {described(e)}. Fallback sur comparaison simple."
        )
        return is_correct_simple(user_answer, correct_answer), ""


def evaluate_answer(q: dict, user_answer: str) -> tuple[bool, str]:
    if is_correct_simple(user_answer, q["correct_answer"]):
        return True, ""

    logger.info("Comparaison simple insuffisante → appel correcteur LLM.")
    return is_correct_llm(q["question"], q["correct_answer"], user_answer)


def generate_qro_question(notion_nom: str, competence: dict) -> dict | None:
    prompt = build_prompt(
        notion_nom=notion_nom,
        competence=competence,
        contexte=rag.context_for([competence]),
    )

    return call_llm(prompt, notion_nom, parse_and_validate)


def generate_qro_test(notion_nom: str, competences: list[dict]) -> list[dict]:
    questions = []

    for competence in competences:
        question = generate_qro_question(notion_nom, competence)

        if question is not None:
            question["competence_cible"] = competence
            questions.append(question)

    return questions


def ask_question(index: int, total: int, q: dict) -> tuple[bool, str]:
    print_question_header(index, total)
    print(f"\n{q['question']}\n")

    user_answer = input("Votre réponse : ").strip()

    if not user_answer:
        print("  ⚠ Réponse vide. Question comptée comme incorrecte.")
        print(f"  La réponse attendue était : {q['correct_answer']}")
        return False, ""

    correct, feedback = evaluate_answer(q, user_answer)

    if correct:
        print("  ✅ Correct !")
    else:
        print(f"  ❌ Incorrect. La réponse attendue était : {q['correct_answer']}")

    if feedback:
        print(f"  💬 {feedback}")

    return correct, user_answer


def run_test(questions: list[dict]) -> None:
    if not questions:
        print("Aucune question disponible. Abandon.")
        return

    total = len(questions)
    score = 0

    for i, q in enumerate(questions, 1):
        correct, _ = ask_question(i, total, q)
        if correct:
            score += 1

    display_score(score, total, "QRO")
